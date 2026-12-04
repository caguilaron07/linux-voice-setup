#!/usr/bin/env bash
# voice-common.sh: paths and speech recognition and synthesis settings shared by the voice scripts.
# Usage: source it from another script. It defines variables and functions and changes nothing.
# shellcheck disable=SC2034  # the variables are read by the scripts that source this file

toolDir="$HOME/.local/share/uv/tools/pipecat-ai-mcp-server"
toolPython="$toolDir/bin/python"
modelsDir="$HOME/.local/share/claude-voice/models"
stateDir="$HOME/.cache/claude-voice"
voiceConfigFile="$HOME/.config/claude-voice/voice.json"
# Silence, in seconds, that ends a spoken turn when CLAUDE_VOICE_STOP_SECS is not set.
defaultStopSecs="0.8"
# Files in stateDir that describe one run of the server. voice-down removes them. The mute flag and the
# session list are not in this list: they outlive the server.
voiceRunFiles=(pipecat.pid transport pending voice-session active listening speaking tts-cpu-fallback)
# Command line of the voice server and of its audio child, both run by the Pipecat tool's Python.
toolProcessPattern='pipecat-ai-mcp-server/bin/python[0-9.]* (.*pipecat-mcp-server|-c from multiprocessing)'

# ensureStateDir: create the state folder, private to the user. The debug log there can hold transcripts.
ensureStateDir() {
  mkdir -p "$stateDir" && chmod 700 "$stateDir"
}

# isVoiceServerPid: succeed when process $1 is the voice server or its audio child. A stale PID file can
# name any process, so nothing is trusted or stopped on a PID alone.
isVoiceServerPid() {
  local parts=()
  [[ "$1" =~ ^[0-9]+$ ]] || return 1
  { mapfile -d '' parts <"/proc/$1/cmdline"; } 2>/dev/null || return 1
  [[ "${parts[*]}" =~ $toolProcessPattern ]]
}

# otherLocalSessions: succeed when a claude-voice session other than process $1 is registered in
# sessions/ and still running. Entries whose process is gone, or is no longer claude-voice, are removed.
otherLocalSessions() {
  local file pid part parts
  for file in "$stateDir/sessions"/*; do
    [[ -e "$file" ]] || continue
    pid="${file##*/}"
    [[ "$pid" == "$1" ]] && continue
    parts=()
    if [[ "$pid" =~ ^[0-9]+$ ]] && { mapfile -d '' parts <"/proc/$pid/cmdline"; } 2>/dev/null; then
      for part in "${parts[@]}"; do
        [[ "${part##*/}" == "claude-voice" ]] && return 0
      done
    fi
    rm -f "$file"
  done
  return 1
}
# Default faster-whisper models, picked with scripts/bench/stt_bench.py (see results/stt/ and docs/notes.md).
sttModelCuda="large-v3-turbo"
sttModelCpu="small.en"

# cudaLibPath: print the tool's bundled NVIDIA library directories (cuBLAS, cuDNN, and the CUDA runtime, cuRAND
# and cuFFT that ONNX Runtime needs) joined with ":". Empty when not installed.
cudaLibPath() {
  local dir joined=""
  for dir in "$toolDir"/lib/python*/site-packages/nvidia/*/lib; do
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

# sttModelFetch: download the named faster-whisper model unless it is already in the cache.
sttModelFetch() {
  "$toolPython" -I -c "import sys; from faster_whisper.utils import download_model; download_model(sys.argv[1])" "$1" >/dev/null 2>&1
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

# Free video memory, in MiB, that auto mode needs before it puts Kokoro on the GPU, and the extra it keeps
# for Whisper when speech recognition is on the GPU too. Measured on an RTX 3050 Ti in the live server: Kokoro
# alone peaks at about 1.13 GB, and Kokoro with large-v3-turbo float16 at about 3.13 GB, because they share one
# CUDA context. See docs/notes.md. sttVramMiB is for the default GPU model, large-v3-turbo float16. Another
# sttModel or compute type can need more or less, so set ttsDevice explicitly when auto picks wrong.
ttsVramMiB=1300
sttVramMiB=2100

# ttsDeviceSetting: print the speech synthesis device asked for: "auto", "cuda" or "cpu".
# CLAUDE_VOICE_TTS_DEVICE=cuda|cpu comes first, then the ttsDevice voice setting, then auto.
ttsDeviceSetting() {
  local configDevice=""
  case "${CLAUDE_VOICE_TTS_DEVICE:-}" in
    cuda|cpu) printf '%s' "$CLAUDE_VOICE_TTS_DEVICE"; return ;;
  esac
  if [[ -f "$voiceConfigFile" ]]; then
    configDevice="$(jq -r '(.ttsDevice? // empty) | select(. == "cuda" or . == "cpu")' "$voiceConfigFile" 2>/dev/null || true)"
  fi
  printf '%s' "${configDevice:-auto}"
}

# ttsGpuRuntime: succeed when ONNX Runtime's CUDA provider and the NVIDIA libraries it loads are installed.
ttsGpuRuntime() {
  local sitePackages lib
  for sitePackages in "$toolDir"/lib/python*/site-packages; do
    [[ -e "$sitePackages/onnxruntime/capi/libonnxruntime_providers_cuda.so" ]] || continue
    for lib in cuda_runtime curand cufft cublas cudnn; do
      [[ -d "$sitePackages/nvidia/$lib/lib" ]] || continue 2
    done
    return 0
  done
  return 1
}

