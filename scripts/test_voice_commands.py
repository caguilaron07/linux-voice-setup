"""Tests for voice-mute, voice-status-line and the voice-tray state logic. Run: python3 -m pytest -q"""

import importlib.machinery
import importlib.util
import os
import pathlib
import subprocess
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

    def run_(self, script, *args):
        """Run a script with HOME pointed at the temp dir; stdout is a pipe, as under a keyboard shortcut."""
        # A PATH without notify-send keeps the tests from popping up desktop notifications.
        binDir = pathlib.Path(self.home.name, "bin")
        binDir.mkdir(exist_ok=True)
        for tool in ("bash", "cat", "date", "grep", "mkdir", "chmod", "rm", "sed"):
            link = binDir / tool
            if not link.exists():
                for folder in ("/usr/bin", "/bin"):
                    if os.path.exists(f"{folder}/{tool}"):
                        link.symlink_to(f"{folder}/{tool}")
                        break
        return subprocess.run(["bash", str(scriptsDir / script), *args], input="{}", capture_output=True, text=True,
                              env={"HOME": self.home.name, "PATH": str(binDir)})

    def startFakeServer(self):
        """A process whose command line looks like the voice server, with its PID in the PID file."""
        self.server = subprocess.Popen(["bash", "-c", 'exec -a "/x/pipecat-ai-mcp-server/bin/python" sleep 60'])
        self.stateDir.mkdir(parents=True, exist_ok=True)
        (self.stateDir / "pipecat.pid").write_text(f"{self.server.pid}\n")
        # exec replaces bash at once, but give /proc a moment to show the new name.
        for _ in range(50):
            if b"pipecat-ai-mcp-server/" in pathlib.Path(f"/proc/{self.server.pid}/cmdline").read_bytes():
                return
            subprocess.run(["sleep", "0.02"])
        self.fail("fake server did not start")

    def setFlags(self, *names):
        self.stateDir.mkdir(parents=True, exist_ok=True)
        for name in names:
            (self.stateDir / name).touch()


class VoiceMuteTest(VoiceCommandTest):
    def test_status_is_live_before_anything_is_muted(self):
        self.assertEqual(self.run_("voice-mute", "status").stdout.strip(), "live")

    def test_on_creates_an_empty_flag_in_a_private_directory(self):
        result = self.run_("voice-mute", "on")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Mic muted", result.stdout)
        self.assertEqual((self.stateDir / "muted").stat().st_size, 0)
        self.assertEqual(self.stateDir.stat().st_mode & 0o777, 0o700)

    def test_off_removes_the_flag_and_is_safe_to_repeat(self):
        self.run_("voice-mute", "on")
        for _ in range(2):
            result = self.run_("voice-mute", "off")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Mic live", result.stdout)
        self.assertFalse((self.stateDir / "muted").exists())

    def test_toggle_is_the_default_and_flips_each_time(self):
        self.assertIn("Mic muted", self.run_("voice-mute").stdout)
        self.assertEqual(self.run_("voice-mute", "status").stdout.strip(), "muted")
        self.assertIn("Mic live", self.run_("voice-mute", "toggle").stdout)
        self.assertEqual(self.run_("voice-mute", "status").stdout.strip(), "live")

    def test_unknown_command_is_rejected_without_changing_state(self):
        result = self.run_("voice-mute", "louder")
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.stateDir / "muted").exists())


class VoiceStatusLineTest(VoiceCommandTest):
    def statusLine(self):
        result = self.run_("voice-status-line")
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
