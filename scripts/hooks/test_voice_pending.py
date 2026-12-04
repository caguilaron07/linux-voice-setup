"""Tests for voice-pending.sh. Run: python3 -m unittest discover -s scripts/hooks"""

import json
import pathlib
import subprocess
import tempfile
import unittest

hookPath = pathlib.Path(__file__).with_name("voice-pending.sh")


class VoicePendingHookTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.stateDir = pathlib.Path(self.home.name, ".cache", "claude-voice")
        self.stateDir.mkdir(parents=True)

    def tearDown(self):
        self.home.cleanup()

    def runHook(self, **payload):
        result = subprocess.run(
            ["bash", str(hookPath)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env={"HOME": self.home.name, "PATH": "/usr/bin:/bin"},
            check=True,
        )
        return result.stdout.strip()

    def setFlag(self):
        (self.stateDir / "pending").touch()

    def setOwner(self, sessionId):
        (self.stateDir / "voice-session").write_text(sessionId + "\n")

    def test_stays_silent_without_queued_speech(self):
        self.assertEqual(self.runHook(tool_name="Bash", session_id="s1"), "")

    def test_tells_the_owner_session_to_listen(self):
        self.setFlag()
        self.setOwner("s1")
        output = json.loads(self.runHook(tool_name="Bash", session_id="s1"))
        self.assertIn("mcp__pipecat__listen", output["hookSpecificOutput"]["additionalContext"])

    def test_tells_any_session_when_no_owner_is_recorded(self):
        self.setFlag()
        self.assertNotEqual(self.runHook(tool_name="Bash", session_id="s1"), "")

    def test_never_nags_right_after_listen(self):
        self.setFlag()
        self.assertEqual(self.runHook(tool_name="mcp__pipecat__listen", session_id="s1"), "")

    def test_ignores_other_sessions(self):
        self.setFlag()
        self.setOwner("s1")
        self.assertEqual(self.runHook(tool_name="Bash", session_id="s2"), "")

    def test_ignores_subagents(self):
        self.setFlag()
        self.setOwner("s1")
        self.assertEqual(self.runHook(tool_name="Bash", session_id="s1", agent_id="a1"), "")

    def test_start_records_the_owner_session(self):
        self.assertEqual(self.runHook(tool_name="mcp__pipecat__start", session_id="s9"), "")
        self.assertEqual((self.stateDir / "voice-session").read_text().strip(), "s9")

    def test_survives_malformed_input(self):
        self.setFlag()
        result = subprocess.run(
            ["bash", str(hookPath)], input="not json", capture_output=True, text=True,
            env={"HOME": self.home.name, "PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
