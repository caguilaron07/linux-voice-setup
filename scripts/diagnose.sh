#!/usr/bin/env bash
# diagnose.sh: read-only health, privacy, and safety checks for the voice setup. Safe to rerun anytime.
# Usage: scripts/diagnose.sh [--network]   (--network also loads a model and watches for outbound connections)
# Exit code: 0 if no FAIL lines.
set -uo pipefail

repoDir="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=scripts/voice-common.sh
source "$repoDir/scripts/voice-common.sh"
failures=0

pass() { printf 'PASS  %s\n' "$*"; }
warn() { printf 'WARN  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; failures=$((failures + 1)); }
skip() { printf 'SKIP  %s\n' "$*"; }

version() { "$toolPython" -c "import importlib.metadata as m; print(m.version('$1'))" 2>/dev/null; }
older() { [[ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -1)" == "$1" && "$1" != "$2" ]]; }

echo "== Install"
if [[ -x "$toolPython" ]]; then
  pass "pipecat-ai-mcp-server $(version pipecat-ai-mcp-server), pipecat-ai $(version pipecat-ai), mcp $(version mcp)"
  ortCpu="$(version onnxruntime)"
  ortGpu="$(version onnxruntime-gpu)"
  if [[ -n "$ortCpu" && -n "$ortGpu" ]]; then
    fail "onnxruntime and onnxruntime-gpu are both installed and overwrite each other; rerun scripts/setup.sh"
  elif [[ -n "$ortGpu" ]]; then
    [[ "$ortGpu" == "1.26.0" ]] && pass "onnxruntime-gpu $ortGpu (the CUDA 12 build, below 1.29)" || fail "onnxruntime-gpu $ortGpu is not the pinned 1.26.0; rerun scripts/setup.sh"
  else
    [[ -n "$ortCpu" ]] && older "$ortCpu" "1.29" && pass "onnxruntime $ortCpu (below 1.29, the checked version)" || fail "onnxruntime ${ortCpu:-missing} is not below the 1.29 pin; rerun scripts/setup.sh"
  fi
  [[ "$(version mcp)" == 1.* ]] && pass "mcp 1.x" || fail "mcp $(version mcp) breaks the server; rerun scripts/setup.sh"
  runPy="$("$toolPython" -c 'import pipecat.runner.run as r; print(r.__file__)' 2>/dev/null | tail -1)"
  agentPy="$("$toolPython" -c 'import pipecat_mcp_server.agent as a; print(a.__file__)' 2>/dev/null | tail -1)"
  grep -q "linux-voice-setup patch: localhost needs no STUN" "$runPy" && pass "STUN patch applied" || fail "STUN patch missing; run scripts/patch-pipecat.sh"
  grep -q "linux-voice-setup patch: drop an utterance" "$agentPy" && pass "dedupe patch applied" || fail "dedupe patch missing; run scripts/patch-pipecat.sh"
  grep -q "linux-voice-setup patch: STT model, device" "$agentPy" && pass "STT settings patch applied" || fail "STT settings patch missing; run scripts/patch-pipecat.sh"
  ipcPy="$("$toolPython" -c 'import pipecat_mcp_server.agent_ipc as i; print(i.__file__)' 2>/dev/null | tail -1)"
  grep -q "linux-voice-setup patch: local audio (PyAudio)" "$ipcPy" && pass "local audio patch applied (agent_ipc)" || fail "local audio patch missing in agent_ipc; run scripts/patch-pipecat.sh"
  # One marker for each patch in agent.py, each the start of that patch's own comment.
  for marker in "0.2 s of silence cut turns" "local audio has no echo cancellation" "clear the speech-waiting flag" \
                "privacy mode. Once the pipeline" "no runner args means local audio" "an empty flag tells the PostToolUse hook" \
                "mic mute. While" "mic mute (scripts/voice-mute)" "voice config. ~/.config" "voice state. Empty" \
                "speaking flag for the status line" "listening flag for the status line" "no voice, so neither" \
                "voice is on, for the status line" "voice and speed from the voice config" "noise suppression only when" \
                "privacy latch" "listen latch" "speak latch" "start reset" "disconnect clear"; do
    grep -qF "linux-voice-setup patch: $marker" "$agentPy" && pass "patch applied: $marker" || fail "patch missing ($marker); run scripts/patch-pipecat.sh"
  done
  kokoroPy="$("$toolPython" -c 'import pipecat_mcp_server.processors.kokoro_tts as k; print(k.__file__)' 2>/dev/null | tail -1)"
  grep -qF "# linux-voice-setup patch: speed" "$kokoroPy" && pass "speed patch applied (kokoro_tts)" || fail "speed patch missing in kokoro_tts; run scripts/patch-pipecat.sh"
  for marker in "TTS device" "TTS session"; do
    grep -qF "linux-voice-setup patch: $marker" "$kokoroPy" && pass "patch applied: $marker (kokoro_tts)" || fail "patch missing in kokoro_tts ($marker); run scripts/patch-pipecat.sh"
  done
  av="$(version av)"
  if "$toolPython" -I -c 'from pyrnnoise import RNNoise' >/dev/null 2>&1; then
    pass "RNNoise noise suppression available (av $av)"
  else
    fail "RNNoise does not import (av $av; needs av below 17); rerun scripts/setup.sh"
  fi
  if localAudioReady; then
    pyaudioVersion="$(version pyaudio)"
    [[ "$pyaudioVersion" == "0.2.14" ]] && pass "local audio available (PyAudio $pyaudioVersion)" || fail "PyAudio $pyaudioVersion is not the pinned 0.2.14; rerun scripts/setup.sh"
  else
    warn "local audio not installed (optional): $localAudioHelp"
  fi
  if [[ -f "$voiceConfigFile" ]]; then
    if settings="$("$repoDir/scripts/voice-config" 2>&1)"; then
      pass "voice settings: $(awk '{printf "%s%s=%s", sep, $1, $2; sep=", "}' <<<"$settings")"
    else
      warn "voice settings unreadable, so the defaults apply: $settings"
    fi
  else
    pass "voice settings: defaults (no ~/.config/claude-voice/voice.json)"
  fi
else
  fail "pipecat-ai-mcp-server not installed; run scripts/setup.sh"
fi

for cmd in claude-voice voice-up voice-down voice-config voice-mute; do
  [[ "$(readlink "$HOME/.local/bin/$cmd")" == "$repoDir/scripts/$cmd" ]] && pass "$cmd linked" || fail "$cmd not linked; run scripts/setup.sh"
done

if [[ "$(readlink "$HOME/.local/bin/voice-tray")" == "$repoDir/scripts/voice-tray" ]]; then
  pass "tray icon linked; state: $("$repoDir/scripts/voice-tray" --print-state 2>/dev/null || echo unreadable)"
elif "$repoDir/scripts/voice-tray" --self-test >/dev/null 2>&1; then
  warn "tray icon not linked (optional): rerun scripts/setup.sh without CLAUDE_VOICE_TRAY=0"
else
  warn "tray icon not linked (optional): needs PySide6 or PyQt6 for python3, then rerun scripts/setup.sh"
fi

echo "== Models"
while read -r name sha; do
  file="$modelsDir/$name"
  if [[ -f "$file" && "$(sha256sum "$file" | cut -d' ' -f1)" == "$sha" ]]; then pass "$name checksum ok"; else fail "$name missing or wrong checksum"; fi
done <<'EOF'
kokoro-v1.0.onnx 7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5
voices-v1.0.bin bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d
EOF
device="$(sttDevice)"
model="$(sttModelFor "$device")"
sttModelCached "$model" && pass "faster-whisper $model cached" || fail "faster-whisper model $model missing; run scripts/setup.sh"

echo "== Speech recognition device"
if [[ "$device" == "cuda" ]]; then
  if [[ -z "$(cudaLibPath)" ]]; then
    fail "CLAUDE_VOICE_STT_DEVICE=cuda but cuBLAS and cuDNN are not installed; rerun scripts/setup.sh"
  elif ! hasNvidiaGpu; then
    fail "CLAUDE_VOICE_STT_DEVICE=cuda but nvidia-smi does not see a GPU"
  elif CUDA_DEVICE_ORDER=PCI_BUS_ID LD_LIBRARY_PATH="$(cudaLibPath)" "$toolPython" -c "import ctypes, ctranslate2; ctypes.CDLL('libcublas.so.12'); ctypes.CDLL('libcudnn.so.9'); raise SystemExit(ctranslate2.get_cuda_device_count() < 1)" >/dev/null 2>&1; then
    pass "NVIDIA GPU with cuBLAS and cuDNN loadable ($model, $(sttComputeType cuda))"
  else
    fail "CUDA libraries do not load; rerun scripts/setup.sh or set CLAUDE_VOICE_STT_DEVICE=cpu"
  fi
elif hasNvidiaGpu && [[ "${CLAUDE_VOICE_STT_DEVICE:-auto}" != "cpu" ]]; then
  warn "NVIDIA GPU present but the CUDA libraries are not installed, so speech recognition uses the CPU; rerun scripts/setup.sh"
else
  pass "CPU ($model, $(sttComputeType cpu))"
fi

echo "== Speech synthesis device"
# A running server already holds video memory, and a second CUDA session can run a small GPU out of it. So
# the running server's own choice is reported, and the CUDA load probe runs only when no server is running.
runPid="$(cat "$stateDir/pipecat.pid" 2>/dev/null || true)"
if isVoiceServerPid "$runPid"; then
  ttsDev="$(serverTtsDevice "$runPid" || true)"
  if [[ -z "$ttsDev" ]]; then
    warn "cannot read the running server's environment, so its speech synthesis device is unknown"
  elif [[ "$ttsDev" == "cuda" && -e "$stateDir/tts-cpu-fallback" ]]; then
    warn "the running server asked for cuda, but Kokoro fell back to the CPU; rerun with CLAUDE_VOICE_DEBUG=1 to see why, or set ttsDevice cpu"
  elif [[ "$ttsDev" == "cuda" ]]; then
    pass "the running server is set to cuda, with no CPU fallback so far"
  else
    pass "CPU (from the running server)"
  fi
  [[ "$ttsDev" == "cpu" ]] || skip "CUDA load probe: the voice server is running; run voice-down, then rerun diagnose.sh to probe"
else
  runPid=""
  ttsDev="$(ttsDevice "$device")"
  ttsSource="$(ttsDeviceSetting)"
  if [[ "$ttsDev" == "cuda" ]]; then
    if ! ttsGpuRuntime; then
      fail "speech synthesis is set to cuda but ONNX Runtime GPU or its CUDA libraries are not installed; rerun scripts/setup.sh"
    elif CUDA_DEVICE_ORDER=PCI_BUS_ID LD_LIBRARY_PATH="$(cudaLibPath)" "$toolPython" -I -c "import sys, onnxruntime as rt; o = rt.SessionOptions(); o.log_severity_level = 3; s = rt.InferenceSession(sys.argv[1], o, providers=['CUDAExecutionProvider']); raise SystemExit(s.get_providers()[0] != 'CUDAExecutionProvider')" "$modelsDir/kokoro-v1.0.onnx" >/dev/null 2>&1; then
      pass "Kokoro loads on the NVIDIA GPU (CUDA provider; from $ttsSource)"
    else
      fail "Kokoro does not load on the CUDA provider; rerun scripts/setup.sh or run: voice-config set ttsDevice cpu"
    fi
  elif [[ "$ttsSource" == "auto" ]] && hasNvidiaGpu; then
    if ! ttsGpuRuntime; then
      warn "NVIDIA GPU present but ONNX Runtime GPU is not installed, so speech synthesis uses the CPU; rerun scripts/setup.sh"
    else
      freeMiB="$(ttsVramFree)"
      warn "speech synthesis uses the CPU: GPU 0 has ${freeMiB:-an unknown amount of} MiB free, auto mode needs $(ttsVramNeed "$device") MiB"
    fi
  else
    pass "CPU (from $ttsSource)"
  fi
fi

echo "== Exposure (only if running)"
audioPid="$(lsof -nP -t -iTCP:7860 -sTCP:LISTEN 2>/dev/null | head -1 || true)"
serverPid="$(lsof -nP -t -iTCP:9090 -sTCP:LISTEN 2>/dev/null | head -1 || true)"
if [[ -n "$audioPid" && "$(ps -o ppid= -p "$audioPid" | tr -d ' ')" != "${serverPid:-none}" ]]; then
  fail "localhost:7860 is held by pid $audioPid, not the running server's child; run voice-down"
fi
listeners="$(lsof -nP -iTCP:9090 -iTCP:7860 -sTCP:LISTEN 2>/dev/null | awk 'NR>1 {print $9}' | sort -u)"
if [[ -z "$listeners" ]]; then
  pass "server not running (start with voice-up or claude-voice)"
else
  bad="$(grep -vE '^(127\.0\.0\.1|\[::1\]):' <<<"$listeners" || true)"
  [[ -z "$bad" ]] && pass "listening on loopback only: $(tr '\n' ' ' <<<"$listeners")" || fail "listening beyond loopback: $bad"
fi

echo "== Claude Code config"
if jq -e '.mcpServers | has("pipecat")' "$HOME/.claude.json" >/dev/null 2>&1; then
  warn "a global 'pipecat' MCP server is registered; this setup loads it per session only (claude mcp remove pipecat -s user)"
else
  pass "no global pipecat MCP registration (loaded only by claude-voice)"
fi
broad="$(jq -r '.permissions.allow[]? | select(test("^mcp__pipecat__\\*$|^mcp__pipecat$|^Bash$|^Edit$|^Write$"))' "$HOME/.claude/settings.json" 2>/dev/null)"
[[ -z "$broad" ]] && pass "no broad allow rules for voice tools in ~/.claude/settings.json" || warn "broad allow rules present: $broad"
mode="$(jq -r '.permissions.defaultMode // "default"' "$HOME/.claude/settings.json" 2>/dev/null)"
pass "global defaultMode: $mode; claude-voice uses ${CLAUDE_VOICE_PERMISSION_MODE:-bypassPermissions}"

echo "== Privacy"
if [[ -d "$stateDir" ]]; then
  [[ "$(stat -c %a "$stateDir")" == "700" ]] && pass "state folder ~/.cache/claude-voice is private (mode 700)" || warn "state folder ~/.cache/claude-voice is readable by others; voice-up sets mode 700"
  filled="$(find "$stateDir" -maxdepth 1 -type f \( -name pending -o -name active -o -name listening -o -name speaking -o -name muted -o -name tts-cpu-fallback \) -size +0 2>/dev/null | head -5)"
  [[ -z "$filled" ]] && pass "voice flag files are empty" || fail "voice flag files hold data: $filled"
fi
[[ -f "$HOME/.cache/claude-voice/pipecat.log" ]] && warn "debug log exists and may contain transcripts: ~/.cache/claude-voice/pipecat.log" || pass "no Pipecat debug log on disk"
# /tmp is shared on Linux, so only this user's files count.
audio="$(find "$HOME/.cache/claude-voice" "$HOME/.cache/kokoro-onnx" "${TMPDIR:-/tmp}" -maxdepth 2 -type f -user "$(id -un)" \( -name '*.wav' -o -name '*.mp3' -o -name '*.webm' -o -name '*.pcm' \) 2>/dev/null | head -5)"
[[ -z "$audio" ]] && pass "no audio files in voice caches or TMPDIR" || warn "audio files found: $audio"
pngs="$(find "${TMPDIR:-/tmp}" -maxdepth 1 -user "$(id -un)" -name 'tmp*.png' -newer "$repoDir/README.md" 2>/dev/null | head -3)"
[[ -z "$pngs" ]] && pass "no stray screen captures in TMPDIR" || warn "possible Pipecat screen captures: $pngs"

if [[ "${1:-}" == "--network" ]]; then
  echo "== Network"
  # check_ort_telemetry.py exits 1 for an outbound connection and 2 when it could not load the model.
  ortNetworkCheck() {
    local label="$1" rc=0
    shift
    "$@" || rc=$?
    case "$rc" in
      0) ;;
      1) fail "outbound connection on model load$label" ;;
      *) fail "network check did not run: Kokoro could not load$label (see the message above)" ;;
    esac
  }
  ortNetworkCheck "" "$toolPython" -I "$repoDir/scripts/check_ort_telemetry.py"
  # The server loads the CUDA provider and its libraries too, so that path gets the same check. It would
  # open a second CUDA session next to a running server, so it waits until the server is down.
  if [[ -n "$runPid" && "$ttsDev" != "cpu" ]]; then
    skip "CUDA provider network check: the voice server is running; run voice-down, then rerun diagnose.sh --network"
  elif [[ "$ttsDev" == "cuda" ]]; then
    ortNetworkCheck " (CUDA provider)" env CUDA_DEVICE_ORDER=PCI_BUS_ID LD_LIBRARY_PATH="$(cudaLibPath)" \
      "$toolPython" -I "$repoDir/scripts/check_ort_telemetry.py" --provider CUDAExecutionProvider
  elif ttsGpuRuntime; then
    skip "CUDA provider network check: speech synthesis resolves to the CPU, so the server does not load it"
  fi
fi

echo
[[ $failures == 0 ]] && echo "diagnose: all checks passed" || echo "diagnose: $failures check(s) failed"
exit $((failures > 0))
