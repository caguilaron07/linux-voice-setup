"""Rerun and upgrade tests for the Python patcher embedded in patch-pipecat.sh.

The patcher runs against pristine copies of the pinned Pipecat sources, taken from the release wheels.
Set PIPECAT_WHEEL_DIR to a folder holding both wheels to run offline; otherwise they are downloaded
with pip, and the tests are skipped if that fails, or fail when CLAUDE_VOICE_REQUIRE_WHEELS=1.
"""

import concurrent.futures
import os
import pathlib
import shutil
import subprocess
import sys
import types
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


def unavailable(reason: str):
    """Skip when the wheels cannot be had, or fail when CLAUDE_VOICE_REQUIRE_WHEELS=1 (CI) forbids a skip."""
    if os.environ.get("CLAUDE_VOICE_REQUIRE_WHEELS") == "1":
        pytest.fail(reason)
    pytest.skip(reason)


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
            subprocess.run([sys.executable, "-m", "pip", "download", "--no-deps", "--only-binary=:all:", "-q",
                            "-d", wheelDir, *wheelPins], check=True, capture_output=True, timeout=300)
        except (subprocess.SubprocessError, OSError) as e:
            unavailable(f"pinned Pipecat wheels unavailable: {e}")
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
            unavailable(f"{member} not found in {wheelDir}")
    return outDir


@pytest.fixture
def workDir(pristineDir, tmp_path) -> pathlib.Path:
    """A fresh, writable copy of the pristine sources for one test."""
    target = tmp_path / "src"
    shutil.copytree(pristineDir, target)
    return target


def runPatcher(root: pathlib.Path) -> subprocess.CompletedProcess:
    """Run the embedded patcher on the files under root, as patch-pipecat.sh would."""
    paths = [str(root / member) for member in sourceFiles.values()]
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


def patchedAgent(root: pathlib.Path) -> str:
    patchedOnce(root)
    return (root / sourceFiles["agent"]).read_text()


def methodBody(agent: str, name: str) -> str:
    """Source of one PipecatMCPAgent method, up to the next method."""
    start = agent.index(f"    async def {name}(")
    return agent[start:agent.index("\n    async def ", start + 1)]


def test_stop_latches_voice_off_until_the_next_start(workDir):
    agent = patchedAgent(workDir)
    assert "self._lvsStopped = True" in methodBody(agent, "stop")
    assert "self._lvsStopped = False" in methodBody(agent, "start")
    for name in ("_lvsListen", "speak"):
        body = methodBody(agent, name)
        assert 'getattr(self, "_lvsStopped", False)' in body
        # The latch must come before the upstream auto-start, or the mic reopens first.
        assert body.index("_lvsStopped") < body.index("await self.start()")


def test_state_flags_are_cleared_on_disconnect_and_on_start(workDir):
    agent = patchedAgent(workDir)
    disconnect = agent[agent.index("async def on_disconnected("):agent.index("@user_aggregator.event_handler")]
    for flag in ("active", "speaking", "pending"):
        assert f'lvsSetState("{flag}", False)' in disconnect
    start = methodBody(agent, "start")
    for flag in ("speaking", "listening", "pending"):
        assert f'lvsSetState("{flag}", False)' in start


def loadVoiceConfig(agent: str, home: pathlib.Path):
    """Run the injected voice config block on its own and return its namespace."""
    block = agent[agent.index("# linux-voice-setup patch: voice config. ~/.config"):agent.index("# linux-voice-setup patch: mic mute. While")]

    class Logger:
        warnings = []

        def warning(self, message):
            self.warnings.append(message)

    class HomeOs:
        """The os module with expanduser pointed at a temp home."""
        class path:
            @staticmethod
            def expanduser(value):
                return value.replace("~", str(home), 1)

    scope = {"os": HomeOs, "logger": Logger()}
    exec(block, scope)
    return scope


