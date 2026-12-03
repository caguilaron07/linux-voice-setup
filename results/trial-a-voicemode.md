# Trial A: VoiceMode 9.2.1 (hardened)

Run on 2026-12-03, 12:25–12:36 CT, with the built-in MacBook mic and speakers, in Ghostty, using Claude Code 2.1.335 (Opus, high effort).

Setup:
- `uv tool install --python 3.12 voice-mode==9.2.1`
- whisper.cpp `large-v3-turbo` with Core ML
- Kokoro-FastAPI v0.2.4 on MPS
- Both bound to `127.0.0.1`, local URLs only, no OpenAI key
- MCP registered with `--tools-enabled converse`
- One allow rule, `mcp__voicemode__converse`

## Live script

Scored from the VoiceMode exchange log and the Claude session transcript. L5 and L6 results come from the user.

| ID | Result | Evidence |
|---|---|---|
| L1 project | Pass | "It's called voice testbed, a small fixture project…" |
| L2 explain | Pass | Short summary of parseDuration, no code read aloud. |
| L3 follow-up | Pass | "It throws an error saying empty input." Context was kept. |
| L4 tricky path | Pass | Whisper heard "use WebRTC session. Do not TS… on ICE candidate". Claude still opened `useWebRTCSession.ts` and answered. |
| L5 interrupt | Fail | You cannot talk over it. The six-part walkthrough played to the end, and the mic is closed during playback (upstream issues #211, #312, #585). |
| L6 speak during tool run | Fail | Nothing was captured between 12:33:44 and 12:34:36. The mic is only open inside a `converse` call, so speech during a tool run is lost. The task itself finished. |
| L7 permission-gated edit | Pass | Claude announced the edit, and the Edit permission prompt appeared and was approved on the keyboard. `converse` itself did not prompt. |
| L8 service killed | Pass | The tool returned `STT service connection failed: http://127.0.0.1:2022/...: Connection error.` with no fallback provider attempted. It recovered after the restart without restarting Claude. |
| L9 back to text | Not run | No typed prompt after "goodbye". |

## Measurements

| Metric | Value | Source |
|---|---|---|
| STT benchmark, 15 phrases by 2 voices | 25/30 phrases with all keywords, 93% keyword recall, median 0.50 s per request | `results/stt/voicemode-whispercpp-large-v3-turbo.json` |
| Live STT time per utterance | 1.0–1.1 s after recording stops | VoiceMode timing |
| Silence before end of turn | about 1 s (`SILENCE_THRESHOLD_MS=1000`) | config default |
| TTS time to first audio, live | 0.75–1.65 s, typically about 0.8 s | VoiceMode timing |
| Claude think and act time | 9 s for a simple follow-up (L3), 23 s with tool use (L1) | log timestamps |
| Memory | whisper-server 1.76 GB RSS, Kokoro 1.43 GB RSS | `scripts/monitor.sh` |
| CPU at 2 s sampling | whisper below 3%, Kokoro peak 16%. Inference runs on Metal/ANE, so CPU% understates the load. | `scripts/monitor.sh` |
| Disk | whisper 3.6 GB (source, build, model, Core ML encoder), Kokoro venv 1.7 GB plus model | `du` |
| Outbound connections from voice processes | None. Only `claude` talked to Anthropic. | `scripts/monitor.sh` |
| Listening sockets | `127.0.0.1:2022`, `127.0.0.1:8880` | `lsof` |
| Audio files written | None. Only bundled sound assets exist under `~/.voicemode`. | `find` |

## Problems found

- **Upstream binds to all interfaces.** Both start scripts bind `0.0.0.0` with no auth. They were patched to `127.0.0.1`, and a reinstall overwrites the patch. `scripts/diagnose.sh` checks for this.
- **Transcripts are always logged.** Every utterance is written to `~/.voicemode/logs/conversations/exchanges_*.jsonl` and `heard_*.jsonl`, and there is no off switch in 9.2.1.
- **First Kokoro start failed under launchd.** The dependency build hit `httpx.ConnectError: [Errno 9] Bad file descriptor` and looped under KeepAlive. A manual `uv pip install -e .` fixed it. The cause was not confirmed.
- **LaunchAgents load at login.** The plists are written with RunAtLoad and KeepAlive even with `VOICEMODE_SERVICE_AUTO_ENABLE=false`, so they would start at next login unless disabled.
- **Claude's own time dominates the delay.** On Opus at high effort, the gap between your words and the reply is mostly model time, not speech processing.
