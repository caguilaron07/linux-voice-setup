#!/usr/bin/env bash
# patch-pipecat.sh: idempotent local patches for the pinned Pipecat MCP server install.
#  1. Never hand the WebRTC peer Google's STUN server (localhost needs none).
#  2. Drop an utterance identical to one already queued or delivered in the last 15 s
#     (one spoken sentence was delivered 2-3 times while Claude was busy, in testing).
#  3. Read the faster-whisper model, device and compute type from the environment (voice-up sets them),
#     so speech recognition can run on an NVIDIA GPU or be forced to the CPU.
#  4. With CLAUDE_VOICE_TRANSPORT=local, skip the web runner and use the default mic and speakers
#     through PyAudio (LocalAudioTransport). No echo cancellation, so wear headphones.
#  5. Wait 0.8 s of silence (CLAUDE_VOICE_STOP_SECS) before ending a turn instead of 0.2 s.
#  6. With local audio, ignore the mic while Claude speaks so its own voice never becomes a user turn.
#  7. Touch an empty flag file (~/.cache/claude-voice/pending) while speech waits in the queue, so the
#     PostToolUse hook can tell Claude to listen mid-task. The words themselves stay in memory.
#  8. On stop(), after the pipeline drains, drop unheard speech and remove that flag, so speech left
#     when privacy mode starts never triggers the hook or replays on the next listen(). After stop(),
#     listen() and speak() no longer restart the pipeline on their own; only a new start() does.
#  9. Mic mute: while ~/.cache/claude-voice/muted exists (scripts/voice-mute), replace mic audio with
#     silence before voice detection and speech-to-text, so nothing said is heard or queued.
# 10. Voice config: ~/.config/claude-voice/voice.json (scripts/voice-config) sets the Kokoro voice, speaking
#     speed, and RNNoise noise suppression. Read on every start(); bad values fall back.
# 11. Voice state: empty `active`, `listening`, and `speaking` flag files in ~/.cache/claude-voice while voice
#     is on, while listen() waits, and while Claude's voice plays, so the terminal status line
#     (scripts/voice-status-line) and the tray icon (scripts/voice-tray) can show them. The flags are
#     cleared on stop(), when the browser disconnects, and when a new start() begins.
# 12. TTS device: Kokoro runs on CLAUDE_VOICE_TTS_DEVICE (cuda or cpu; voice-up resolves it) with explicit
#     ONNX Runtime providers, never TensorRT. On cuda it warms up once, and a CUDA failure at load or during
#     synthesis moves Kokoro to the CPU and leaves an empty ~/.cache/claude-voice/tts-cpu-fallback flag.
#     CPU threads default to one per performance core (CLAUDE_VOICE_TTS_THREADS overrides).
# Every target is checked before any file is written, so a Pipecat version change never leaves a
# half-patched install. Rerun after any `uv tool install --reinstall pipecat-ai-mcp-server`.
set -euo pipefail
toolPython="$HOME/.local/share/uv/tools/pipecat-ai-mcp-server/bin/python"
[[ -x "$toolPython" ]] || { echo "patch-pipecat: Pipecat MCP server not installed" >&2; exit 1; }
probeOut="$("$toolPython" -c '
import pipecat.runner.run as r, pipecat_mcp_server.agent as a, pipecat_mcp_server.agent_ipc as i
import pipecat_mcp_server.processors.kokoro_tts as k
print(r.__file__); print(a.__file__); print(i.__file__); print(k.__file__)' 2>&1)" || {
  echo "patch-pipecat: could not import the Pipecat modules to patch:" >&2
  echo "$probeOut" >&2
  exit 1
}
# The last four lines are the paths; import-time log lines may come first.
mapfile -t patchPaths < <(tail -4 <<<"$probeOut")
"$toolPython" - "${patchPaths[@]}" <<'PY'
import pathlib, sys

runPath, agentPath, ipcPath, kokoroPath = (pathlib.Path(p) for p in sys.argv[1:5])
vadNew = ("                # linux-voice-setup patch: 0.2 s of silence cut turns mid-sentence; default 0.8 s.\n"
          "                vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=float(os.environ.get(\"CLAUDE_VOICE_STOP_SECS\", \"0.8\")))),\n")
