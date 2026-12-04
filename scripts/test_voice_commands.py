"""Tests for voice-mute, voice-status-line, voice-config, the voice-common.sh helpers and the voice-tray state logic.
Run: python3 -m pytest -q"""

import importlib.machinery
import importlib.util
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

scriptsDir = pathlib.Path(__file__).parent


def loadTray():
    """Import scripts/voice-tray, which has no .py suffix, as a module. Qt is not needed for this."""
    loader = importlib.machinery.SourceFileLoader("voiceTray", str(scriptsDir / "voice-tray"))
    spec = importlib.util.spec_from_loader("voiceTray", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


toolPythonName = "/x/pipecat-ai-mcp-server/bin/python3"
serverScript = "/x/pipecat-ai-mcp-server/bin/pipecat-mcp-server"
sleepCode = "import time; time.sleep(60)"


def fakeProcess(name, code=sleepCode, *args, env=None):
    """Start a sleeping Python process whose command line reads `name -c code args`, with env as its
    environment when given. The caller kills it."""
    process = subprocess.Popen(["bash", "-c", 'name="$1"; shift; exec -a "$name" "$@"', "bash", name,
                                sys.executable, "-c", code, *args], env=env)
    for _ in range(100):
        try:
            if pathlib.Path(f"/proc/{process.pid}/cmdline").read_bytes().startswith(name.encode() + b"\0"):
                return process
        except OSError:
            pass
        time.sleep(0.02)
    process.kill()
    raise AssertionError("fake process did not start")


def fakeServer(env=None):
    """A process whose command line matches the voice server's."""
    return fakeProcess(toolPythonName, sleepCode, serverScript, env=env)


def installTtsRuntime(home, libs=("cublas", "cudnn", "cuda_nvrtc", "cuda_runtime", "curand", "cufft"), provider=True):
    """Create the folders setup.sh leaves behind in the tool dir for the GPU speech runtime."""
    sitePackages = pathlib.Path(home, ".local/share/uv/tools/pipecat-ai-mcp-server/lib/python3.12/site-packages")
    for lib in libs:
        (sitePackages / "nvidia" / lib / "lib").mkdir(parents=True, exist_ok=True)
    if provider:
        capi = sitePackages / "onnxruntime/capi"
        capi.mkdir(parents=True, exist_ok=True)
        (capi / "libonnxruntime_providers_cuda.so").touch()
    return sitePackages


def writeExecutable(path, text):
    path.write_text(text)
    path.chmod(0o755)


class VoiceCommandTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.stateDir = pathlib.Path(self.home.name, ".cache", "claude-voice")
        self.server = None

    def tearDown(self):
        if self.server is not None:
            self.server.kill()
            self.server.wait()
        self.home.cleanup()

    def toolDir(self):
        """A PATH folder with only the tools the scripts need. No notify-send, so no desktop notifications."""
        binDir = pathlib.Path(self.home.name, "bin")
        if not binDir.exists():
            binDir.mkdir()
            for tool in ("bash", "cat", "chmod", "dirname", "mkdir", "readlink", "rm", "sed"):
                (binDir / tool).symlink_to(shutil.which(tool))
        return binDir

    def runScript(self, script, *args):
        """Run a script with HOME pointed at the temp dir; stdout is a pipe, as under a keyboard shortcut."""
        return subprocess.run(["bash", str(scriptsDir / script), *args], input="{}", capture_output=True, text=True,
                              env={"HOME": self.home.name, "PATH": str(self.toolDir())})

    def startFakeServer(self):
        """A process whose command line looks like the voice server, with its PID in the PID file."""
        self.server = fakeServer()
        self.stateDir.mkdir(parents=True, exist_ok=True)
        (self.stateDir / "pipecat.pid").write_text(f"{self.server.pid}\n")

    def setFlags(self, *names):
        self.stateDir.mkdir(parents=True, exist_ok=True)
        for name in names:
            (self.stateDir / name).touch()


class VoiceMuteTest(VoiceCommandTest):
    def test_status_is_live_before_anything_is_muted(self):
        self.assertEqual(self.runScript("voice-mute", "status").stdout.strip(), "live")

    def test_on_creates_an_empty_flag_in_a_private_directory(self):
        result = self.runScript("voice-mute", "on")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Mic muted", result.stdout)
        self.assertEqual((self.stateDir / "muted").stat().st_size, 0)
        self.assertEqual(self.stateDir.stat().st_mode & 0o777, 0o700)

    def test_off_removes_the_flag_and_is_safe_to_repeat(self):
        self.runScript("voice-mute", "on")
        for _ in range(2):
            result = self.runScript("voice-mute", "off")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Mic live", result.stdout)
        self.assertFalse((self.stateDir / "muted").exists())

    def test_toggle_is_the_default_and_flips_each_time(self):
        self.assertIn("Mic muted", self.runScript("voice-mute").stdout)
        self.assertEqual(self.runScript("voice-mute", "status").stdout.strip(), "muted")
        self.assertIn("Mic live", self.runScript("voice-mute", "toggle").stdout)
        self.assertEqual(self.runScript("voice-mute", "status").stdout.strip(), "live")

    def test_unknown_command_is_rejected_without_changing_state(self):
        result = self.runScript("voice-mute", "louder")
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.stateDir / "muted").exists())


