# Trial C: Handy 0.10.2 plus a local TTS Stop hook

Run on 2026-12-03, around 13:10 CT.

Setup:
- `brew install --cask handy`. The app is notarized, with Developer ID `UWFLB4GC25`.
- Handy dictates locally with Parakeet V3.
- The repo hook `scripts/hooks/speak.sh` runs on `Stop` (async) and speaks a summary of `last_assistant_message` with Kokoro ONNX. It falls back to `say`.
- A `UserPromptSubmit` hook stops speech when you send the next prompt.
- Both hooks load only through `claude-voice --profile hook`.

## Result: failed on the hands-free requirement

Dictation worked, but every turn needs a button. You hold Handy's shortcut to talk, and Handy's Auto Submit setting (`auto_submit`, off by default) only removes the Enter press. Handy has no hands-free or always-listening mode. The user ruled out any setup that needs a button, so the live script was stopped.

## What was verified anyway

| Check | Result |
|---|---|
| Hook returns to Claude | 0.06 s. Speech runs detached. |
| Kokoro ONNX time to audio ready | 1.15–1.67 s per reply, including model load. No resident service. |
| Summary for speech | 13 unit tests pass (`python3 -m unittest discover -s scripts/hooks`). Code, tables, diffs and URLs are dropped, paths become base names, and output is capped at 3 sentences and 350 characters. |
| Stop on new prompt | `speak.sh hush` kills the player process group and empties `~/.cache/claude-voice/tmp`. No WAV is left behind. |
| Handy defaults to change | `recording_retention_period = preserve_limit` keeps the last 5 recordings. `update_checks_enabled = true`. |

## Reuse

The hook is independent of Handy. It can give spoken replies to any setup where input is typed or dictated, and the user can bring it back if hands-free stops being a requirement.