def test_voice_config_reads_the_file_and_falls_back_on_bad_values(workDir, tmp_path):
    scope = loadVoiceConfig(patchedAgent(workDir), tmp_path)
    assert scope["lvsVoiceConfig"]() == scope["LVS_DEFAULTS"]
    configFile = tmp_path / ".config/claude-voice/voice.json"
    configFile.parent.mkdir(parents=True)
    configFile.write_text('{"voice": "bm_george", "speed": 1.4, "noiseSuppression": true}')
    assert scope["lvsVoiceConfig"]() == {"voice": "bm_george", "speed": 1.4, "noiseSuppression": True}
    configFile.write_text('{"voice": "", "speed": 9, "noiseSuppression": "yes"}')
    assert scope["lvsVoiceConfig"]() == scope["LVS_DEFAULTS"]
    for broken in ("{not json", "[1, 2]"):
        configFile.write_text(broken)
        assert scope["lvsVoiceConfig"]() == scope["LVS_DEFAULTS"]
    assert scope["logger"].warnings


def test_server_defaults_match_voice_config(workDir, tmp_path):
    serverDefaults = loadVoiceConfig(patchedAgent(workDir), tmp_path)["LVS_DEFAULTS"]
    text = scriptPath.with_name("voice-config").read_text()
    line = next(l for l in text.splitlines() if l.startswith("defaults = "))
    scope = {}
    exec(line, scope)
    assert {k: v for k, v in scope["defaults"].items() if k not in ("sttModel", "ttsDevice")} == serverDefaults


def test_ambiguous_upstream_code_stops_without_writing(workDir):
    kokoroFile = workDir / sourceFiles["kokoro"]
    kokoro = kokoroFile.read_text()
    line = "text, voice=self._voice_id, lang=self._lang_code, speed=1.0\n"
    assert kokoro.count(line) == 1
    kokoroFile.write_text(kokoro + "# " + line)
    before = snapshot(workDir)
    result = runPatcher(workDir)
    assert result.returncode != 0
    assert "appears 2 times" in result.stderr
    assert snapshot(workDir) == before


ttsDeviceHead = "# linux-voice-setup patch: TTS device. Kokoro runs on CLAUDE_VOICE_TTS_DEVICE"
ttsDeviceAnchor = "class KokoroTTSService(TTSService):\n"


class FakeLogger:
    def __init__(self):
        self.warnings, self.infos = [], []

    def warning(self, message):
        self.warnings.append(message)

    def info(self, message):
        self.infos.append(message)


def fakeOnnxruntime(cudaLoads: bool = True):
    """A stand-in onnxruntime module. Sessions record their options and providers; flags on the module make
    CUDA fail to load, or make run() fail on CUDA or on the CPU."""
    rt = types.ModuleType("onnxruntime")
    rt.sessions, rt.cudaLoads, rt.cudaRunFails, rt.cpuRunFails = [], cudaLoads, False, False

    class SessionOptions:
        def __init__(self):
            self.log_severity_level = 2
            self.intra_op_num_threads = 0

    class InferenceSession:
        def __init__(self, path, sess_options=None, providers=None):
            self._model_path, self.options, self.providers = path, sess_options, list(providers)
            names = [p[0] if isinstance(p, tuple) else p for p in self.providers]
            self.effective = names if rt.cudaLoads else [n for n in names if n != "CUDAExecutionProvider"]
            rt.sessions.append(self)

        def get_providers(self):
            return self.effective

        def run(self, outputNames, inputFeed, runOptions=None):
            onCuda = self.effective[0] == "CUDAExecutionProvider"
            if (rt.cudaRunFails and onCuda) or (rt.cpuRunFails and not onCuda):
                raise RuntimeError("fake run failure")
            return ["cuda" if onCuda else "cpu"]

    rt.SessionOptions, rt.InferenceSession = SessionOptions, InferenceSession
    return rt


class FakeKokoro:
    """kokoro_onnx.Kokoro reduced to what lvsKokoro uses: from_session, get_voices and create."""
    createFails = False

    @classmethod
    def from_session(cls, session, voicesPath):
        instance = cls()
        instance.sess, instance.created = session, []
        return instance

    def get_voices(self):
        return ["af_heart", "am_michael"]

    def create(self, text, voice, lang, speed):
        if self.createFails:
            raise RuntimeError("fake warm-up failure")
        self.created.append(voice)
        return self.sess.run(None, {"text": text})


@pytest.fixture
def ttsBlock(workDir) -> str:
    patchedOnce(workDir)
    kokoro = (workDir / sourceFiles["kokoro"]).read_text()
    return kokoro[kokoro.index(ttsDeviceHead):kokoro.index(ttsDeviceAnchor)]


