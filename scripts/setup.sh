#!/usr/bin/env bash
# setup.sh: install the recommended hands-free voice setup for Claude Code (Pipecat MCP, local speech).
# Safe to rerun: each step checks state first. Does not edit ~/.claude settings or register any global MCP server.
#
# Installs:
#   - pipecat-ai-mcp-server 0.0.12 as a uv tool on Python 3.12, with pins that keep it working and private
#   - local patches (scripts/patch-pipecat.sh)
#   - Kokoro ONNX model files (about 350 MB, SHA-256 verified) and MLX Whisper large-v3-turbo (about 1.6 GB)
#   - claude-voice, voice-up, voice-down symlinks in ~/.local/bin
set -euo pipefail

repoDir="$(cd "$(dirname "$0")/.." && pwd)"
binDir="$HOME/.local/bin"
modelsDir="$HOME/.local/share/claude-voice/models"
toolDir="$HOME/.local/share/uv/tools/pipecat-ai-mcp-server"
toolPython="$toolDir/bin/python"

# Pins, with the reason for each. See docs/notes.md.
pipecatServerVersion="0.0.12"
pins=(
  "mcp<2"               # mcp 2.x removed mcp.server.fastmcp; the server crashes on import
  "pipecat-ai<0.0.102"  # 0.0.102 changed run_tts(text, context_id); the bundled Kokoro service breaks
  "onnxruntime<1.29"    # 1.29+ sends telemetry to *.events.data.microsoft.com on macOS
)
kokoroFiles=(
  "kokoro-v1.0.onnx 7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"
  "voices-v1.0.bin bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"
)
whisperRepo="mlx-community/whisper-large-v3-turbo"

say() { printf '==> %s\n' "$*"; }
die() { printf 'setup: %s\n' "$*" >&2; exit 1; }

say "Checking prerequisites"
[[ "$(uname -s)" == "Darwin" && "$(uname -m)" == "arm64" ]] || die "needs macOS on Apple Silicon"
for tool in uv jq curl shasum claude; do
  command -v "$tool" >/dev/null || die "missing $tool (install with Homebrew, or see README)"
done
mkdir -p "$binDir" "$modelsDir"

installedVersion() {
  [[ -x "$toolPython" ]] || return 1
  "$toolPython" -c "import importlib.metadata as m; print(m.version('$1'))" 2>/dev/null
}

needsInstall=0
[[ "$(installedVersion pipecat-ai-mcp-server || true)" == "$pipecatServerVersion" ]] || needsInstall=1
ortVersion="$(installedVersion onnxruntime || echo 0)"
[[ "$(printf '%s\n1.29\n' "$ortVersion" | sort -V | head -1)" != "1.29" ]] || needsInstall=1
[[ "$(installedVersion pipecat-ai || true)" == "0.0.101" ]] || needsInstall=1

if [[ $needsInstall == 1 ]]; then
  say "Installing pipecat-ai-mcp-server $pipecatServerVersion (Python 3.12, pinned)"
  withArgs=()
  for pin in "${pins[@]}"; do withArgs+=(--with "$pin"); done
  uv tool install --reinstall --python 3.12 "${withArgs[@]}" "pipecat-ai-mcp-server==$pipecatServerVersion"
else
  say "pipecat-ai-mcp-server $pipecatServerVersion already installed with pins"
fi

say "Applying local patches"
"$repoDir/scripts/patch-pipecat.sh" 2>&1 | grep '^patch-pipecat'

say "Kokoro model files"
for entry in "${kokoroFiles[@]}"; do
  read -r name sha <<<"$entry"
  target="$modelsDir/$name"
  if [[ -f "$target" ]] && [[ "$(shasum -a 256 "$target" | cut -d' ' -f1)" == "$sha" ]]; then
    echo "    $name ok"
    continue
  fi
  echo "    downloading $name"
  curl -fL --retry 3 -o "$target.part" \
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/$name"
  [[ "$(shasum -a 256 "$target.part" | cut -d' ' -f1)" == "$sha" ]] || { rm -f "$target.part"; die "checksum mismatch for $name"; }
  mv "$target.part" "$target"
done
# Pipecat's Kokoro service looks in ~/.cache/kokoro-onnx; point it at the verified files.
mkdir -p "$HOME/.cache/kokoro-onnx"
for entry in "${kokoroFiles[@]}"; do
  read -r name _ <<<"$entry"
  ln -sfn "$modelsDir/$name" "$HOME/.cache/kokoro-onnx/$name"
done

say "MLX Whisper model ($whisperRepo)"
"$toolPython" -c "from huggingface_hub import snapshot_download; snapshot_download('$whisperRepo')" >/dev/null 2>&1 \
  || die "could not download $whisperRepo"
echo "    ok"

say "Linking commands into $binDir"
for cmd in claude-voice voice-up voice-down; do
  chmod +x "$repoDir/scripts/$cmd"
  ln -sfn "$repoDir/scripts/$cmd" "$binDir/$cmd"
done
case ":$PATH:" in *":$binDir:"*) ;; *) echo "    add $binDir to PATH" ;; esac

say "Done. Run scripts/diagnose.sh, then: claude-voice"
