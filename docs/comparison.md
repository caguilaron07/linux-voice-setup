# Comparison and recommendation

## Recommendation

Use the **Pipecat MCP server, pinned and patched as this repo installs it**. It is the only candidate that met the hard requirements: hands-free (no button), local speech, normal permission prompts, and real barge-in. It passed 8 of 9 live tests, plus a partial on L6. The cost is maintenance. Upstream has been inactive since February 2026, so this repo freezes known-good versions and carries two small patches.

## Results

Live tests come from `docs/test-script.md`. Full evidence is in `results/trial-*.md`.

| | VoiceMode 9.2.1 | Banshee 0.18.0 | Handy 0.10.2 + TTS hook | **Pipecat MCP 0.0.12** |
|---|---|---|---|---|
| Hands-free | Yes | Yes (`ask_user`) | **No** (push-to-talk) | **Yes** |
| L1–L4 context and transcription | Pass | Pass | not run | Pass |
| L5 talk over the reply | **Fail** (mic closed during TTS) | **Fail** (hotkey only, inert) | n/a | **Pass** |
| L6 speak during a tool run | **Fail** (lost) | **Fail** (lost) | n/a | Partial (queued, answered after; duplicates fixed) |
| L7 permission prompt | Pass | Pass | n/a | Pass |
| L8 failure and recovery | Pass (clean error, no fallback) | **Fail** (daemon hung) | n/a | Pass (reconnects) |
| STT engine | whisper.cpp large-v3-turbo | Parakeet 0.6B | Parakeet V3 | MLX Whisper large-v3-turbo |
| STT benchmark, keyword recall and median time | 93%, 0.50 s | 87%, 0.11 s (parakeet-mlx) | same model family | 93%, 0.37 s |
| Time to first audio | about 0.8 s (Kokoro-FastAPI) | not logged | 1.2–1.7 s cold (Kokoro ONNX) | not measured; model stays loaded |
| RAM while in use | 3.2 GB (two services) | 1.1 GB | under 0.3 GB plus Handy | 3.0 GB |
| Background services | 2 LaunchAgents | login daemon and tray | menu bar app | none; started per session |
| Network exposure as shipped | both services on `0.0.0.0` | Unix socket | none | loopback only |
| Cloud fallback or telemetry as shipped | OpenAI fallback if a key is set | none found | update checks | ONNX Runtime telemetry and Google STUN (both removed here) |
| Saves audio or text as shipped | transcript log, cannot be turned off | 7 days of audio plus history | last 5 recordings | none; DEBUG log to stderr |
| Install friction | Kokoro launchd build failed once | unsigned; mic grant impossible | notarized, easy | 3 pins and 2 patches |
| Upstream activity | very active | very active (one maintainer) | very active | **inactive since Feb 2026** |
| Audio path | terminal | terminal | terminal | browser tab |

## Trade-offs of the pick

- **Browser tab.** Audio runs through `localhost:7860`, so you open one tab per voice session. Echo cancellation and noise suppression come from the browser, and they work well with laptop speakers.
- **Frozen dependencies.** Upgrading any pinned package can break it. `scripts/diagnose.sh` catches the known failure modes.
- **Speech during a task waits.** Claude reads what you said at its next `listen()`, after the current task. You cannot stop a running tool by voice. Press Esc in the terminal for that, but not during `listen()`, which triggers upstream issue #10.
- **Memory.** About 3 GB while a voice session is active and nothing when it isn't (`voice-down`).

## If your priorities shift

| Priority | Pick |
|---|---|
| Lowest maintenance, actively updated, terminal only, and you can live without barge-in | **VoiceMode**, hardened as in `results/trial-a-voicemode.md`. Bind to localhost, use local URLs only, and disable the LaunchAgents. Accept its transcript log. |
| A button is fine, and the best interruption and dictation-while-working matter most | **Handy plus the TTS hook in `scripts/hooks/`.** Lightest on memory and fully local. Speech stops when you send a prompt. |
| Fastest and cleanest speech recognition on technical terms, once a signed build exists | **Banshee.** Retest when its microphone permission works from the login daemon. |
| A separate voice app with true barge-in, no terminal needed | **OpenLive** (not trialed). It drives its own Claude session over ACP, not your terminal session. |
| Phone or remote voice, multiple users, telephony | LiveKit. This is overkill for one developer on one Mac: it has no Claude Code integration, so you would build and maintain a wrapper. |
