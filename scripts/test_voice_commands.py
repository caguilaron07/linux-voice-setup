"""Tests for voice-mute, voice-status-line and the voice-tray state logic. Run: python3 -m pytest -q"""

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


def fakeProcess(name, code=sleepCode, *args):
    """Start a sleeping Python process whose command line reads `name -c code args`. The caller kills it."""
    process = subprocess.Popen(["bash", "-c", 'name="$1"; shift; exec -a "$name" "$@"', "bash", name,
                                sys.executable, "-c", code, *args])
    for _ in range(100):
        try:
            if pathlib.Path(f"/proc/{process.pid}/cmdline").read_bytes().startswith(name.encode() + b"\0"):
                return process
        except OSError:
            pass
        time.sleep(0.02)
    process.kill()
    raise AssertionError("fake process did not start")


def fakeServer():
    """A process whose command line matches the voice server's."""
    return fakeProcess(toolPythonName, sleepCode, serverScript)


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
