#!/usr/bin/env bash
# uninstall.sh: fully remove the voice setup installed by scripts/setup.sh.
# Usage: scripts/uninstall.sh [--dry-run] [--yes]
# Removes the Pipecat uv tool, model files, caches, and command symlinks. This repo is left in place.
# Nothing in ~/.claude is touched: setup.sh never changes Claude Code settings or MCP registrations.
set -uo pipefail

repoDir="$(cd "$(dirname "$0")/.." && pwd)"
# Hugging Face repos behind the faster-whisper model names in scripts/voice-common.sh.
whisperRepos=("mobiuslabsgmbh/faster-whisper-large-v3-turbo" "Systran/faster-whisper-small.en")
dryRun=0
assumeYes=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) dryRun=1 ;;
    --yes) assumeYes=1 ;;
    *) echo "usage: uninstall.sh [--dry-run] [--yes]" >&2; exit 2 ;;
  esac
done

run() {
  if [[ $dryRun == 1 ]]; then printf 'would run: %s\n' "$*"; else "$@"; fi
}

cat <<EOF
This removes:
  - the running voice server (voice-down)
  - uv tool pipecat-ai-mcp-server and its virtualenv (including the CUDA libraries and ONNX Runtime GPU, if installed)
  - Hugging Face cache entries for faster-whisper large-v3-turbo and small.en (about 2.1 GB)
  - ~/.local/share/claude-voice (Kokoro model files), ~/.cache/kokoro-onnx, ~/.cache/claude-voice
  - ~/.config/claude-voice (voice settings)
  - ~/.local/bin/{claude-voice,voice-up,voice-down,voice-config,voice-mute,voice-tray} if they point into this repo
EOF
if [[ $dryRun == 0 && $assumeYes == 0 ]]; then
  read -r -p "Continue? [y/N] " answer
  [[ "$answer" =~ ^[Yy]$ ]] || { echo "Nothing removed."; exit 0; }
fi

run "$repoDir/scripts/voice-down"
# The tray icon, if it runs from this repo.
# pgrep takes a pattern, so the repo path is compared as plain text against each candidate.
for pid in $(pgrep -u "$(id -u)" -f 'voice-tray$' || true); do
  if [[ "$(tr '\0' ' ' <"/proc/$pid/cmdline" 2>/dev/null)" == *"$repoDir/scripts/voice-tray "* ]]; then run kill "$pid"; fi
done

hfCli="$HOME/.local/share/uv/tools/pipecat-ai-mcp-server/bin/hf"
if [[ -x "$hfCli" ]]; then
  for repo in "${whisperRepos[@]}"; do
    [[ -d "$HOME/.cache/huggingface/hub/models--${repo//\//--}" ]] && run "$hfCli" cache rm "model/$repo" --yes
  done
fi
command -v uv >/dev/null && uv tool list 2>/dev/null | grep -q '^pipecat-ai-mcp-server ' && run uv tool uninstall pipecat-ai-mcp-server

for path in "$HOME/.local/share/claude-voice" "$HOME/.cache/kokoro-onnx" "$HOME/.cache/claude-voice" "$HOME/.config/claude-voice"; do
  [[ -e "$path" ]] && run rm -rf "$path"
done

for cmd in claude-voice voice-up voice-down voice-config voice-mute voice-tray; do
  link="$HOME/.local/bin/$cmd"
  [[ -L "$link" && "$(readlink "$link")" == "$repoDir/scripts/$cmd" ]] && run rm -f "$link"
done

cat <<'EOF'
Done. Left in place on purpose:
  - this repo
  - system packages (jq, curl, lsof, and portaudio-devel or python3-pyside6 if you added them)
  - any keyboard shortcut you bound to voice-mute (remove it in your desktop's shortcut settings)
  - uv's download cache: uv cache clean
  - the microphone permission your browser stored for http://localhost:7860 (remove it in the browser's site settings)
  - any other faster-whisper model you set with CLAUDE_VOICE_STT_MODEL: hf cache ls
EOF