# requireTtsGpuRuntime: fail, after saying why with the calling script's name $1 as the prefix, when the speech
# synthesis device $2 is cuda and the GPU speech runtime is not installed. Succeeds for any other device.
requireTtsGpuRuntime() {
  if [[ "$2" == "cuda" ]] && ! ttsGpuRuntime; then
    echo "$1: speech synthesis on cuda needs the GPU speech runtime, which is not installed; run scripts/setup.sh" >&2
    return 1
  fi
}

# ttsVramFree: print the free video memory of GPU 0 in MiB. Prints nothing when nvidia-smi cannot tell.
ttsVramFree() {
  local free
  free="$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits -i 0 2>/dev/null | head -1 | tr -d ' ')"
  [[ "$free" =~ ^[0-9]+$ ]] && printf '%s' "$free"
  return 0
}

# ttsVramNeed: print the free MiB auto mode needs for Kokoro, given the speech recognition device $1.
ttsVramNeed() {
  if [[ "$1" == "cuda" ]]; then printf '%s' $((ttsVramMiB + sttVramMiB)); else printf '%s' "$ttsVramMiB"; fi
}

# ttsVramFits: succeed when GPU 0 has room for Kokoro, next to Whisper when speech recognition device $1 is cuda.
ttsVramFits() {
  local free
  free="$(ttsVramFree)"
  [[ -n "$free" && "$free" -ge "$(ttsVramNeed "$1")" ]]
}

# ttsDevice: print the device speech synthesis runs on, "cuda" or "cpu". $1 is the speech recognition device,
# computed with sttDevice when not given. Auto mode picks cuda only when the GPU runtime is installed, the GPU
# works, and it has enough free memory.
ttsDevice() {
  local setting
  setting="$(ttsDeviceSetting)"
  if [[ "$setting" != "auto" ]]; then printf '%s' "$setting"; return; fi
  if ttsGpuRuntime && hasNvidiaGpu && ttsVramFits "${1:-$(sttDevice)}"; then printf 'cuda'; else printf 'cpu'; fi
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

# serverTtsDevice: print the speech synthesis device of the running server, process $1, from its environment:
# "cuda" or "cpu". A server started without CLAUDE_VOICE_TTS_DEVICE runs Kokoro on the CPU. Fails when the
# environment cannot be read.
serverTtsDevice() {
  local env
  [[ "$1" =~ ^[0-9]+$ ]] || return 1
  env="$(tr '\0' '\n' 2>/dev/null <"/proc/$1/environ")" || return 1
  if [[ "$(sed -n 's/^CLAUDE_VOICE_TTS_DEVICE=//p' <<<"$env" | head -1)" == "cuda" ]]; then printf 'cuda'; else printf 'cpu'; fi
}

# True when the caller's CLAUDE_VOICE_TTS_DEVICE forces cuda or cpu and the running server's device, $1, is
# another one or unknown (empty). The ttsDevice voice setting never restarts a running server.
ttsDeviceChangeAsked() {
  [[ "${CLAUDE_VOICE_TTS_DEVICE:-}" == "cuda" || "${CLAUDE_VOICE_TTS_DEVICE:-}" == "cpu" ]] && [[ "$CLAUDE_VOICE_TTS_DEVICE" != "$1" ]]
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
