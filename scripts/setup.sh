#!/usr/bin/env bash
# setup.sh: install the recommended hands-free voice setup for Claude Code (Pipecat MCP, local speech).
# Safe to rerun: each step checks state first. Does not edit ~/.claude settings or register any global MCP server.
#
# Installs:
#   - pipecat-ai-mcp-server 0.0.12 as a uv tool on Python 3.12, with pins that keep it working and private
#   - CUDA wheels (about 3 GB) when an NVIDIA GPU is present, so speech recognition and speech synthesis run on it.
#     CLAUDE_VOICE_STT_DEVICE=cpu with CLAUDE_VOICE_TTS_DEVICE=cpu (or the ttsDevice cpu setting) skips them.
#     The TTS setting alone skips only ONNX Runtime GPU.
#   - PyAudio, for local audio (claude-voice --local), when the PortAudio headers and a C compiler are present.
#     CLAUDE_VOICE_LOCAL_AUDIO=0 skips it.
#   - local patches (scripts/patch-pipecat.sh)
#   - Kokoro ONNX model files (about 350 MB, SHA-256 verified)
#   - faster-whisper models: small.en (about 490 MB), plus large-v3-turbo (about 1.6 GB) for the GPU
#   - claude-voice, voice-up, voice-down, voice-config, voice-mute symlinks in ~/.local/bin
#   - a voice-tray symlink when python3 has PySide6 or PyQt6. CLAUDE_VOICE_TRAY=0 skips it.
set -euo pipefail

repoDir="$(cd "$(dirname "$0")/.." && pwd)"
binDir="$HOME/.local/bin"
# shellcheck source=scripts/voice-common.sh
source "$repoDir/scripts/voice-common.sh"

# Pins, with the reason for each. See docs/notes.md.
pipecatServerVersion="0.0.12"
pins=(
  "mcp<2"               # mcp 2.x removed mcp.server.fastmcp; the server crashes on import
  "pipecat-ai<0.0.102"  # 0.0.102 changed run_tts(text, context_id); the bundled Kokoro service breaks
  "av<17"               # pyrnnoise's audiolab imports av.option, gone in av 17; without it RNNoise noise suppression cannot load
)
# CTranslate2 4.x needs CUDA 12 cuBLAS and cuDNN 9 at run time. voice-up puts them on LD_LIBRARY_PATH.
cudaPins=(
  "nvidia-cublas-cu12"
  "nvidia-cudnn-cu12>=9,<10"
)
# CPU ONNX Runtime, used when speech synthesis stays on the CPU.
ortCpuPin="onnxruntime<1.29"  # 1.29+ sent telemetry on macOS; kept so Linux runs the version diagnose.sh --network checked
# Kokoro on the GPU. 1.26.0 is the last PyPI build for CUDA 12 and cuDNN 9, which ctranslate2 also loads.
# 1.27+ are CUDA 13; their cuDNN wheel overwrites nvidia/cudnn/lib and breaks both. Below the 1.29 telemetry pin.
ortGpuVersion="1.26.0"
# The CUDA provider also loads these. The extras pull them in; pinning them keeps the CUDA 12.9 set that was tested.
ttsGpuPins=(
  "onnxruntime-gpu[cuda,cudnn]==$ortGpuVersion"
  "nvidia-cuda-runtime-cu12==12.9.79"
  "nvidia-curand-cu12==10.3.10.19"
  "nvidia-cufft-cu12==11.4.1.4"
)
# Local audio transport. PyAudio has no Linux wheel, so it builds from source against PortAudio.
localAudioPins=(
  "pyaudio==0.2.14"
)
kokoroFiles=(
  "kokoro-v1.0.onnx 7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"
  "voices-v1.0.bin bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"
)

say() { printf '==> %s\n' "$*"; }
die() { printf 'setup: %s\n' "$*" >&2; exit 1; }
# Temporary file for the GPU install, removed on any exit. The only EXIT trap in this script.
ortExcludes=""
trap '[[ -z "$ortExcludes" ]] || rm -f "$ortExcludes"' EXIT

# hasPortAudioHeaders: succeed when a C compiler can find portaudio.h, which the PyAudio build needs.
hasPortAudioHeaders() {
  command -v cc >/dev/null && printf '#include <portaudio.h>\n' | cc -E -x c - >/dev/null 2>&1
}

# installTool: (re)install the pinned server with the given extra uv arguments.
installTool() {
  uv tool install --reinstall --python 3.12 "$@" "pipecat-ai-mcp-server==$pipecatServerVersion"
}

say "Checking prerequisites"
[[ "$(uname -s)" == "Linux" && "$(uname -m)" == "x86_64" ]] || die "needs Linux on x86_64"
for tool in uv jq curl sha256sum lsof pgrep claude; do
  command -v "$tool" >/dev/null || die "missing $tool (on Fedora or Nobara: sudo dnf install jq curl lsof procps-ng; see README for uv and claude)"
