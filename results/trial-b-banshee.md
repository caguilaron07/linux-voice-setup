# Trial B: Banshee 0.18.0

Run on 2026-12-03, 12:47–13:05 CT, with the built-in MacBook mic and speakers, in Ghostty, using Claude Code 2.1.335 (Opus, high effort).

Setup:
- `brew install --cask yamanahlawat/banshee/banshee`. The app is unsigned, and the quarantine flag was cleared with the user's approval.
- `banshee setup` downloads 1.1 GB of models: Parakeet unified 0.6B for speech recognition, Silero VAD, and Pocket TTS.
- `keep_audio = "off"` and `save_history = false` (upstream defaults are 7 days of audio and history on).
- The MCP server and Stop hook are loaded only by `claude-voice --profile banshee`, through `--mcp-config` and `--settings`. `banshee connect claude` was not used, because it registers both globally.
- Allow rules `mcp__banshee__ask_user` and `mcp__banshee__speak_status` exist only in that session.
- The hands-free loop ends every turn with `ask_user`.

## Blocking setup problem

The login daemon started by `banshee start` records pure silence. The log says "Only detected speech in 0.00% of the audio", and a loopback test with `say` confirmed it. macOS never shows Banshee a microphone prompt, and Banshee never appears in Privacy & Security > Microphone, even after opening the window app and running `tccutil reset`. `banshee status` still reports the microphone as fine.

Running `banshee serve` from a Ghostty tab works, because it inherits Ghostty's microphone grant. In that mode Accessibility belongs to Ghostty, so the Right Option key did not work.

## Live script

Scored from the Claude session transcript. L5, L6 and the L8 hang come from the user.

| ID | Result | Evidence |
|---|---|---|
| L1 project | Pass | A correct short summary. |
| L2 explain | Pass | A correct short explanation with no code read aloud. |
| L3 follow-up | Pass | "It throws an error saying parse duration, empty input." |
| L4 tricky path | Pass | Heard `open source slash net slash use webrtc session dot ts … on ice candidate`. This was a cleaner transcript than whisper.cpp produced. |
| L5 interrupt | Fail | Barge-in needs the Right Option key, which was inert in the workaround mode. Upstream's design stops speech with the key. There is no voice barge-in. |
| L6 speak during tool run | Fail | The mic is closed outside `ask_user`, and push-to-talk was inert. The misheard "log task" became a clarifying question, which was handled well. |
| L7 permission-gated edit | Pass | Claude announced the edit in `speak_status`, then the Edit went through the normal prompt. |
| L8 service killed | Fail | After `banshee stop`, tool calls returned `No such file or directory (os error 2)` with no fallback, which is good. The daemon then hung after logging "Shutting down." The tray UI froze and it needed SIGTERM. Recovery was not completed. |
| L9 back to text | Not run | |

Other observations:
- One `ask_user` call ran for over 120 s, and Claude Code moved it to a background task.
- `ask_user` waits through pauses. Its "smart turn" check waited about 5 s on an unfinished sentence instead of cutting it off.

## Measurements

| Metric | Value | Source |
|---|---|---|
| Transcription | 1.8–4.8 s clips transcribed in 0.05–0.06 s | daemon log |
| End-of-turn wait | 2.5 s of silence plus a smart-turn check, up to 5 s on unfinished sentences | daemon log |
| Memory | daemon 1.07 GB RSS, tray and app about 185 MB | `scripts/monitor.sh` |
| CPU | daemon peak 138% during transcription, mean 4% | `scripts/monitor.sh` |
| Disk | 1.1 GB of models in `~/.banshee` | `du` |
| Outbound connections | none | `scripts/monitor.sh` |
| Listening sockets | none. It uses a Unix socket at `~/.banshee/banshee.sock`. | `lsof`, log |
| Audio or history saved | none with the settings above | `find ~/.banshee` |

## Verdict

The design and the speech recognition are the best seen so far: fast, clean on technical words, fully local, and a well-documented scoping of the Claude integration. The project is not usable on this Mac today. Its microphone permission problem forces a terminal workaround that loses the hotkey, and its daemon hung on stop. Re-test when a signed build is available.