class VoiceStatusLineTest(VoiceCommandTest):
    def statusLine(self):
        result = self.runScript("voice-status-line")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_prints_nothing_without_a_server(self):
        self.setFlags("active", "listening")
        self.assertEqual(self.statusLine(), "")

    def test_prints_nothing_when_the_pid_file_names_another_program(self):
        self.setFlags("active")
        (self.stateDir / "pipecat.pid").write_text(f"{os.getpid()}\n")
        self.assertEqual(self.statusLine(), "")

    def test_shows_voice_off_when_the_server_runs_but_voice_has_not_started(self):
        self.startFakeServer()
        self.assertIn("Voice off, mic closed", self.statusLine())

    def test_shows_listening(self):
        self.startFakeServer()
        self.setFlags("active", "listening")
        self.assertIn("Listening", self.statusLine())

    def test_shows_working_between_turns(self):
        self.startFakeServer()
        self.setFlags("active")
        self.assertIn("Voice on, working", self.statusLine())

    def test_muted_wins_over_listening(self):
        self.startFakeServer()
        self.setFlags("active", "listening", "muted")
        self.assertIn("Mic muted", self.statusLine())

    def test_speaking_wins_over_muted(self):
        self.startFakeServer()
        self.setFlags("active", "listening", "muted", "speaking")
        self.assertIn("Claude is speaking", self.statusLine())


class VoiceMuteFailureTest(VoiceCommandTest):
    def test_a_failed_mute_says_the_mic_is_not_muted(self):
        # The state folder cannot be created under a file.
        pathlib.Path(self.home.name, ".cache").write_text("in the way")
        result = self.runScript("voice-mute", "on")
        self.assertEqual(result.returncode, 1)
        self.assertIn("NOT muted", result.stderr)
        self.assertNotIn("Mic muted", result.stdout)


