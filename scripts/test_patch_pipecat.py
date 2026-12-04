"""Rerun and upgrade tests for the Python patcher embedded in patch-pipecat.sh.

The patcher runs against pristine copies of the pinned Pipecat sources, taken from the release wheels.
Set PIPECAT_WHEEL_DIR to a folder holding both wheels to run offline; otherwise they are downloaded
with pip, and the tests are skipped if that fails.
"""

import os
import pathlib
import shutil
import subprocess
import sys
import zipfile

import pytest

scriptPath = pathlib.Path(__file__).with_name("patch-pipecat.sh")
wheelPins = ("pipecat-ai-mcp-server==0.0.12", "pipecat-ai==0.0.101")
sourceFiles = {
    "run": "pipecat/runner/run.py",
    "agent": "pipecat_mcp_server/agent.py",
    "ipc": "pipecat_mcp_server/agent_ipc.py",
    "kokoro": "pipecat_mcp_server/processors/kokoro_tts.py",
}
# The three patches of the first Linux release, as (file, upstream text, patched text). An install made
# by that script must upgrade in place.
firstReleasePatches = (
    ("run",
     '        if request_data.get("enableDefaultIceServers"):\n            result["iceConfig"]',
     '        # linux-voice-setup patch: localhost needs no STUN; never send the peer to Google STUN.\n'
     '        if False and request_data.get("enableDefaultIceServers"):\n            result["iceConfig"]'),
    ("agent",
     "            if message.content:\n"
     "                await self._user_speech_queue.put(message.content)",
     "            # linux-voice-setup patch: drop an utterance already queued or heard in the last 15 s.\n"
     "            import time as _t\n"
     "            norm = (message.content or \"\").strip().lower()\n"
     "            last = getattr(self, \"_lvsLastUtterance\", (None, 0.0))\n"
     "            pending = [str(x).strip().lower() for x in list(self._user_speech_queue._queue)]\n"
     "            if norm and norm not in pending and not (norm == last[0] and _t.monotonic() - last[1] < 15):\n"
     "                self._lvsLastUtterance = (norm, _t.monotonic())\n"
     "                await self._user_speech_queue.put(message.content)"),
    ("agent",
     '            return WhisperSTTService(model="Systran/faster-distil-whisper-large-v3")',
     '            # linux-voice-setup patch: STT model, device and compute type come from the environment.\n'
     '            import os as _os\n'
     '            return WhisperSTTService(\n'
     '                model=_os.environ.get("CLAUDE_VOICE_STT_MODEL", "Systran/faster-distil-whisper-large-v3"),\n'
     '                device=_os.environ.get("CLAUDE_VOICE_STT_DEVICE", "auto"),\n'
     '                compute_type=_os.environ.get("CLAUDE_VOICE_STT_COMPUTE", "default"),\n'
     '            )'),
)


def patcherCode() -> str:
    """Return the Python program between the `<<'PY'` heredoc markers in patch-pipecat.sh."""
    text = scriptPath.read_text()
    start = text.index("<<'PY'\n") + len("<<'PY'\n")
    end = text.index("\nPY\n", start)
    return text[start:end]


@pytest.fixture(scope="session")
def pristineDir(tmp_path_factory) -> pathlib.Path:
    """Extract the four patched source files from the pinned wheels once per test session."""
    wheelDir = os.environ.get("PIPECAT_WHEEL_DIR")
    if not wheelDir:
        wheelDir = str(tmp_path_factory.mktemp("wheels"))
        try:
            subprocess.run([sys.executable, "-m", "pip", "download", "--no-deps", "-q", "-d", wheelDir, *wheelPins],
                           check=True, capture_output=True, timeout=300)
        except (subprocess.SubprocessError, OSError) as e:
            pytest.skip(f"pinned Pipecat wheels unavailable: {e}")
    outDir = tmp_path_factory.mktemp("pristine")
    wheels = list(pathlib.Path(wheelDir).glob("*.whl"))
    for member in sourceFiles.values():
        for wheel in wheels:
            with zipfile.ZipFile(wheel) as z:
                if member in z.namelist():
                    (outDir / member).parent.mkdir(parents=True, exist_ok=True)
                    (outDir / member).write_bytes(z.read(member))
                    break
        else:
            pytest.skip(f"{member} not found in {wheelDir}")
    return outDir


@pytest.fixture
def workDir(pristineDir, tmp_path) -> pathlib.Path:
    """A fresh, writable copy of the pristine sources for one test."""
    target = tmp_path / "src"
    shutil.copytree(pristineDir, target)
    return target


