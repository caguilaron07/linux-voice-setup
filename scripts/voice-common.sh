#!/usr/bin/env bash
# voice-common.sh: paths and speech-recognition settings shared by the voice scripts.
# Usage: source it from another script. It defines variables and functions and changes nothing.
# shellcheck disable=SC2034  # the variables are read by the scripts that source this file

toolDir="$HOME/.local/share/uv/tools/pipecat-ai-mcp-server"
toolPython="$toolDir/bin/python"
modelsDir="$HOME/.local/share/claude-voice/models"
stateDir="$HOME/.cache/claude-voice"
voiceConfigFile="$HOME/.config/claude-voice/voice.json"
# Default faster-whisper models, picked with scripts/bench/stt_bench.py (see results/stt/ and docs/notes.md).
sttModelCuda="large-v3-turbo"
sttModelCpu="small.en"

# cudaLibPath: print the tool's bundled cuBLAS and cuDNN directories joined with ":". Empty when not installed.
cudaLibPath() {
  local dir joined=""
  for dir in "$toolDir"/lib/python*/site-packages/nvidia/{cublas,cudnn}/lib; do
    [[ -d "$dir" ]] && joined+="${joined:+:}$dir"
  done
  printf '%s' "$joined"
}

# hasNvidiaGpu: succeed when an NVIDIA GPU with a working driver is present.
hasNvidiaGpu() {
  command -v nvidia-smi >/dev/null && nvidia-smi >/dev/null 2>&1
}

# sttDevice: print the device speech recognition runs on, "cuda" or "cpu".
# CLAUDE_VOICE_STT_DEVICE=cuda|cpu forces it. Otherwise cuda needs both the GPU and the bundled libraries.
sttDevice() {
  case "${CLAUDE_VOICE_STT_DEVICE:-auto}" in
    cuda|cpu) printf '%s' "$CLAUDE_VOICE_STT_DEVICE"; return ;;
  esac
  if [[ -n "$(cudaLibPath)" ]] && hasNvidiaGpu; then printf 'cuda'; else printf 'cpu'; fi
}

# sttDefaultModel: print the default faster-whisper model for a device.
sttDefaultModel() {
  if [[ "$1" == "cuda" ]]; then printf '%s' "$sttModelCuda"; else printf '%s' "$sttModelCpu"; fi
}

# sttConfigModel: print the sttModel set in the voice config (scripts/voice-config). Prints nothing when
# the key is unset or "auto", or when the file is missing or unreadable.
sttConfigModel() {
  [[ -f "$voiceConfigFile" ]] || return 0
  jq -r '(.sttModel? // empty) | select(type == "string" and . != "" and . != "auto")' "$voiceConfigFile" 2>/dev/null || true
}

# sttModelCached: succeed when faster-whisper can load the named model without the network.
sttModelCached() {
  HF_HUB_OFFLINE=1 "$toolPython" -I -c "import sys; from faster_whisper.utils import download_model; download_model(sys.argv[1], local_files_only=True)" "$1" >/dev/null 2>&1
}

# sttModelFor: print the faster-whisper model for a device. CLAUDE_VOICE_STT_MODEL comes first, then the
# sttModel voice setting, then the device default. Both overrides take any faster-whisper model name or
# Hugging Face repo in CTranslate2 format.
sttModelFor() {
  local configModel
  if [[ -n "${CLAUDE_VOICE_STT_MODEL:-}" ]]; then printf '%s' "$CLAUDE_VOICE_STT_MODEL"; return; fi
  configModel="$(sttConfigModel)"
  if [[ -n "$configModel" ]]; then printf '%s' "$configModel"; return; fi
  sttDefaultModel "$1"
}

# localAudioReady: succeed when PyAudio, which local audio (claude-voice --local) needs, is installed.
localAudioReady() {
  "$toolPython" -I -c 'import pyaudio' >/dev/null 2>&1
}

# localAudioHelp: the one-line fix shown when local audio is asked for but PyAudio is missing.
localAudioHelp="install the PortAudio headers (Fedora or Nobara: sudo dnf install portaudio-devel; Debian or Ubuntu: sudo apt install portaudio19-dev) and rerun scripts/setup.sh"

# sttComputeType: print the CTranslate2 compute type for a device. CLAUDE_VOICE_STT_COMPUTE overrides it.
sttComputeType() {
  if [[ -n "${CLAUDE_VOICE_STT_COMPUTE:-}" ]]; then printf '%s' "$CLAUDE_VOICE_STT_COMPUTE"; return; fi
  if [[ "$1" == "cuda" ]]; then printf 'float16'; else printf 'int8'; fi
}

# Fill in transport and stopSecs from the running server ($1 transport, $2 pause) wherever the caller's
# environment did not ask for a value, so a restart for one setting keeps the other.
adoptRunningSettings() {
  if [[ -z "${CLAUDE_VOICE_TRANSPORT:-}" && ( "$1" == "browser" || "$1" == "local" ) ]]; then transport="$1"; fi
  if [[ -z "${CLAUDE_VOICE_STOP_SECS:-}" && "$2" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then stopSecs="$2"; fi
}

# True when the running server ($1 transport, $2 pause) differs from the wanted transport and stopSecs.
# The pause is compared as a number, so 0.80 and 0.8 are the same.
runningSettingsDiffer() {
  [[ "$1" != "$transport" ]] && return 0
  ! awk -v a="$2" -v b="$stopSecs" 'BEGIN { exit !(a + 0 == b + 0) }'
}

# True when a patched Pipecat source file changed after process $1 started: the server still runs the
# old code, which may lack the mic mute and the state flags the status line trusts.
serverOlderThanCode() {
  local startedAt file
  startedAt="$(LC_ALL=C ps -o lstart= -p "$1" 2>/dev/null)" || return 1
  startedAt="$(date -d "$startedAt" +%s 2>/dev/null)" || return 1
  for file in "$toolDir"/lib/python*/site-packages/pipecat_mcp_server/{agent.py,agent_ipc.py,processors/kokoro_tts.py} \
              "$toolDir"/lib/python*/site-packages/pipecat/runner/run.py; do
    [[ -e "$file" && "$(stat -c %Y "$file")" -gt "$startedAt" ]] && return 0
  done
  return 1
}