done
mkdir -p "$binDir" "$modelsDir"

wantCuda=0
if [[ "${CLAUDE_VOICE_STT_DEVICE:-auto}" != "cpu" ]] && hasNvidiaGpu; then wantCuda=1; fi
# The free-memory check is left to voice-up: installing is cheap, and free memory changes between runs.
wantTtsGpu=0
if [[ "$(ttsDeviceSetting)" != "cpu" ]] && hasNvidiaGpu; then wantTtsGpu=1; wantCuda=1; fi
wantLocalAudio=0
# A PyAudio build that failed is not retried on every run: each try costs a second full install.
# CLAUDE_VOICE_LOCAL_AUDIO=1 asks for one more try.
localAudioFailed="$(dirname "$modelsDir")/pyaudio-build-failed"
[[ "${CLAUDE_VOICE_LOCAL_AUDIO:-}" == "1" ]] && rm -f "$localAudioFailed"
if [[ "${CLAUDE_VOICE_LOCAL_AUDIO:-1}" != "0" ]] && hasPortAudioHeaders; then
  if [[ -e "$localAudioFailed" ]]; then
    echo "    PyAudio did not build on an earlier run; skipping local audio (CLAUDE_VOICE_LOCAL_AUDIO=1 retries)"
  else
    wantLocalAudio=1
  fi
fi

installedVersion() {
  [[ -x "$toolPython" ]] || return 1
  "$toolPython" -c "import importlib.metadata as m; print(m.version('$1'))" 2>/dev/null
}

needsInstall=0
[[ "$(installedVersion pipecat-ai-mcp-server || true)" == "$pipecatServerVersion" ]] || needsInstall=1
# The CPU and GPU ONNX Runtime packages write the same files, so exactly one of them must be installed.
ortCpu="$(installedVersion onnxruntime || true)"
ortGpu="$(installedVersion onnxruntime-gpu || true)"
if [[ $wantTtsGpu == 1 ]]; then
  [[ -z "$ortCpu" && "$ortGpu" == "$ortGpuVersion" ]] || needsInstall=1
else
  [[ -z "$ortGpu" && -n "$ortCpu" && "$(printf '%s\n1.29\n' "$ortCpu" | sort -V | head -1)" != "1.29" ]] || needsInstall=1
fi
[[ "$(installedVersion pipecat-ai || true)" == "0.0.101" ]] || needsInstall=1
avVersion="$(installedVersion av || echo 99)"
[[ "${avVersion%%.*}" -lt 17 ]] || needsInstall=1
if [[ $wantCuda == 1 ]]; then
  [[ -n "$(cudaLibPath)" ]] || needsInstall=1
  [[ $wantTtsGpu == 0 ]] || ttsGpuRuntime || needsInstall=1
fi
[[ $wantLocalAudio == 0 || "$(installedVersion pyaudio || true)" == "0.2.14" ]] || needsInstall=1

if [[ $needsInstall == 1 ]]; then
  say "Installing pipecat-ai-mcp-server $pipecatServerVersion (Python 3.12, pinned)"
  withArgs=()
  for pin in "${pins[@]}"; do withArgs+=(--with "$pin"); done
  if [[ $wantCuda == 1 ]]; then
    echo "    NVIDIA GPU found: adding the CUDA libraries (about 2.5 GB)"
    for pin in "${cudaPins[@]}"; do withArgs+=(--with "$pin"); done
  fi
  if [[ $wantTtsGpu == 1 ]]; then
    echo "    adding ONNX Runtime GPU $ortGpuVersion so Kokoro speech runs on the GPU (CLAUDE_VOICE_TTS_DEVICE=cpu skips it)"
    # uv stores the excluded names in the tool receipt, not this file's path, so the file can go afterwards.
    # The receipt entry also keeps a later uv tool upgrade from bringing the CPU package back.
    ortExcludes="$(mktemp)"
    printf 'onnxruntime\n' >"$ortExcludes"
    withArgs+=(--excludes "$ortExcludes")
    for pin in "${ttsGpuPins[@]}"; do withArgs+=(--with "$pin"); done
  else
    withArgs+=(--with "$ortCpuPin")
  fi
  if [[ $wantLocalAudio == 1 ]]; then
    echo "    PortAudio headers found: adding PyAudio for local audio"
    localArgs=()
    for pin in "${localAudioPins[@]}"; do localArgs+=(--with "$pin"); done
    if ! installTool "${withArgs[@]}" "${localArgs[@]}"; then
      echo "    the install with PyAudio failed; trying again without local audio"
      wantLocalAudio=0
      installTool "${withArgs[@]}"
      # Only now is PyAudio known to be the cause: the same install worked without it.
      : >"$localAudioFailed"
      echo "    PyAudio did not build; local audio is skipped until CLAUDE_VOICE_LOCAL_AUDIO=1 asks for a retry"
    fi
  else
    installTool "${withArgs[@]}"
  fi