dedupeNew = ("            # linux-voice-setup patch: drop an utterance already queued or heard in the last 15 s.\n"
             "            import time as _t\n"
             "            norm = (message.content or \"\").strip().lower()\n"
             "            last = getattr(self, \"_lvsLastUtterance\", (None, 0.0))\n"
             "            pending = [str(x).strip().lower() for x in list(self._user_speech_queue._queue)]\n"
             "            if norm and norm not in pending and not (norm == last[0] and _t.monotonic() - last[1] < 15):\n"
             "                self._lvsLastUtterance = (norm, _t.monotonic())\n"
             "                await self._user_speech_queue.put(message.content)")

latchAnchor = ("        if not self._started:\n            await self.start()\n\n"
               "        if not self._pipeline_task:\n"
               "            raise RuntimeError(\"Pipecat MCP Agent not initialized\")\n\n")
latchMessage = ('"[Voice is off and the mic is closed. Do not call listen() or speak() again. '
                'Call start() only when the user asks for voice.]"')
stopAnchor = "        self._started = False\n        logger.info(\"Pipecat MCP Agent stopped\")\n"
micMuteClass = '''
# linux-voice-setup patch: mic mute. While ~/.cache/claude-voice/muted exists, mic audio becomes silence
# before voice detection and speech-to-text. Silence, not dropped frames, so a turn in progress ends cleanly.
import time as _lvsTime

from pipecat.frames.frames import InputAudioRawFrame as _LvsAudioFrame


class LvsMicMute(_LvsFrameProcessor):
    """Silences mic audio while the mute flag file exists. Checks the file at most every 100 ms."""

    def __init__(self):
        super().__init__()
        self._mutePath = os.path.expanduser("~/.cache/claude-voice/muted")
        self._checkedAt = 0.0
        self._muted = False

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, _LvsAudioFrame):
            now = _lvsTime.monotonic()
            if now - self._checkedAt > 0.1:
                self._checkedAt = now
                self._muted = os.path.exists(self._mutePath)
            if self._muted:
                frame.audio = bytes(len(frame.audio))
        await self.push_frame(frame, direction)

'''
micMuteHead = "\n# linux-voice-setup patch: mic mute. While"
voiceConfigHead = "\n# linux-voice-setup patch: voice config. ~/.config"
voiceStateHead = "\n# linux-voice-setup patch: voice state. Empty"
localAudioMarker = "    # linux-voice-setup patch: no runner args means local audio through the default devices.\n"
voiceStateCode = '''
# linux-voice-setup patch: voice state. Empty flag files in ~/.cache/claude-voice tell the terminal status
# line (scripts/voice-status-line) that Claude is listening or speaking. No speech content is written.
from pipecat.frames.frames import BotStartedSpeakingFrame as _LvsBotStarted
from pipecat.frames.frames import BotStoppedSpeakingFrame as _LvsBotStopped
from pipecat.processors.frame_processor import FrameProcessor as _LvsFrameProcessor


def lvsSetState(name, on):
    """Create or remove the ~/.cache/claude-voice/<name> flag file; errors are ignored."""
    path = os.path.join(os.path.expanduser("~/.cache/claude-voice"), name)
    try:
        if on:
            open(path, "a").close()
        else:
            os.remove(path)
    except OSError:
        pass


class LvsSpeakingState(_LvsFrameProcessor):
    """Sets the speaking flag while the output transport plays Claude's voice."""

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, _LvsBotStarted):
            lvsSetState("speaking", True)
        elif isinstance(frame, _LvsBotStopped):
            lvsSetState("speaking", False)
        await self.push_frame(frame, direction)

'''
voiceConfigCode = '''
# linux-voice-setup patch: voice config. ~/.config/claude-voice/voice.json sets voice, speed and
# noiseSuppression; scripts/voice-config edits it. Read on every start(), so a change applies the next time
# voice starts. A missing file means defaults; a bad value falls back to its default with a warning.
# The sttModel key in the same file is read by voice-up when the server starts, not here.
import json as _lvsJson

LVS_DEFAULTS = {
    "voice": "af_heart",
    "speed": 1.0,
    "noiseSuppression": False,
}


def lvsVoiceConfig():
    config = dict(LVS_DEFAULTS)
    path = os.path.expanduser("~/.config/claude-voice/voice.json")
    try:
        with open(path) as f:
            loaded = _lvsJson.load(f)
    except FileNotFoundError:
        return config
    except (OSError, ValueError) as e:
        logger.warning(f"voice config: {path} unreadable, using defaults: {e}")
        return config
    if not isinstance(loaded, dict):
        logger.warning(f"voice config: {path} is not a JSON object, using defaults")
        return config
    voice = loaded.get("voice", config["voice"])
    if isinstance(voice, str) and voice:
        config["voice"] = voice
    else:
        logger.warning(f"voice config: bad voice {voice!r}, using {config['voice']}")
    speed = loaded.get("speed", config["speed"])
    if isinstance(speed, (int, float)) and not isinstance(speed, bool) and 0.5 <= speed <= 2.0:
        config["speed"] = float(speed)
    else:
        logger.warning(f"voice config: speed must be 0.5 to 2.0, got {speed!r}; using {config['speed']}")
    noise = loaded.get("noiseSuppression", config["noiseSuppression"])
    if isinstance(noise, bool):
        config["noiseSuppression"] = noise
    else:
        logger.warning(f"voice config: noiseSuppression must be true or false, got {noise!r}")
    return config

'''
ttsDeviceHead = "# linux-voice-setup patch: TTS device. Kokoro runs on CLAUDE_VOICE_TTS_DEVICE (cuda|cpu, set by voice-up).\n"
ttsDeviceAnchor = "class KokoroTTSService(TTSService):\n"
ttsDeviceCode = ttsDeviceHead + '''# Any other value means cpu. The session is built here with explicit providers, never TensorRT. On cuda, a
# CUDA failure at load or during synthesis moves Kokoro to the CPU for the rest of the session and leaves an
# empty ~/.cache/claude-voice/tts-cpu-fallback flag file. CLAUDE_VOICE_TTS_THREADS sets the CPU threads.
import threading


def lvsCpuList(text):
    """Parse a sysfs CPU list such as 0-5,12 into a set of CPU numbers."""
    cpus = set()
    for part in text.strip().split(","):
        if "-" in part:
            first, last = part.split("-")
            cpus.update(range(int(first), int(last) + 1))
        elif part:
            cpus.add(int(part))
    return cpus


def lvsTtsThreads(sysfsRoot="/sys"):
    """ONNX Runtime CPU threads: CLAUDE_VOICE_TTS_THREADS, else one per physical performance core; 0 lets it choose."""
    value = os.environ.get("CLAUDE_VOICE_TTS_THREADS")
    if value is not None:
        # isascii(): str.isdigit() also accepts digits such as "²" that int() rejects.
        if value.strip().isascii() and value.strip().isdigit() and int(value) >= 1:
            return int(value)
        logger.warning(f"TTS device: CLAUDE_VOICE_TTS_THREADS must be a whole number of 1 or more, got {value!r}")
    try:
        cpus = set(os.sched_getaffinity(0))
        pCorePath = os.path.join(sysfsRoot, "devices/cpu_core/cpus")
        if os.path.exists(pCorePath):
            with open(pCorePath) as f:
                pCores = cpus & lvsCpuList(f.read())
            # On a hybrid CPU only the performance cores count, unless this process may use none of them.
            cpus = pCores or cpus
        cores = set()
        for cpu in cpus:
            topology = os.path.join(sysfsRoot, f"devices/system/cpu/cpu{cpu}/topology")
            with open(os.path.join(topology, "physical_package_id")) as f:
                package = f.read().strip()
            with open(os.path.join(topology, "core_id")) as f:
                cores.add((package, f.read().strip()))
        return len(cores)
    except (OSError, ValueError, AttributeError):
        return 0


def lvsTtsFlag(on):
    """Create or remove the empty ~/.cache/claude-voice/tts-cpu-fallback flag file; errors are ignored."""
    path = os.path.expanduser("~/.cache/claude-voice/tts-cpu-fallback")
    try:
        if on:
            open(path, "a").close()
        else:
            os.remove(path)
    except OSError:
        pass


def lvsTtsSession(modelPath, device):
    """Build the Kokoro ONNX Runtime session; return it and the device it really runs on."""
    import onnxruntime as rt

    options = rt.SessionOptions()
    options.log_severity_level = 3
    options.intra_op_num_threads = lvsTtsThreads()
    if device == "cuda":
        providers = [("CUDAExecutionProvider", {"device_id": 0}), "CPUExecutionProvider"]
    else:
        providers = ["CPUExecutionProvider"]
    session = rt.InferenceSession(modelPath, sess_options=options, providers=providers)
    return session, "cuda" if session.get_providers()[0] == "CUDAExecutionProvider" else "cpu"


class LvsTtsSession:
    """Kokoro's session. On cuda, a failed run() is retried on a CPU session, which then stays in use. The CPU
    session is built once and kept, so a retry that fails too does not build another one next time."""

    def __init__(self, modelPath, device):
        self._lvsModelPath = modelPath
        self._lvsCpuSession = None
        self._lvsLock = threading.Lock()
        try:
            self._lvsSession, self.lvsDevice = lvsTtsSession(modelPath, device)
        except Exception as e:
            if device != "cuda":
                raise
            logger.warning(f"TTS device: CUDA session failed ({e}); trying the CPU")
            self._lvsSession, self.lvsDevice = lvsTtsSession(modelPath, "cpu")
        if device == "cuda" and self.lvsDevice != "cuda":
            logger.warning("TTS device: CUDA did not load, so Kokoro runs on the CPU")
            lvsTtsFlag(True)
        else:
            lvsTtsFlag(False)

    def __getattr__(self, name):
        # Everything else, such as _model_path, get_inputs and get_outputs, comes from the inner session.
        if name.startswith("_lvs"):
            raise AttributeError(name)
        return getattr(self._lvsSession, name)

    def run(self, outputNames, inputFeed, runOptions=None):
        try:
            return self._lvsSession.run(outputNames, inputFeed, runOptions)
        except Exception as e:
            if self.lvsDevice != "cuda":
                raise
            # One thread at a time builds and switches to the CPU session; the others then find it ready.
            with self._lvsLock:
                if self.lvsDevice != "cuda":
                    return self._lvsSession.run(outputNames, inputFeed, runOptions)
                cudaSession = self._lvsSession
                try:
                    if self._lvsCpuSession is None:
                        self._lvsCpuSession = lvsTtsSession(self._lvsModelPath, "cpu")[0]
                    self._lvsSession, self.lvsDevice = self._lvsCpuSession, "cpu"
                    result = self._lvsSession.run(outputNames, inputFeed, runOptions)
                except Exception:
                    # The CPU failed too, so the error is not about the device: keep CUDA and fail as upstream does.
                    self._lvsSession, self.lvsDevice = cudaSession, "cuda"
                    raise
                logger.warning(f"TTS device: CUDA failed during synthesis ({e}); Kokoro now runs on the CPU")
                lvsTtsFlag(True)
                return result


def lvsKokoro(modelPath, voicesPath, voiceId):
    """Kokoro on CLAUDE_VOICE_TTS_DEVICE. On cuda, one warm-up synthesis absorbs the first-call cost and moves
    Kokoro to the CPU before the first real sentence if CUDA cannot run the model."""
    device = "cuda" if os.environ.get("CLAUDE_VOICE_TTS_DEVICE") == "cuda" else "cpu"
    session = LvsTtsSession(modelPath, device)
    kokoro = Kokoro.from_session(session, voicesPath)
    if session.lvsDevice == "cuda":
        try:
            voices = kokoro.get_voices()
            kokoro.create("Ready.", voice=voiceId if voiceId in voices else voices[0], lang="en-us", speed=1.0)
        except Exception as e:
            logger.warning(f"TTS device: warm-up failed: {e}")
    logger.info(f"TTS on {session.lvsDevice}")
    return kokoro


'''

