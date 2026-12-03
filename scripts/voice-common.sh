#!/usr/bin/env bash
# voice-common.sh: paths and speech-recognition settings shared by the voice scripts.
# Usage: source it from another script. It defines variables and functions and changes nothing.
# shellcheck disable=SC2034  # the variables are read by the scripts that source this file

toolDir="$HOME/.local/share/uv/tools/pipecat-ai-mcp-server"
toolPython="$toolDir/bin/python"
modelsDir="$HOME/.local/share/claude-voice/models"
stateDir="$HOME/.cache/claude-voice"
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

# sttModelFor: print the faster-whisper model for a device. CLAUDE_VOICE_STT_MODEL overrides it with any
# faster-whisper model name or Hugging Face repo in CTranslate2 format.
sttModelFor() {
  if [[ -n "${CLAUDE_VOICE_STT_MODEL:-}" ]]; then printf '%s' "$CLAUDE_VOICE_STT_MODEL"; return; fi
  if [[ "$1" == "cuda" ]]; then printf '%s' "$sttModelCuda"; else printf '%s' "$sttModelCpu"; fi
}

# sttComputeType: print the CTranslate2 compute type for a device. CLAUDE_VOICE_STT_COMPUTE overrides it.
sttComputeType() {
  if [[ -n "${CLAUDE_VOICE_STT_COMPUTE:-}" ]]; then printf '%s' "$CLAUDE_VOICE_STT_COMPUTE"; return; fi
  if [[ "$1" == "cuda" ]]; then printf 'float16'; else printf 'int8'; fi
}
