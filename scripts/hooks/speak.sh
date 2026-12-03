#!/usr/bin/env bash
# speak.sh: Claude Code hook entry point for reading replies aloud.
#   speak.sh stop   Stop hook. Reads hook JSON on stdin, speaks a short summary of last_assistant_message.
#   speak.sh hush   UserPromptSubmit hook, or run by hand. Stops any speech in progress.
# Speech runs detached, so the hook returns immediately. Never fails the hook.
set -uo pipefail

hookDir="$(cd "$(dirname "$0")" && pwd)"
stateDir="$HOME/.cache/claude-voice"
pidFile="$stateDir/tts.pid"
mkdir -p "$stateDir"

hush() {
  if [[ -f "$pidFile" ]]; then
    local pid
    pid="$(cat "$pidFile" 2>/dev/null)"
    # The speaker runs as its own process group (set -m), so kill the whole group: uv, python and the audio player.
    [[ -n "$pid" ]] && kill -TERM -- "-$pid" 2>/dev/null
    rm -f "$pidFile"
  fi
  pkill -f "$hookDir/kokoro_say.py" 2>/dev/null
  sleep 0.2
  rm -f "$stateDir"/tmp/*.wav 2>/dev/null
  return 0
}

case "${1:-}" in
  hush)
    hush
    ;;
  stop)
    input="$(cat)"
    command -v jq >/dev/null || exit 0
    # A Stop hook that re-prompts would set stop_hook_active; never speak twice for one turn.
    [[ "$(jq -r '.stop_hook_active // false' <<<"$input")" == "true" ]] && exit 0
    reply="$(jq -r '.last_assistant_message // empty' <<<"$input")"
    [[ -z "$reply" ]] && exit 0
    text="$(printf '%s' "$reply" | python3 "$hookDir/voice_text.py")"
    [[ -z "$text" ]] && exit 0
    hush
    set -m
    nohup "$hookDir/kokoro_say.py" "$text" >>"$stateDir/tts.err" 2>&1 &
    echo $! >"$pidFile"
    ;;
  *)
    echo "usage: speak.sh stop|hush" >&2
    ;;
esac
exit 0