# (label, file, old, new[, marker]). Patches to one file apply in order, each on the result of the previous.
# A patch whose new text is a whole block ending in its anchor (old) takes a marker: the block's first line.
# With a marker, an older version of the block is replaced in place instead of inserted a second time.
patches = [
    ("STUN", runPath,
     '        if request_data.get("enableDefaultIceServers"):\n            result["iceConfig"]',
     '        # linux-voice-setup patch: localhost needs no STUN; never send the peer to Google STUN.\n'
     '        if False and request_data.get("enableDefaultIceServers"):\n            result["iceConfig"]'),
    ("dedupe", agentPath,
     "            if message.content:\n"
     "                await self._user_speech_queue.put(message.content)",
     dedupeNew),
    ("STT settings", agentPath,
     '            return WhisperSTTService(model="Systran/faster-distil-whisper-large-v3")',
     '            # linux-voice-setup patch: STT model, device and compute type come from the environment.\n'
     '            import os as _os\n'
     '            return WhisperSTTService(\n'
     '                model=_os.environ.get("CLAUDE_VOICE_STT_MODEL", "Systran/faster-distil-whisper-large-v3"),\n'
     '                device=_os.environ.get("CLAUDE_VOICE_STT_DEVICE", "auto"),\n'
     '                compute_type=_os.environ.get("CLAUDE_VOICE_STT_COMPUTE", "default"),\n'
     '            )'),
    ("local audio", ipcPath,
     "    from pipecat.runner.run import main as pipecat_main\n",
     "    # linux-voice-setup patch: local audio (PyAudio) instead of the browser runner.\n"
     "    if os.environ.get(\"CLAUDE_VOICE_TRANSPORT\") == \"local\":\n"
     "        from pipecat_mcp_server.bot import bot as _lvsBot\n"
     "\n"
     "        logger.debug(\"Pipecat MCP Agent process started with local audio\")\n"
     "        asyncio.run(_lvsBot(None))\n"
     "        return\n"
     "\n"
     "    from pipecat.runner.run import main as pipecat_main\n"),
    ("local audio", agentPath,
     "    transport_params = {}\n\n    # Create transport based on runner args type\n",
     localAudioMarker +
     "    if runner_args is None:\n"
     "        from pipecat.transports.local.audio import LocalAudioTransport, LocalAudioTransportParams\n"
     "\n"
     "        # linux-voice-setup patch: RNNoise noise suppression on the local mic, when the voice config turns it on.\n"
     "        noiseFilter = RNNoiseFilter() if lvsVoiceConfig()[\"noiseSuppression\"] else None\n"
     "        localParams = LocalAudioTransportParams(audio_in_enabled=True, audio_out_enabled=True, audio_in_filter=noiseFilter)\n"
     "        return PipecatMCPAgent(LocalAudioTransport(localParams), runner_args)\n"
     "\n"
     "    transport_params = {}\n\n    # Create transport based on runner args type\n",
     localAudioMarker),
    ("import os", agentPath, "\nimport asyncio\nimport sys\n", "\nimport asyncio\nimport os\nimport sys\n"),
    ("pause", agentPath,
     "                vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.2)),\n",
     vadNew),
    ("mute import", agentPath,
     "from pipecat.turns.user_turn_strategies import UserTurnStrategies\n",
     "from pipecat.turns.user_turn_strategies import UserTurnStrategies\n"
     "from pipecat.turns.user_mute import AlwaysUserMuteStrategy\n"),
    ("mute", agentPath,
     vadNew,
     vadNew +
     "                # linux-voice-setup patch: local audio has no echo cancellation; ignore the mic while Claude speaks.\n"
     "                user_mute_strategies=[AlwaysUserMuteStrategy()] if os.environ.get(\"CLAUDE_VOICE_TRANSPORT\") == \"local\" else [],\n"),
    ("pending flag", agentPath,
     dedupeNew + "\n",
     dedupeNew + "\n"
     "                # linux-voice-setup patch: an empty flag tells the PostToolUse hook that speech is waiting.\n"
     "                lvsSetState(\"pending\", True)\n"),
    ("pending clear", agentPath,
     "        text = await self._user_speech_queue.get()\n",
     "        text = await self._user_speech_queue.get()\n"
     "        # linux-voice-setup patch: clear the speech-waiting flag once nothing is left to hear.\n"
     "        if self._user_speech_queue.empty():\n"
     "            lvsSetState(\"pending\", False)\n"),
    ("stop clear", agentPath,
     stopAnchor,
     "        # linux-voice-setup patch: privacy mode. Once the pipeline has drained, drop speech left unheard\n"
     "        # and clear the flag, so a late turn can neither nag the hook nor replay on the next listen().\n"
     "        while not self._user_speech_queue.empty():\n"
     "            self._user_speech_queue.get_nowait()\n"
     "        lvsSetState(\"pending\", False)\n"
     + stopAnchor),
    ("mic mute class", agentPath, "\nclass PipecatMCPAgent:", micMuteClass + "\nclass PipecatMCPAgent:", micMuteHead),
    ("mic mute", agentPath,
     "                self._transport.input(),\n                self._screen_capture,\n",
     "                self._transport.input(),\n"
     "                LvsMicMute(),  # linux-voice-setup patch: mic mute (scripts/voice-mute)\n"
     "                self._screen_capture,\n"),
    ("voice config", agentPath, micMuteHead, voiceConfigCode + micMuteHead, voiceConfigHead),
    ("voice state", agentPath, voiceConfigHead, voiceStateCode + voiceConfigHead, voiceStateHead),
    ("speaking state", agentPath,
     "                assistant_aggregator,\n                self._transport.output(),\n",
     "                assistant_aggregator,\n                self._transport.output(),\n"
     "                LvsSpeakingState(),  # linux-voice-setup patch: speaking flag for the status line\n"),
    ("listening state", agentPath,
     "    async def listen(self) -> str:\n",
     "    async def listen(self) -> str:\n"
     "        # linux-voice-setup patch: listening flag for the status line while this call waits.\n"
     "        lvsSetState(\"listening\", True)\n"
     "        try:\n"
     "            return await self._lvsListen()\n"
     "        finally:\n"
     "            lvsSetState(\"listening\", False)\n"
     "\n"
     "    async def _lvsListen(self) -> str:\n"),
    ("state clear", agentPath,
     "        logger.info(\"Pipecat MCP Agent stopped\")\n",
     "        logger.info(\"Pipecat MCP Agent stopped\")\n"
     "        # linux-voice-setup patch: no voice, so neither status line flag applies.\n"
     "        lvsSetState(\"listening\", False)\n"
     "        lvsSetState(\"speaking\", False)\n"
     "        lvsSetState(\"active\", False)\n"),
    ("active state", agentPath,
     "        logger.info(\"Pipecat MCP Agent started!\")\n",
     "        logger.info(\"Pipecat MCP Agent started!\")\n"
     "        lvsSetState(\"active\", True)  # linux-voice-setup patch: voice is on, for the status line\n"),
    ("voice", agentPath,
     '        return KokoroTTSService(voice_id="af_heart")\n',
     '        # linux-voice-setup patch: voice and speed from the voice config; an unknown voice falls back.\n'
     '        config = lvsVoiceConfig()\n'
     '        tts = KokoroTTSService(voice_id=LVS_DEFAULTS["voice"])\n'
     '        if config["voice"] in tts._kokoro.get_voices():\n'
     '            tts._voice_id = config["voice"]\n'
     '        else:\n'
     '            logger.warning(f"voice config: unknown voice {config[\'voice\']}, using {LVS_DEFAULTS[\'voice\']}")\n'
     '        tts._lvsSpeed = config["speed"]\n'
     '        return tts\n'),
    ("speed", kokoroPath,
     "text, voice=self._voice_id, lang=self._lang_code, speed=1.0\n",
     "text, voice=self._voice_id, lang=self._lang_code, speed=getattr(self, \"_lvsSpeed\", 1.0)  # linux-voice-setup patch: speed\n"),
    ("noise browser", agentPath,
     '        transport_params["webrtc"] = lambda: TransportParams(\n'
     "            audio_in_enabled=True,\n"
     "            audio_out_enabled=True,\n"
     "            video_out_enabled=True,\n"
     "            audio_in_filter=RNNoiseFilter(),\n",
     '        transport_params["webrtc"] = lambda: TransportParams(\n'
     "            audio_in_enabled=True,\n"
     "            audio_out_enabled=True,\n"
     "            video_out_enabled=True,\n"
     "            # linux-voice-setup patch: noise suppression only when the voice config turns it on.\n"
     "            audio_in_filter=RNNoiseFilter() if lvsVoiceConfig()[\"noiseSuppression\"] else None,\n"),
    ("privacy latch", agentPath,
     "        lvsSetState(\"active\", False)\n",
     "        lvsSetState(\"active\", False)\n"
     "        # linux-voice-setup patch: privacy latch. After stop(), only a new start() turns voice back on.\n"
     "        self._lvsStopped = True\n"),
    ("listen latch", agentPath,
     latchAnchor + "        text = await self._user_speech_queue.get()\n",
     "        # linux-voice-setup patch: listen latch. Upstream would restart the pipeline, and the mic, here.\n"
     "        if getattr(self, \"_lvsStopped\", False):\n"
     f"            return {latchMessage}\n"
     + latchAnchor + "        text = await self._user_speech_queue.get()\n"),
    ("speak latch", agentPath,
     latchAnchor + "        await self._pipeline_task.queue_frames(\n",
     "        # linux-voice-setup patch: speak latch. Nothing is spoken and the mic stays closed after stop().\n"
     "        if getattr(self, \"_lvsStopped\", False):\n"
     "            return\n"
     + latchAnchor + "        await self._pipeline_task.queue_frames(\n"),
    ("start reset", agentPath,
     "        lvsSetState(\"active\", True)  # linux-voice-setup patch: voice is on, for the status line\n",
     "        lvsSetState(\"active\", True)  # linux-voice-setup patch: voice is on, for the status line\n"
     "        # linux-voice-setup patch: start reset. A pipeline that ended without stop() can leave flags behind.\n"
     "        self._lvsStopped = False\n"
     "        lvsSetState(\"speaking\", False)\n"
     "        lvsSetState(\"listening\", False)\n"
     "        lvsSetState(\"pending\", False)\n"),
    ("disconnect clear", agentPath,
     "                await self._user_speech_queue.put(self._DISCONNECT_SENTINEL)\n"
     "                await self._pipeline_task.cancel()\n",
     "                await self._user_speech_queue.put(self._DISCONNECT_SENTINEL)\n"
     "                await self._pipeline_task.cancel()\n"
     "                # linux-voice-setup patch: disconnect clear. The browser left, so voice is off.\n"
     "                lvsSetState(\"speaking\", False)\n"
     "                lvsSetState(\"pending\", False)\n"
     "                lvsSetState(\"active\", False)\n"),
    ("tts device", kokoroPath, ttsDeviceAnchor, ttsDeviceCode + ttsDeviceAnchor, ttsDeviceHead),
    ("tts session", kokoroPath,
     "        self._kokoro = Kokoro(str(model), str(voices))\n",
     "        self._kokoro = lvsKokoro(str(model), str(voices), voice_id)  # linux-voice-setup patch: TTS session\n"),
]