else
  say "pipecat-ai-mcp-server $pipecatServerVersion already installed with pins"
fi
if localAudioReady; then
  echo "    local audio (claude-voice --local) is available"
else
  echo "    local audio (claude-voice --local) is not installed. To add it, $localAudioHelp."
fi

say "Applying local patches"
patchOut="$("$repoDir/scripts/patch-pipecat.sh" 2>&1)" || { printf '%s\n' "$patchOut" >&2; die "patching failed"; }
grep '^patch-pipecat' <<<"$patchOut"
if grep -qE 'patch (applied|updated)' <<<"$patchOut" && lsof -nP -iTCP:9090 -sTCP:LISTEN >/dev/null 2>&1; then
  echo "    the running voice server still has the old code; the next claude-voice or voice-up restarts it"
fi

say "Kokoro model files"
for entry in "${kokoroFiles[@]}"; do
  read -r name sha <<<"$entry"
  target="$modelsDir/$name"
  if [[ -f "$target" ]] && [[ "$(sha256sum "$target" | cut -d' ' -f1)" == "$sha" ]]; then
    echo "    $name ok"
    continue
  fi
  echo "    downloading $name"
  curl -fL --retry 3 -o "$target.part" \
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/$name"
  [[ "$(sha256sum "$target.part" | cut -d' ' -f1)" == "$sha" ]] || { rm -f "$target.part"; die "checksum mismatch for $name"; }
  mv "$target.part" "$target"
done
# Pipecat's Kokoro service looks in ~/.cache/kokoro-onnx; point it at the verified files.
mkdir -p "$HOME/.cache/kokoro-onnx"
for entry in "${kokoroFiles[@]}"; do
  read -r name _ <<<"$entry"
  ln -sfn "$modelsDir/$name" "$HOME/.cache/kokoro-onnx/$name"
done

say "faster-whisper models"
# The default models are always fetched, so speech recognition still works when the GPU is unavailable
# or the model named in the voice settings is missing.
whisperModels=("$(sttDefaultModel cpu)")
[[ $wantCuda == 1 ]] && whisperModels+=("$(sttDefaultModel cuda)")
[[ -z "${CLAUDE_VOICE_STT_MODEL:-}" ]] || whisperModels+=("$CLAUDE_VOICE_STT_MODEL")
for model in "${whisperModels[@]}"; do
  sttModelFetch "$model" || die "could not download $model"
  echo "    $model ok"
done
# A model from the voice settings is optional: voice-up falls back to the default when it is missing.
configModel="$(sttConfigModel)"
if [[ -n "$configModel" && " ${whisperModels[*]} " != *" $configModel "* ]]; then
  if sttModelFetch "$configModel"; then
    echo "    $configModel ok (voice settings)"
  else
    echo "    warning: could not download $configModel, the sttModel in the voice settings; voice-up will use the default"
  fi
fi
if [[ $wantCuda == 1 ]]; then
  echo "    speech recognition will run on the NVIDIA GPU"
else
  echo "    speech recognition will run on the CPU"
fi

say "Linking commands into $binDir"
for cmd in claude-voice voice-up voice-down voice-config voice-mute; do
  chmod +x "$repoDir/scripts/$cmd"
  ln -sfn "$repoDir/scripts/$cmd" "$binDir/$cmd"
done
# The tray icon is optional: it needs a Qt binding in the system python3.
if [[ "${CLAUDE_VOICE_TRAY:-1}" != "0" ]] && "$repoDir/scripts/voice-tray" --self-test >/dev/null 2>&1; then
  ln -sfn "$repoDir/scripts/voice-tray" "$binDir/voice-tray"
  echo "    voice-tray linked; voice-up starts it"
else
  [[ -L "$binDir/voice-tray" && "$(readlink "$binDir/voice-tray")" == "$repoDir/scripts/voice-tray" ]] && rm -f "$binDir/voice-tray"
  if [[ "${CLAUDE_VOICE_TRAY:-1}" == "0" ]]; then
    echo "    voice-tray skipped (CLAUDE_VOICE_TRAY=0)"
  else
    echo "    voice-tray skipped (optional; needs PySide6 or PyQt6 for python3, for example: sudo dnf install python3-pyside6)"
  fi
fi
case ":$PATH:" in *":$binDir:"*) ;; *) echo "    add $binDir to PATH" ;; esac

say "Done. Run scripts/diagnose.sh, then: claude-voice"
