# mac-voice-setup

Hands-free voice conversation with Claude Code on macOS, fully local. You speak, Claude works in your normal terminal session, and Claude answers out loud in short sentences. Code stays on screen.

It uses the [Pipecat MCP server](https://github.com/pipecat-ai/pipecat-mcp-server) 0.0.12, pinned and patched by this repo. Speech recognition is MLX Whisper large-v3-turbo, speech output is Kokoro, and turn detection is Silero VAD plus Smart Turn. Audio runs in a browser tab on `localhost:7860`.

The comparison and the reasons for this pick are in [`docs/comparison.md`](docs/comparison.md). Tested versions are in [`VERSIONS.md`](VERSIONS.md).

## Setup

Requirements: Apple Silicon, Homebrew, `uv`, Claude Code, and a browser with microphone permission.

```sh
scripts/setup.sh        # install pinned server, apply patches, fetch about 2 GB of models
scripts/diagnose.sh     # read-only checks; add --network to confirm zero outbound connections
```

`setup.sh` is safe to rerun. It never touches `~/.claude`. It links `claude-voice`, `voice-up` and `voice-down` into `~/.local/bin`.

## Daily use

1. In any project, run `claude-voice` instead of `claude`. It starts the voice server and opens Claude Code with the voice config loaded for this session only.
2. Say or type "let's talk".
3. Open `http://localhost:7860` and click Connect. Claude greets you.
4. Talk normally. Interrupt any time by speaking over it.
5. Say "goodbye" to end voice. The Claude session continues in text.
6. Run `voice-down` to free about 3 GB of memory.

Don't press Esc while Claude is listening. It desyncs the server (upstream issue #10). If it happens, say "let's talk" again or run `voice-down` and restart.

Set `CLAUDE_VOICE_DEBUG=1` to write a server log to `~/.cache/claude-voice/pipecat.log`. The log contains transcripts, so delete it afterwards.

## Privacy and permissions

- Speech recognition and synthesis run on this Mac. There is no cloud fallback.
- Both ports listen on loopback only. Google STUN and ONNX Runtime telemetry are removed, and `HF_HUB_OFFLINE=1` blocks Hugging Face calls. `diagnose.sh --network` checks this.
- No audio, transcripts or logs are saved by default.
- The voice MCP server exists only in `claude-voice` sessions.
- `claude-voice` runs with `--permission-mode bypassPermissions`, matching your global setting. Claude acts on what it heard without asking, so a misheard command runs unconfirmed. Run `CLAUDE_VOICE_PERMISSION_MODE=default claude-voice` to get prompts back for a session. With `default`, only `mcp__pipecat__start`, `listen`, `speak` and `stop` skip the prompt.

## Undo

```sh
scripts/uninstall.sh --dry-run   # show what would be removed
scripts/uninstall.sh             # remove server, models, caches and command links
```

Your Claude Code settings were never changed by the final setup. Backups of the originals from the trials are in `~/.claude/backups/voice-setup-20261203-120449/`.

## Repo layout

| Path | Contents |
|---|---|
| `scripts/` | `setup.sh`, `diagnose.sh`, `uninstall.sh`, `claude-voice`, `voice-up`, `voice-down`, `patch-pipecat.sh`, telemetry and STT benchmarks, resource monitor |
| `scripts/hooks/` | Text-to-speech Stop hook used by the Handy trial, kept as the fallback option |
| `configs/` | Per-session MCP and settings files, plus spoken-style prompts. `banshee/` and `hook/` are trial configs. |
| `testbed/` | Small fixture project for the live test script |
| `docs/` | Test script, comparison, and notes on discrepancies and dead ends |
| `results/` | Per-trial results and STT benchmark JSON |

## Open issues

- **Duplicate utterances during tool runs.** Patched and verified in simulation, not yet retested live.
- **RNNoise unavailable** with `av` 19. The browser's noise suppression and echo cancellation still apply.
- **Esc during `listen()`** desyncs the server (upstream #10).
- **Upstream inactive** since 2026-02-12. Upgrading any pinned package can break the setup.
- **End-to-end delay not measured.** It felt natural in testing.
- **Speech during a running task** is answered after the task, not during it.

## Manual tests still to run

- L6 again, to confirm the dedupe patch live.
- A headset or external mic.
- `claude-voice` in a real project other than `testbed/`.