texts = {p: p.read_text() for p in {runPath, agentPath, ipcPath, kokoroPath}}
changed, messages = set(), []
reinstall = "run `uv tool install --reinstall pipecat-ai-mcp-server`, then rerun this script"
for label, path, old, new, *marker in patches:
    text = texts[path]
    if marker and text.count(marker[0]) > 1:
        sys.exit(f"patch-pipecat: the {label} patch was applied more than once to {path.name} by an older "
                 f"version of this script; nothing was written, {reinstall}")
    if new in text:
        messages.append(f"patch-pipecat: {label} patch already applied to {path.name}")
    elif marker and marker[0] in text:
        # An older version of the block: replace from its first line through the anchor that follows it.
        start = text.index(marker[0])
        end = text.find(old, start)
        if end < 0:
            sys.exit(f"patch-pipecat: the {label} patch in {path.name} has no end anchor; nothing was written, {reinstall}")
        texts[path] = text[:start] + new + text[end + len(old):]
        changed.add(path)
        messages.append(f"patch-pipecat: {label} patch updated in {path.name}")
    elif text.count(old) == 1:
        texts[path] = text.replace(old, new, 1)
        changed.add(path)
        messages.append(f"patch-pipecat: {label} patch applied to {path.name}")
    elif text.count(old) > 1:
        sys.exit(f"patch-pipecat: the code for the {label} patch appears {text.count(old)} times in {path.name}; "
                 "the patch is ambiguous, nothing was written, review manually")
    else:
        sys.exit(f"patch-pipecat: expected code for the {label} patch not found in {path.name}; "
                 "Pipecat version changed, nothing was written, review manually")
for path in changed:
    path.write_text(texts[path])
print("\n".join(messages))
PY
