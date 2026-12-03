# Trial D: Pipecat MCP Server 0.0.12 (pinned and patched), the recommended setup

Run on 2026-12-03, 13:29–14:01 CT, in three sessions. Audio went through the browser (Chrome or Brave at `localhost:7860`) using the built-in mic and speakers. Claude Code 2.1.335 (Opus, high effort).

Setup:
- `uv tool install --python 3.12 --with 'mcp<2' --with 'pipecat-ai<0.0.102' --with 'onnxruntime<1.29' pipecat-ai-mcp-server==0.0.12`.
- `scripts/patch-pipecat.sh` removes Google STUN and drops duplicate utterances.
- Models: MLX Whisper large-v3-turbo, Kokoro ONNX `af_heart`, Silero VAD, Smart Turn v3.2.
- The MCP server is loaded per session by `claude-voice` through `--mcp-config`.
- Allow rules exist only in that session, for `start`, `listen`, `speak` and `stop`. The screen tools still prompt.

## Live script

Scored from the Claude transcripts and the server log, with your notes.

| ID | Result | Evidence |
|---|---|---|
| L1 project | Pass | A short summary. |
| L2 explain | Pass | A short summary. |
| L3 follow-up | Pass | "It throws an error that says parse duration, empty input." |
| L4 tricky path | Pass | Heard "use for RTC session dot TS … on ice candidate". It still opened `useWebRTCSession.ts`. |
| L5 interrupt | **Pass** | You cut in with "Wait, what is a candidate?" and it stopped and answered. The server log has 10 `InterruptionTaskFrame` events in session 1. |
| L6 speak during tool run | Partial | Speech during `npm run long-task` was kept and answered right after the task. It does not reach Claude mid-task, because Claude only reads speech at `listen()`. **Bug:** the sentence was delivered 3 times in session 1 and twice in session 3. A dedupe patch (identical text already queued, or heard within 15 s) is applied and verified in simulation. It has not been retested live. |
| L7 permission-gated edit | Pass | It announced the change, the Edit went through the normal prompt, and it confirmed. |
| L8 dropped connection | Pass | After the tab closed, `listen()` returned "I just disconnected, but I might come back." After reconnecting at `localhost:7860`, the conversation resumed in the same Claude session. Quirk: Claude treats that notice as if you said it. |
| L9 end voice | Pass | "Goodbye" led to a spoken confirmation, then `stop()`. Claude Code keeps the context afterwards. |

## Measurements

| Metric | Value | Source |
|---|---|---|
| STT benchmark (MLX Whisper large-v3-turbo) | 25/30 phrases with all keywords, 93% keyword recall, median 0.37 s per phrase warm | `results/stt/pipecat-mlx-whisper-large-v3-turbo.json` |
| End-of-turn detection | Silero VAD `stop_secs=0.2` plus a Smart Turn model | `agent.py` |
| Memory | about 3.0 GB RSS peak for the audio child (Whisper, Kokoro, VAD) and about 70 MB for the idle MCP server | `scripts/monitor.sh` |
| CPU | 490–500% peak during transcription, mean 6–11% over a session | `scripts/monitor.sh` |
| Disk | 1.6 GB Whisper, 350 MB Kokoro, uv tool venv about 1 GB | `du`, `hf cache ls` |
| Outbound connections | Session 1 had two: CloudFront (Hugging Face hub check) and `*.events.data.microsoft.com` (ONNX Runtime telemetry). **None after the fix** (final session and `diagnose.sh --network`). | `scripts/monitor.sh`, TLS certificate check |
| Listening sockets | `127.0.0.1` and `[::1]` on 9090 (MCP) and 7860 (audio page) | `lsof`, `diagnose.sh` |
| Audio or transcripts saved | None. Server output goes to `/dev/null` unless `CLAUDE_VOICE_DEBUG=1`. | `diagnose.sh` |

End-to-end delay from the end of your speech to the first audio was not measured. It was reported as natural, and in practice Claude's model time dominates.

## Problems found and fixed

| Problem | Fix |
|---|---|
| A fresh upstream install fails three ways: Python 3.14, `mcp` 2.x import, and the `pipecat-ai` 0.0.102 `run_tts` signature | Pins plus Python 3.12 |
| ONNX Runtime 1.29–1.32 sends telemetry to Microsoft on every model load, and `disable_telemetry_events()` does not stop it | `onnxruntime<1.29`. Checked with `scripts/check_ort_telemetry.py`. |
| The server returns Google STUN when the browser asks | Patched out. Localhost needs no STUN. |
| Hugging Face hub calls at model load | `HF_HUB_OFFLINE=1` in `voice-up` |
| Duplicate utterances during tool runs | Dedupe patch |
| Server logs include transcripts at DEBUG | Output goes to `/dev/null` by default |

## Not fixed

- RNNoise noise filtering fails to load because `audiolab` needs `av.option`, which was removed in `av` 18 and 19. The browser's own WebRTC noise suppression and echo cancellation still apply.
- Upstream issue #10: cancelling `listen()` with Esc desyncs the IPC until `start()` runs again. Avoid Esc during a voice session and say "goodbye" instead.
- Upstream has had no commits since 2026-02-12. Treat this as a frozen, locally maintained install.