def runPatcher(root: pathlib.Path) -> subprocess.CompletedProcess:
    """Run the embedded patcher on the files under root, as patch-pipecat.sh would."""
    paths = [str(root / sourceFiles[k]) for k in ("run", "agent", "ipc", "kokoro")]
    return subprocess.run([sys.executable, "-c", patcherCode(), *paths], capture_output=True, text=True, timeout=60)


def snapshot(root: pathlib.Path) -> dict:
    return {k: (root / v).read_text() for k, v in sourceFiles.items()}


def patchedOnce(root: pathlib.Path) -> dict:
    result = runPatcher(root)
    assert result.returncode == 0, result.stderr
    return snapshot(root)


def test_first_run_applies_every_patch(workDir):
    result = runPatcher(workDir)
    assert result.returncode == 0, result.stderr
    assert "already applied" not in result.stdout
    agent = (workDir / sourceFiles["agent"]).read_text()
    assert agent.count("if runner_args is None:") == 1
    for member in sourceFiles.values():
        compile((workDir / member).read_text(), member, "exec")


def test_second_and_third_runs_change_nothing(workDir):
    first = patchedOnce(workDir)
    for _ in range(2):
        result = runPatcher(workDir)
        assert result.returncode == 0, result.stderr
        lines = result.stdout.strip().splitlines()
        assert lines and all("already applied" in line for line in lines)
        assert snapshot(workDir) == first


def test_install_from_the_first_release_is_upgraded_in_place(workDir, pristineDir, tmp_path):
    fresh = patchedOnce(workDir)
    legacyDir = tmp_path / "legacy"
    shutil.copytree(pristineDir, legacyDir)
    for name, old, new in firstReleasePatches:
        target = legacyDir / sourceFiles[name]
        text = target.read_text()
        assert text.count(old) == 1
        target.write_text(text.replace(old, new, 1))
    result = runPatcher(legacyDir)
    assert result.returncode == 0, result.stderr
    for label in ("STUN", "dedupe", "STT settings"):
        assert f"{label} patch already applied" in result.stdout
    assert snapshot(legacyDir) == fresh


def test_older_local_audio_block_is_updated(workDir):
    fresh = patchedOnce(workDir)
    agentFile = workDir / sourceFiles["agent"]
    noiseLines = ("        # linux-voice-setup patch: RNNoise noise suppression on the local mic, when the voice config turns it on.\n"
                  "        noiseFilter = RNNoiseFilter() if lvsVoiceConfig()[\"noiseSuppression\"] else None\n"
                  "        localParams = LocalAudioTransportParams(audio_in_enabled=True, audio_out_enabled=True, audio_in_filter=noiseFilter)\n")
    oldLine = "        localParams = LocalAudioTransportParams(audio_in_enabled=True, audio_out_enabled=True)\n"
    agent = agentFile.read_text()
    assert agent.count(noiseLines) == 1
    agentFile.write_text(agent.replace(noiseLines, oldLine, 1))
    result = runPatcher(workDir)
    assert result.returncode == 0, result.stderr
    assert "local audio patch updated in agent.py" in result.stdout
    assert snapshot(workDir) == fresh


def test_voice_config_block_with_an_old_default_is_updated(workDir):
    fresh = patchedOnce(workDir)
    agentFile = workDir / sourceFiles["agent"]
    agent = agentFile.read_text()
    assert agent.count('    "noiseSuppression": False,\n') == 1
    agentFile.write_text(agent.replace('    "noiseSuppression": False,\n', '    "noiseSuppression": True,\n'))
    result = runPatcher(workDir)
    assert result.returncode == 0, result.stderr
    assert "voice config patch updated in agent.py" in result.stdout
    assert snapshot(workDir) == fresh


def test_duplicated_local_audio_block_stops_without_writing(workDir):
    patchedOnce(workDir)
    agentFile = workDir / sourceFiles["agent"]
    agent = agentFile.read_text()
    marker = "    # linux-voice-setup patch: no runner args means local audio through the default devices.\n"
    start = agent.index(marker)
    end = agent.index("    transport_params = {}\n", start)
    agentFile.write_text(agent[:end] + agent[start:end] + agent[end:])
    before = snapshot(workDir)
    result = runPatcher(workDir)
    assert result.returncode != 0
    assert "applied more than once" in result.stderr
    assert snapshot(workDir) == before


def test_changed_upstream_code_stops_without_writing(workDir):
    kokoroFile = workDir / sourceFiles["kokoro"]
    kokoro = kokoroFile.read_text()
    assert kokoro.count("speed=1.0\n") == 1
    kokoroFile.write_text(kokoro.replace("speed=1.0\n", "speed=1.25\n"))
    before = snapshot(workDir)
    result = runPatcher(workDir)
    assert result.returncode != 0
    assert "expected code for the speed patch not found" in result.stderr
    assert snapshot(workDir) == before
