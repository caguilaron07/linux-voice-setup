# Notes: what was tried, what the docs got wrong, and why

## Process

1. Inspected the machine without changing it. Found `voiceEnabled: true`, no voice MCP servers or plugins, and the global `permissions.defaultMode` set to `bypassPermissions`.
2. Researched each candidate from upstream source, not only READMEs, using four parallel research passes. Each claim was marked source-verified, docs only, or unclear.
3. Tested candidates one at a time. Between trials, services were stopped, MCP registrations removed, and LaunchAgents disabled. Every config edit was preceded by a timestamped backup in `~/.claude/backups/voice-setup-20261203-120449/`.
4. Ran the same live script for each candidate in a disposable git copy of `testbed/`. Automated checks ran alongside: STT benchmark, socket bind check, outbound connection monitor, audio file search, and CPU/RSS sampling.

## Design decisions

- **No global registration.** Banshee's `connect` and VoiceMode's README both register MCP servers and hooks globally. Banshee's global Stop hook would push a "speak your status" turn into every Claude session, including text ones. This repo loads the voice MCP server, hooks and allow rules only in `claude-voice` sessions, through `--mcp-config` and `--settings`. Normal sessions are unaffected.
- **Permission mode.** Trials ran with `--permission-mode default` (observed working in L7). After testing, `claude-voice` was switched to `bypassPermissions` at your request. `CLAUDE_VOICE_PERMISSION_MODE=default` restores prompts. In `default` mode only the four loop tools are allowed. Bash, Edit, Write and the Pipecat screen-capture tools all prompt. The README examples that allow `Bash`, `Edit`, `Write` and `mcp__pipecat__*` were not copied.
- **Spoken style.** `configs/prompts/voice-style.md` is appended to the system prompt. It asks for one to three sentences, no code, diffs, paths or URLs read aloud, and confirmation when a heard identifier doesn't exist.

## Discrepancies found

| Source said | Reality |
|---|---|
| Pipecat README: install `pipecat-mcp-server` | The PyPI name is `pipecat-ai-mcp-server`. The executable is `pipecat-mcp-server`. |
| Pipecat README: `/talk`; skills repo: `/pipecat-mcp-server:talk` | Two names for the same skill. This repo uses a system prompt instead. |
| Pipecat `server.py` docstring: stdio | It is streamable HTTP on `localhost:9090`. |
| Pipecat README: Faster Whisper | MLX Whisper on macOS. Faster Whisper is used elsewhere. |
| Pipecat dependency floors | They are uncapped, so a fresh install resolves to versions that break it. |
| VoiceMode docs: services bind to localhost | The start scripts use `--host 0.0.0.0`. |
| VoiceMode docs: `VOICEMODE_PREFER_LOCAL`, `VOICEMODE_CONVERSATION_LOG`, `VOICEMODE_SAVE_RECORDINGS` | Routing ignores PREFER_LOCAL, and the source never reads the other two. |
| VoiceMode: `VOICEMODE_SERVICE_AUTO_ENABLE=false` | The plists are still written with RunAtLoad and would load at login. |
| VoiceMode docs: two marketplace names (`voicemode@voicemode`, `voicemode@mbailey`) and four different `claude mcp add` strings | Not reconciled upstream. |
| Banshee `status`: "microphone ✓" | The login daemon recorded pure silence. The microphone grant was never requested. |
| Banshee defaults | `keep_audio = 7d` and `save_history = true`, which contradicts the "nothing leaves the machine" framing. It stays local but is retained. |
| ONNX Runtime `disable_telemetry_events()` | Does not stop the outbound connection in 1.29–1.32 on macOS. |
| Claude Code docs: `voiceEnabled` | Documented as the "older single-key form" of `voice.enabled`. Your settings use the old form. |

## Dead ends

- **VoiceMode Kokoro under launchd.** The first start failed while building `text2num` with `httpx.ConnectError: [Errno 9] Bad file descriptor`. It looped under KeepAlive. A manual `uv pip install -e .` worked. The root cause was not found.
- **Banshee microphone.** `tccutil reset`, opening the window app, and toggling permissions all failed. Running `banshee serve` from a Ghostty tab worked, using Ghostty's grant, but that lost the hotkey. The daemon later hung on `stop`.
- **RNNoise in Pipecat.** It needs `av.option`, which is gone in `av` 18 and 19. Pinning `av<19` did not help, and it was reverted.
- **First dedupe patch (5 s window).** Duplicates arrived further apart than 5 s. It was replaced with an already-queued-or-15-s rule.