class VoiceConfigTest(VoiceCommandTest):
    def test_help_works_before_the_voice_server_is_installed(self):
        result = self.runScript("voice-config", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("voice-config set KEY VALUE", result.stdout)

    def test_reset_works_before_the_voice_server_is_installed(self):
        configFile = pathlib.Path(self.home.name, ".config/claude-voice/voice.json")
        configFile.parent.mkdir(parents=True)
        configFile.write_text("{}")
        self.assertEqual(self.runScript("voice-config", "reset").returncode, 0)
        self.assertFalse(configFile.exists())

    def test_other_commands_say_the_server_is_not_installed(self):
        result = self.runScript("voice-config", "show")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not installed", result.stderr)


class VoiceConfigTtsDeviceTest(VoiceCommandTest):
    """voice-config with a stand-in tool Python: the test's own interpreter without site-packages, so
    onnxruntime-gpu is never installed."""

    def setUp(self):
        super().setUp()
        self.configFile = pathlib.Path(self.home.name, ".config/claude-voice/voice.json")
        toolBin = pathlib.Path(self.home.name, ".local/share/uv/tools/pipecat-ai-mcp-server/bin")
        toolBin.mkdir(parents=True)
        python = toolBin / "python"
        python.write_text(f'#!/bin/sh\nexec "{sys.executable}" -S "$@"\n')
        python.chmod(0o755)

    def test_auto_and_cpu_are_saved_and_apply_at_the_next_server_start(self):
        for value in ("auto", "cpu"):
            result = self.runScript("voice-config", "set", "ttsDevice", value)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("next time the voice server starts", result.stdout)
            self.assertIn(f'"ttsDevice": "{value}"', self.configFile.read_text())

    def test_an_unknown_device_is_rejected(self):
        result = self.runScript("voice-config", "set", "ttsDevice", "gpu")
        self.assertEqual(result.returncode, 1)
        self.assertIn("auto, cuda or cpu", result.stderr)
        self.assertFalse(self.configFile.exists())

    def test_cuda_is_rejected_without_the_gpu_runtime(self):
        result = self.runScript("voice-config", "set", "ttsDevice", "cuda")
        self.assertEqual(result.returncode, 1)
        self.assertIn("GPU speech runtime, which is not installed", result.stderr)
        self.assertFalse(self.configFile.exists())

    def test_cuda_is_rejected_when_one_nvidia_library_is_missing(self):
        # onnxruntime-gpu alone is not enough: voice-up also needs every library the CUDA provider loads.
        installTtsRuntime(self.home.name, libs=("cublas", "cudnn", "cuda_runtime", "cufft"))
        result = self.runScript("voice-config", "set", "ttsDevice", "cuda")
        self.assertEqual(result.returncode, 1)
        self.assertIn("GPU speech runtime, which is not installed", result.stderr)

    def test_cuda_is_saved_with_the_gpu_runtime(self):
        installTtsRuntime(self.home.name)
        result = self.runScript("voice-config", "set", "ttsDevice", "cuda")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"ttsDevice": "cuda"', self.configFile.read_text())

    def test_show_lists_tts_device_with_its_default(self):
        result = self.runScript("voice-config", "show")
        self.assertEqual(result.returncode, 0, result.stderr)
        line = next(line for line in result.stdout.splitlines() if line.startswith("ttsDevice"))
        self.assertIn('"auto"  (default; cuda when ONNX Runtime GPU is installed and an NVIDIA GPU', line)


class TtsDeviceTest(unittest.TestCase):
    """ttsDeviceSetting and ttsDevice in voice-common.sh, against a fake tool folder and a fake nvidia-smi."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.binDir = pathlib.Path(self.home.name, "bin")
        self.binDir.mkdir()
        nvidiaSmi = self.binDir / "nvidia-smi"
        nvidiaSmi.write_text('#!/bin/sh\n[ "$FAKE_GPU" = 1 ] || exit 9\n'
                             'case "$*" in *memory.free*) echo "$FAKE_FREE" ;; esac\n')
        nvidiaSmi.chmod(0o755)

    def tearDown(self):
        self.home.cleanup()

    def installRuntime(self, **kwargs):
        installTtsRuntime(self.home.name, **kwargs)

    def setConfig(self, device):
        configFile = pathlib.Path(self.home.name, ".config/claude-voice/voice.json")
        configFile.parent.mkdir(parents=True, exist_ok=True)
        configFile.write_text(f'{{"ttsDevice": "{device}"}}')

    def helper(self, call, gpu=True, free=8000, **env):
        result = subprocess.run(["bash", "-c", f'source "$1"; {call}', "bash", str(scriptsDir / "voice-common.sh")],
                                capture_output=True, text=True,
                                env={"HOME": self.home.name, "PATH": f"{self.binDir}:/usr/bin:/bin",
                                     "FAKE_GPU": "1" if gpu else "0", "FAKE_FREE": str(free), **env})
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def device(self, sttDevice="cpu", **kwargs):
        return self.helper(f"ttsDevice {sttDevice}", **kwargs)

    def test_the_environment_beats_the_voice_settings(self):
        self.setConfig("cpu")
        self.assertEqual(self.device(CLAUDE_VOICE_TTS_DEVICE="cuda"), "cuda")
        self.setConfig("cuda")
        self.assertEqual(self.device(CLAUDE_VOICE_TTS_DEVICE="cpu"), "cpu")

    def test_the_voice_settings_choose_cuda_or_cpu(self):
        self.setConfig("cuda")
        self.assertEqual(self.device(), "cuda")
        self.setConfig("cpu")
        self.installRuntime()
        self.assertEqual(self.device(), "cpu")

    def test_an_unknown_value_means_auto(self):
        self.setConfig("gpu")
        self.assertEqual(self.helper("ttsDeviceSetting", CLAUDE_VOICE_TTS_DEVICE="fast"), "auto")

    def test_auto_without_the_cuda_provider_is_cpu(self):
        self.installRuntime(provider=False)
        self.assertEqual(self.device(), "cpu")

    def test_auto_without_one_of_the_cuda_libraries_is_cpu(self):
        self.installRuntime(libs=("cublas", "cudnn", "cuda_runtime", "cufft"))
        self.assertEqual(self.device(), "cpu")

    def test_auto_with_the_runtime_a_gpu_and_free_memory_is_cuda(self):
        self.installRuntime()
        self.assertEqual(self.device(free=1300), "cuda")

    def test_auto_without_a_working_gpu_is_cpu(self):
        self.installRuntime()
        self.assertEqual(self.device(gpu=False), "cpu")

    def test_auto_keeps_room_for_whisper_when_speech_recognition_is_on_the_gpu(self):
        self.installRuntime()
        self.assertEqual(self.device("cuda", free=3399), "cpu")
        self.assertEqual(self.device("cuda", free=3400), "cuda")
        # Without an argument the speech recognition device is worked out, here cuda from the same install.
        self.assertEqual(self.helper("ttsDevice", free=3399), "cpu")

    def test_auto_is_cpu_when_free_memory_cannot_be_read(self):
        self.installRuntime()
        self.assertEqual(self.device(free="N/A"), "cpu")

    def test_the_library_path_covers_every_nvidia_library(self):
        self.installRuntime()
        dirs = self.helper("cudaLibPath").split(":")
        self.assertEqual(sorted(pathlib.Path(d).parent.name for d in dirs),
                         ["cublas", "cuda_nvrtc", "cuda_runtime", "cudnn", "cufft", "curand"])

    def test_the_fallback_flag_is_cleared_with_the_other_run_files(self):
        self.assertIn("tts-cpu-fallback", self.helper('printf "%s " "${voiceRunFiles[@]}"').split())


class ProcessHelperTest(unittest.TestCase):
    """isVoiceServerPid and otherLocalSessions in voice-common.sh."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.processes = []
        self.sessionsDir = pathlib.Path(self.home.name, ".cache/claude-voice/sessions")
        self.sessionsDir.mkdir(parents=True)

    def tearDown(self):
        for process in self.processes:
            process.kill()
            process.wait()
        self.home.cleanup()

    def start(self, name, code=sleepCode, *args):
        self.processes.append(fakeProcess(name, code, *args))
        return self.processes[-1].pid

    def helper(self, call):
        result = subprocess.run(["bash", "-c", f'source "$1"; {call}', "bash", str(scriptsDir / "voice-common.sh")],
                                capture_output=True, text=True, env={"HOME": self.home.name, "PATH": "/usr/bin:/bin"})
        return result.returncode == 0

    def test_the_server_and_its_audio_child_are_voice_server_processes(self):
        self.assertTrue(self.helper(f"isVoiceServerPid {self.start(toolPythonName, sleepCode, serverScript)}"))
        child = self.start("/x/pipecat-ai-mcp-server/bin/python", "from multiprocessing import process; " + sleepCode)
        self.assertTrue(self.helper(f"isVoiceServerPid {child}"))

    def test_other_programs_from_the_tool_folder_are_not_the_voice_server(self):
        # A stale PID file can come to name these: the tool's Python running another script, and an editor.
        self.assertFalse(self.helper(f"isVoiceServerPid {self.start(toolPythonName, sleepCode, 'scripts/smoke_test.py')}"))
        self.assertFalse(self.helper(f"isVoiceServerPid {self.start('vim', sleepCode, '/x/pipecat-ai-mcp-server/lib/agent.py')}"))

    def test_a_missing_or_malformed_pid_is_not_the_voice_server(self):
        self.assertFalse(self.helper("isVoiceServerPid 4194399"))
        self.assertFalse(self.helper('isVoiceServerPid ""'))
        self.assertFalse(self.helper('isVoiceServerPid "12; rm -rf x"'))

    def test_a_running_claude_voice_session_counts_and_stays_registered(self):
        other = self.start("bash", sleepCode, "/home/u/.local/bin/claude-voice")
        (self.sessionsDir / str(other)).touch()
        self.assertTrue(self.helper("otherLocalSessions 1"))
        self.assertTrue((self.sessionsDir / str(other)).exists())

    def test_the_callers_own_entry_does_not_count(self):
        own = self.start("bash", sleepCode, "/home/u/.local/bin/claude-voice")
        (self.sessionsDir / str(own)).touch()
        self.assertFalse(self.helper(f"otherLocalSessions {own}"))

    def test_stale_entries_are_removed_and_do_not_count(self):
        # A dead PID, a PID reused by an unrelated program in a folder named claude-voice, and a junk name.
        reused = self.start("vim", sleepCode, "/home/u/github/claude-voice/README.md")
        for name in ("4194399", str(reused), "not-a-pid"):
            (self.sessionsDir / name).touch()
        self.assertFalse(self.helper("otherLocalSessions 1"))
        self.assertEqual(list(self.sessionsDir.iterdir()), [])


class VoiceUpRestartTest(unittest.TestCase):
    """The helpers in voice-common.sh that decide whether voice-up reuses or restarts a running server."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.sleeper = None

    def tearDown(self):
        if self.sleeper is not None:
            self.sleeper.kill()
            self.sleeper.wait()
        self.home.cleanup()

    def decide(self, runTransport, runStopSecs, **env):
        """Return (transport, stopSecs, restart) as voice-up computes them against a running server."""
        script = ('source "$1"; transport="${CLAUDE_VOICE_TRANSPORT:-browser}"; stopSecs="${CLAUDE_VOICE_STOP_SECS:-0.8}"; '
                  'adoptRunningSettings "$2" "$3"; restart=no; runningSettingsDiffer "$2" "$3" && restart=yes; '
                  'echo "$transport $stopSecs $restart"')
        result = subprocess.run(["bash", "-c", script, "bash", str(scriptsDir / "voice-common.sh"), runTransport, runStopSecs],
                                capture_output=True, text=True, env={"HOME": self.home.name, "PATH": "/usr/bin:/bin", **env})
        self.assertEqual(result.returncode, 0, result.stderr)
        return tuple(result.stdout.split())

    def test_no_settings_reuses_a_local_server(self):
        self.assertEqual(self.decide("local", "1.2"), ("local", "1.2", "no"))

    def test_a_new_pause_keeps_the_running_transport(self):
        self.assertEqual(self.decide("local", "0.8", CLAUDE_VOICE_STOP_SECS="1.2"), ("local", "1.2", "yes"))

    def test_a_new_transport_keeps_the_running_pause(self):
        self.assertEqual(self.decide("browser", "1.5", CLAUDE_VOICE_TRANSPORT="local"), ("local", "1.5", "yes"))

    def test_the_same_pause_written_differently_is_not_a_change(self):
        self.assertEqual(self.decide("browser", "0.8", CLAUDE_VOICE_STOP_SECS="0.80"), ("browser", "0.80", "no"))

    def test_a_corrupt_transport_file_falls_back_to_the_defaults(self):
        self.assertEqual(self.decide("garbage", "soon"), ("browser", "0.8", "yes"))

    def serverIsOlder(self, fileAge):
        """Run serverOlderThanCode for a live process and a patched file fileAge seconds newer than now."""
        package = pathlib.Path(self.home.name, ".local/share/uv/tools/pipecat-ai-mcp-server/lib/python3.12/site-packages",
                               "pipecat_mcp_server")
        package.mkdir(parents=True)
        agent = package / "agent.py"
        agent.touch()
        self.sleeper = subprocess.Popen(["sleep", "60"])
        stamp = time.time() + fileAge
        os.utime(agent, (stamp, stamp))
        result = subprocess.run(["bash", "-c", 'source "$1"; serverOlderThanCode "$2"', "bash",
                                 str(scriptsDir / "voice-common.sh"), str(self.sleeper.pid)],
                                env={"HOME": self.home.name, "PATH": "/usr/bin:/bin"})
        return result.returncode == 0

    def test_a_server_started_before_the_code_was_patched_is_stale(self):
        self.assertTrue(self.serverIsOlder(120))

    def test_a_server_started_after_the_code_was_patched_is_current(self):
        self.assertFalse(self.serverIsOlder(-120))

    def test_a_process_that_is_gone_is_not_reported_stale(self):
        result = subprocess.run(["bash", "-c", 'source "$1"; serverOlderThanCode 4194399', "bash",
                                 str(scriptsDir / "voice-common.sh")], env={"HOME": self.home.name, "PATH": "/usr/bin:/bin"})
        self.assertNotEqual(result.returncode, 0)


class VoiceUpTtsDeviceTest(unittest.TestCase):
    """voice-up from a copy of the scripts, with a fake lsof, nvidia-smi and pipecat-mcp-server that records its
    environment, and a fake voice-down that stops nothing real."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.homeDir = pathlib.Path(self.home.name)
        self.server = None
        self.scripts = self.homeDir / "scripts"
        self.scripts.mkdir()
        for name in ("voice-up", "voice-common.sh"):
            shutil.copy(scriptsDir / name, self.scripts / name)
        writeExecutable(self.scripts / "voice-down", '#!/bin/sh\ntouch "$HOME/voice-down-called"; rm -f "$HOME/running-pid"\n')
        self.binDir = self.homeDir / "bin"
        self.binDir.mkdir()
        writeExecutable(self.binDir / "nvidia-smi", "#!/bin/sh\nexit 9\n")
        # The -t query names the running server; the plain query is the wait for the new server.
        writeExecutable(self.binDir / "lsof", '#!/bin/sh\ncase "$*" in\n'
                        '  *7860*) exit 1 ;;\n'
                        '  *" -t "*9090*) [ -f "$HOME/running-pid" ] && cat "$HOME/running-pid" ;;\n'
                        '  *9090*) [ -f "$HOME/started" ] ;;\n'
                        'esac\n')
        writeExecutable(self.binDir / "pipecat-mcp-server", '#!/bin/sh\nenv >"$HOME/server-env"; touch "$HOME/started"\n')

    def tearDown(self):
        if self.server is not None:
            self.server.kill()
            self.server.wait()
        self.home.cleanup()

    def setConfig(self, device):
        configFile = self.homeDir / ".config/claude-voice/voice.json"
        configFile.parent.mkdir(parents=True, exist_ok=True)
        configFile.write_text(f'{{"ttsDevice": "{device}"}}')

    def startRunningServer(self, ttsDevice):
        """A running server on 9090 whose environment holds the speech synthesis device it was started with."""
        env = {"PATH": "/usr/bin:/bin", "CLAUDE_VOICE_TTS_DEVICE": ttsDevice}
        self.server = fakeServer(env)
        (self.homeDir / "running-pid").write_text(f"{self.server.pid}\n")
        stateDir = self.homeDir / ".cache/claude-voice"
        stateDir.mkdir(parents=True, exist_ok=True)
        (stateDir / "transport").write_text("browser 0.8\n")

    def voiceUp(self, **env):
        return subprocess.run(["bash", str(self.scripts / "voice-up")], capture_output=True, text=True,
                              env={"HOME": self.home.name, "PATH": f"{self.binDir}:/usr/bin:/bin", "CLAUDE_VOICE_TRAY": "0",
                                   "CLAUDE_VOICE_STT_DEVICE": "cpu", **env})

    def serverEnv(self):
        lines = (self.homeDir / "server-env").read_text().splitlines()
        return dict(line.split("=", 1) for line in lines if "=" in line)

    def test_forced_cuda_without_the_gpu_runtime_exits_1(self):
        result = self.voiceUp(CLAUDE_VOICE_TTS_DEVICE="cuda")
        self.assertEqual(result.returncode, 1)
        self.assertIn("GPU speech runtime, which is not installed", result.stderr)
        self.assertFalse((self.homeDir / "started").exists())

    def test_cuda_from_the_voice_settings_without_the_gpu_runtime_warns_and_uses_the_cpu(self):
        self.setConfig("cuda")
        result = self.voiceUp()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("warning: ttsDevice cuda", result.stderr)
        self.assertEqual(self.serverEnv()["CLAUDE_VOICE_TTS_DEVICE"], "cpu")

    def test_tts_on_cuda_puts_the_nvidia_libraries_on_the_path_when_stt_is_on_the_cpu(self):
        sitePackages = installTtsRuntime(self.home.name)
        result = self.voiceUp(CLAUDE_VOICE_TTS_DEVICE="cuda")
        self.assertEqual(result.returncode, 0, result.stderr)
        env = self.serverEnv()
        self.assertEqual((env["CLAUDE_VOICE_STT_DEVICE"], env["CLAUDE_VOICE_TTS_DEVICE"]), ("cpu", "cuda"))
        self.assertIn(str(sitePackages / "nvidia/cudnn/lib"), env["LD_LIBRARY_PATH"].split(":"))
        self.assertEqual(env["CUDA_DEVICE_ORDER"], "PCI_BUS_ID")
        self.assertIn("speech synthesis on cuda", result.stdout)

    def test_a_forced_device_that_differs_from_the_running_server_restarts_it(self):
        installTtsRuntime(self.home.name)
        self.startRunningServer("cpu")
        result = self.voiceUp(CLAUDE_VOICE_TTS_DEVICE="cuda")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("drops voice for every Claude session", result.stderr)
        self.assertTrue((self.homeDir / "voice-down-called").exists())
        self.assertEqual(self.serverEnv()["CLAUDE_VOICE_TTS_DEVICE"], "cuda")

    def test_forcing_cuda_without_the_runtime_keeps_the_running_server(self):
        self.startRunningServer("cpu")
        result = self.voiceUp(CLAUDE_VOICE_TTS_DEVICE="cuda")
        self.assertEqual(result.returncode, 1)
        self.assertIn("GPU speech runtime, which is not installed", result.stderr)
        self.assertFalse((self.homeDir / "voice-down-called").exists())

    def test_the_same_forced_device_reuses_the_running_server(self):
        self.startRunningServer("cuda")
        result = self.voiceUp(CLAUDE_VOICE_TTS_DEVICE="cuda")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already running", result.stdout)
        self.assertIn("speech synthesis on cuda", result.stdout)
        self.assertFalse((self.homeDir / "voice-down-called").exists())

    def test_a_running_server_that_fell_back_reports_the_cpu(self):
        self.startRunningServer("cuda")
        (self.homeDir / ".cache/claude-voice/tts-cpu-fallback").touch()
        result = self.voiceUp()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("speech synthesis on cpu (fell back from cuda)", result.stdout)

    def test_forced_cuda_without_the_runtime_keeps_the_server_on_a_restart_for_another_setting(self):
        self.startRunningServer("cpu")
        result = self.voiceUp(CLAUDE_VOICE_TTS_DEVICE="cuda", CLAUDE_VOICE_STOP_SECS="1.5")
        self.assertEqual(result.returncode, 1)
        self.assertIn("GPU speech runtime, which is not installed", result.stderr)
        self.assertFalse((self.homeDir / "voice-down-called").exists())

    def test_the_voice_setting_does_not_restart_a_running_server(self):
        installTtsRuntime(self.home.name)
        self.setConfig("cuda")
        self.startRunningServer("cpu")
        result = self.voiceUp()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already running", result.stdout)
        self.assertIn("speech synthesis on cpu", result.stdout)
        self.assertFalse((self.homeDir / "voice-down-called").exists())


class DiagnoseTtsDeviceTest(unittest.TestCase):
    """The speech synthesis section of diagnose.sh while a voice server runs: it reports the server's device and
    never opens a CUDA session of its own."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.homeDir = pathlib.Path(self.home.name)
        self.stateDir = self.homeDir / ".cache/claude-voice"
        self.stateDir.mkdir(parents=True)
        self.binDir = self.homeDir / "bin"
        self.binDir.mkdir()
        writeExecutable(self.binDir / "nvidia-smi", "#!/bin/sh\nexit 9\n")
        writeExecutable(self.binDir / "lsof", "#!/bin/sh\nexit 1\n")
        self.server = None

    def tearDown(self):
        if self.server is not None:
            self.server.kill()
            self.server.wait()
        self.home.cleanup()

    def ttsSection(self, ttsDevice, *args):
        """Run diagnose.sh against a running fake server and return the lines of its speech synthesis section."""
        self.server = fakeServer({"PATH": "/usr/bin:/bin", "CLAUDE_VOICE_TTS_DEVICE": ttsDevice})
        (self.stateDir / "pipecat.pid").write_text(f"{self.server.pid}\n")
        result = subprocess.run(["bash", str(scriptsDir / "diagnose.sh"), *args], capture_output=True, text=True,
                                env={"HOME": self.home.name, "PATH": f"{self.binDir}:/usr/bin:/bin"})
        lines = result.stdout.splitlines()
        section = lines[lines.index("== Speech synthesis device") + 1:]
        return section[:next(i for i, line in enumerate(section) if line.startswith("=="))], lines

    def test_cuda_without_a_fallback_passes_and_skips_the_probe(self):
        section, _ = self.ttsSection("cuda")
        self.assertTrue(section[0].startswith("PASS  the running server is set to cuda, with no CPU fallback so far"), section)
        self.assertTrue(section[1].startswith("SKIP  CUDA load probe"), section)
        self.assertEqual(len(section), 2)

    def test_cuda_with_the_fallback_flag_warns(self):
        (self.stateDir / "tts-cpu-fallback").touch()
        section, _ = self.ttsSection("cuda")
        self.assertTrue(section[0].startswith("WARN  the running server asked for cuda, but Kokoro fell back"), section)

    def test_cpu_passes_without_a_probe(self):
        section, _ = self.ttsSection("cpu")
        self.assertEqual(section, ["PASS  CPU (from the running server)"])

    def test_network_skips_the_cuda_check_while_the_server_runs(self):
        _, lines = self.ttsSection("cuda", "--network")
        self.assertTrue(any(line.startswith("SKIP  CUDA provider network check") for line in lines), lines)
        self.assertFalse(any("CUDA provider)" in line for line in lines), lines)


class DiagnoseNetworkTest(unittest.TestCase):
    """diagnose.sh --network with no voice server running."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.binDir = pathlib.Path(self.home.name, "bin")
        self.binDir.mkdir()
        writeExecutable(self.binDir / "nvidia-smi", "#!/bin/sh\nexit 9\n")
        writeExecutable(self.binDir / "lsof", "#!/bin/sh\nexit 1\n")

    def tearDown(self):
        self.home.cleanup()

    def networkLines(self):
        result = subprocess.run(["bash", str(scriptsDir / "diagnose.sh"), "--network"], capture_output=True, text=True,
                                env={"HOME": self.home.name, "PATH": f"{self.binDir}:/usr/bin:/bin"})
        lines = result.stdout.splitlines()
        section = lines[lines.index("== Network") + 1:]
        return [line for line in section if line.startswith(("PASS", "WARN", "FAIL", "SKIP"))]

    def test_a_check_that_cannot_run_is_not_reported_as_a_connection(self):
        lines = self.networkLines()
        self.assertTrue(any(line.startswith("FAIL  network check did not run") for line in lines), lines)
        self.assertFalse(any("outbound connection" in line for line in lines), lines)

    def test_the_skipped_cuda_check_is_reported_when_the_gpu_runtime_is_installed(self):
        installTtsRuntime(self.home.name)
        lines = self.networkLines()
        self.assertTrue(any(line.startswith("SKIP  CUDA provider network check: speech synthesis resolves to the CPU")
                            for line in lines), lines)

    def test_no_cuda_line_without_the_gpu_runtime(self):
        self.assertFalse(any("CUDA provider" in line for line in self.networkLines()))


class VoiceTrayStateTest(unittest.TestCase):
    def test_state_table_passes(self):
        self.assertEqual(loadTray().stateFailures(), [])

    def test_every_state_has_a_tooltip_and_icons(self):
        tray = loadTray()
        for state, (title, icons, _dimmed) in tray.stateLooks.items():
            self.assertTrue(title and icons, state)
            self.assertIn(state, tray.fallbackColors)


if __name__ == "__main__":
    unittest.main()