@pytest.fixture
def loadTts(ttsBlock, monkeypatch, tmp_path):
    """Run the injected TTS device block with a fake onnxruntime and HOME in a temp dir; return its namespace."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_VOICE_TTS_DEVICE", raising=False)
    monkeypatch.setenv("CLAUDE_VOICE_TTS_THREADS", "6")
    (tmp_path / ".cache/claude-voice").mkdir(parents=True)

    def load(rt):
        monkeypatch.setitem(sys.modules, "onnxruntime", rt)
        scope = {"os": os, "logger": FakeLogger(), "Kokoro": FakeKokoro}
        exec(ttsBlock, scope)
        return scope
    return load


def fallbackFlag(home: pathlib.Path) -> pathlib.Path:
    return home / ".cache/claude-voice/tts-cpu-fallback"


@pytest.mark.parametrize("device, expected", [
    ("cuda", [("CUDAExecutionProvider", {"device_id": 0}), "CPUExecutionProvider"]),
    ("cpu", ["CPUExecutionProvider"]),
    (None, ["CPUExecutionProvider"]),
    ("bogus", ["CPUExecutionProvider"]),
])
def test_tts_device_providers(loadTts, monkeypatch, device, expected):
    rt = fakeOnnxruntime()
    scope = loadTts(rt)
    if device is not None:
        monkeypatch.setenv("CLAUDE_VOICE_TTS_DEVICE", device)
    kokoro = scope["lvsKokoro"]("/models/kokoro.onnx", "/models/voices.bin", "af_heart")
    assert {repr(s.providers) for s in rt.sessions} == {repr(expected)}
    for session in rt.sessions:
        assert not any("Tensorrt" in str(p) for p in session.providers)
        assert session.options.log_severity_level == 3
        assert session.options.intra_op_num_threads == 6
    # Only a CUDA session gets the warm-up synthesis.
    assert kokoro.created == (["af_heart"] if device == "cuda" else [])
    assert kokoro.sess._model_path == "/models/kokoro.onnx"


def test_tts_load_fallback_sets_flag(loadTts, monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_VOICE_TTS_DEVICE", "cuda")
    rt = fakeOnnxruntime(cudaLoads=False)
    scope = loadTts(rt)
    kokoro = scope["lvsKokoro"]("/m.onnx", "/v.bin", "af_heart")
    assert kokoro.sess.lvsDevice == "cpu"
    assert fallbackFlag(tmp_path).exists()
    assert fallbackFlag(tmp_path).read_bytes() == b""
    assert scope["logger"].warnings
    assert scope["logger"].infos == ["TTS on cpu"]
    rt.cudaLoads = True
    kokoro = scope["lvsKokoro"]("/m.onnx", "/v.bin", "af_heart")
    assert kokoro.sess.lvsDevice == "cuda"
    assert not fallbackFlag(tmp_path).exists()


def test_tts_run_fallback(loadTts, tmp_path):
    rt = fakeOnnxruntime()
    scope = loadTts(rt)
    session = scope["LvsTtsSession"]("/m.onnx", "cuda")
    assert session.run(None, {}) == ["cuda"]
    rt.cudaRunFails = True
    assert session.run(None, {}) == ["cpu"]
    assert session.lvsDevice == "cpu"
    assert fallbackFlag(tmp_path).exists()
    rt.cudaRunFails = False
    assert session.run(None, {}) == ["cpu"]
    assert len(rt.sessions) == 2


def test_tts_run_fallback_reraises_when_the_cpu_fails_too(loadTts, tmp_path):
    rt = fakeOnnxruntime()
    scope = loadTts(rt)
    session = scope["LvsTtsSession"]("/m.onnx", "cuda")
    rt.cudaRunFails = rt.cpuRunFails = True
    with pytest.raises(RuntimeError):
        session.run(None, {})
    assert session.lvsDevice == "cuda"
    assert not fallbackFlag(tmp_path).exists()
    # The CPU session built for the failed retry is reused, not built again.
    with pytest.raises(RuntimeError):
        session.run(None, {})
    assert len(rt.sessions) == 2
    rt.cudaRunFails = rt.cpuRunFails = False
    assert session.run(None, {}) == ["cuda"]
    rt.cudaRunFails = True
    assert session.run(None, {}) == ["cpu"]
    assert len(rt.sessions) == 2


def test_tts_run_fallback_from_many_threads_builds_one_cpu_session(loadTts):
    rt = fakeOnnxruntime()
    scope = loadTts(rt)
    session = scope["LvsTtsSession"]("/m.onnx", "cuda")
    rt.cudaRunFails = True
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: session.run(None, {}), range(16)))
    assert results == [["cpu"]] * 16
    assert len(rt.sessions) == 2


def test_tts_cpu_run_error_is_not_retried(loadTts):
    rt = fakeOnnxruntime()
    scope = loadTts(rt)
    session = scope["LvsTtsSession"]("/m.onnx", "cpu")
    rt.cpuRunFails = True
    with pytest.raises(RuntimeError):
        session.run(None, {})
    assert len(rt.sessions) == 1


def fakeSysfs(root: pathlib.Path, cores: dict, pCores: str | None = None) -> pathlib.Path:
    """A sysfs tree: cores maps a CPU number to its core id; pCores is the cpu_core list of a hybrid CPU."""
    for cpu, coreId in cores.items():
        topology = root / f"devices/system/cpu/cpu{cpu}/topology"
        topology.mkdir(parents=True)
        (topology / "physical_package_id").write_text("0\n")
        (topology / "core_id").write_text(f"{coreId}\n")
    if pCores is not None:
        (root / "devices/cpu_core").mkdir(parents=True)
        (root / "devices/cpu_core/cpus").write_text(pCores + "\n")
    return root


def test_tts_threads_sysfs(loadTts, monkeypatch, tmp_path):
    scope = loadTts(fakeOnnxruntime())
    monkeypatch.delenv("CLAUDE_VOICE_TTS_THREADS")
    threads = scope["lvsTtsThreads"]
    # Hybrid: 6 P-cores with two threads each (CPUs 0-11) and 8 E-cores (CPUs 12-19).
    hybrid = fakeSysfs(tmp_path / "hybrid", {**{c: c // 2 for c in range(12)}, **{c: c for c in range(12, 20)}}, "0-11")
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: set(range(20)))
    assert threads(str(hybrid)) == 6
    # Pinned to E-cores only: those are the cores it can use.
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: {12, 13, 14, 15})
    assert threads(str(hybrid)) == 4
    # Not hybrid: 8 cores with two threads each count as 8.
    plain = fakeSysfs(tmp_path / "plain", {c: c % 8 for c in range(16)})
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: set(range(16)))
    assert threads(str(plain)) == 8
    assert threads(str(tmp_path / "missing")) == 0
    assert not scope["logger"].warnings
    monkeypatch.setenv("CLAUDE_VOICE_TTS_THREADS", "4")
    assert threads(str(plain)) == 4
    for bad in ("0", "x", "-2", "\u00b2", "\u0663"):
        monkeypatch.setenv("CLAUDE_VOICE_TTS_THREADS", bad)
        assert threads(str(plain)) == 8
    assert len(scope["logger"].warnings) == 5


def test_tts_warmup_failure_swallowed(loadTts, monkeypatch):
    monkeypatch.setenv("CLAUDE_VOICE_TTS_DEVICE", "cuda")
    monkeypatch.setattr(FakeKokoro, "createFails", True)
    scope = loadTts(fakeOnnxruntime())
    kokoro = scope["lvsKokoro"]("/m.onnx", "/v.bin", "no_such_voice")
    assert isinstance(kokoro, FakeKokoro)
    assert any("warm-up" in w for w in scope["logger"].warnings)


def test_tts_warmup_uses_a_known_voice(loadTts, monkeypatch):
    monkeypatch.setenv("CLAUDE_VOICE_TTS_DEVICE", "cuda")
    scope = loadTts(fakeOnnxruntime())
    assert scope["lvsKokoro"]("/m.onnx", "/v.bin", "no_such_voice").created == ["af_heart"]


def test_tts_block_marker_update(workDir):
    fresh = patchedOnce(workDir)
    kokoroFile = workDir / sourceFiles["kokoro"]
    kokoro = kokoroFile.read_text()
    line = '    options.log_severity_level = 3\n'
    assert kokoro.count(line) == 1
    kokoroFile.write_text(kokoro.replace(line, '    options.log_severity_level = 2\n'))
    result = runPatcher(workDir)
    assert result.returncode == 0, result.stderr
    assert "tts device patch updated in kokoro_tts.py" in result.stdout
    assert snapshot(workDir) == fresh
    assert fresh["kokoro"].count(ttsDeviceHead) == 1
    assert fresh["kokoro"].count(ttsDeviceAnchor) == 1
