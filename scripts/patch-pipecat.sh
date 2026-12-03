#!/usr/bin/env bash
# patch-pipecat.sh: idempotent local patches for the pinned Pipecat MCP server install.
#  1. Never hand the WebRTC peer Google's STUN server (localhost needs none).
#  2. Drop an utterance identical to one already queued or delivered in the last 15 s
#     (one spoken sentence was delivered 2-3 times while Claude was busy, in testing).
#  3. Read the faster-whisper model, device and compute type from the environment (voice-up sets them),
#     so speech recognition can run on an NVIDIA GPU or be forced to the CPU.
# Rerun after any `uv tool install --reinstall pipecat-ai-mcp-server`.
set -euo pipefail
toolPython="$HOME/.local/share/uv/tools/pipecat-ai-mcp-server/bin/python"
[[ -x "$toolPython" ]] || { echo "patch-pipecat: Pipecat MCP server not installed" >&2; exit 1; }
runPy="$("$toolPython" -c 'import pipecat.runner.run as r; print(r.__file__)')"
"$toolPython" - "$runPy" <<'PY'
import pathlib, sys
path = pathlib.Path(sys.argv[1])
text = path.read_text()
old = '        if request_data.get("enableDefaultIceServers"):\n            result["iceConfig"]'
new = ('        # linux-voice-setup patch: localhost needs no STUN; never send the peer to Google STUN.\n'
       '        if False and request_data.get("enableDefaultIceServers"):\n            result["iceConfig"]')
if new in text:
    print("patch-pipecat: STUN patch already applied")
elif old in text:
    path.write_text(text.replace(old, new, 1))
    print("patch-pipecat: STUN patch applied")
else:
    sys.exit("patch-pipecat: expected code not found; Pipecat version changed, review manually")
PY

agentPy="$("$toolPython" -c 'import pipecat_mcp_server.agent as a; print(a.__file__)' 2>/dev/null | tail -1)"
"$toolPython" - "$agentPy" <<'PY'
import pathlib, sys
path = pathlib.Path(sys.argv[1])
text = path.read_text()
old = ("            if message.content:\n"
       "                await self._user_speech_queue.put(message.content)")
new = ("            # linux-voice-setup patch: drop an utterance already queued or heard in the last 15 s.\n"
       "            import time as _t\n"
       "            norm = (message.content or \"\").strip().lower()\n"
       "            last = getattr(self, \"_lvsLastUtterance\", (None, 0.0))\n"
       "            pending = [str(x).strip().lower() for x in list(self._user_speech_queue._queue)]\n"
       "            if norm and norm not in pending and not (norm == last[0] and _t.monotonic() - last[1] < 15):\n"
       "                self._lvsLastUtterance = (norm, _t.monotonic())\n"
       "                await self._user_speech_queue.put(message.content)")
if new in text:
    print("patch-pipecat: dedupe patch already applied")
elif old in text:
    path.write_text(text.replace(old, new, 1))
    print("patch-pipecat: dedupe patch applied")
else:
    sys.exit("patch-pipecat: expected agent code not found; review manually")
PY

"$toolPython" - "$agentPy" <<'PY'
import pathlib, sys
path = pathlib.Path(sys.argv[1])
text = path.read_text()
old = '            return WhisperSTTService(model="Systran/faster-distil-whisper-large-v3")'
new = ('            # linux-voice-setup patch: STT model, device and compute type come from the environment.\n'
       '            import os as _os\n'
       '            return WhisperSTTService(\n'
       '                model=_os.environ.get("CLAUDE_VOICE_STT_MODEL", "Systran/faster-distil-whisper-large-v3"),\n'
       '                device=_os.environ.get("CLAUDE_VOICE_STT_DEVICE", "auto"),\n'
       '                compute_type=_os.environ.get("CLAUDE_VOICE_STT_COMPUTE", "default"),\n'
       '            )')
if new in text:
    print("patch-pipecat: STT settings patch already applied")
elif old in text:
    path.write_text(text.replace(old, new, 1))
    print("patch-pipecat: STT settings patch applied")
else:
    sys.exit("patch-pipecat: expected STT code not found; review manually")
PY
