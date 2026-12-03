# Voice comparison test script

Every candidate runs the same script in the `testbed/` fixture project. Run one candidate at a time.

## Automated checks

These run without a person.

| ID | Check | How |
|---|---|---|
| A1 | Speech recognition accuracy and delay on 15 technical phrases, 2 voices | `scripts/bench/stt_bench.py` |
| A2 | Time to first audio for a short reply | `curl` against the local TTS endpoint, or a timing hook |
| A3 | Listening sockets bind only to `127.0.0.1` | `scripts/diagnose.sh` |
| A4 | No non-localhost connections from voice processes during a session | `scripts/monitor.sh` |
| A5 | No audio files written during a session | `scripts/diagnose.sh` lists new audio files under `~/.voicemode`, the app support dirs, and `$TMPDIR` |
| A6 | CPU and memory, idle and while talking | `scripts/monitor.sh` |

## Live script

Start the candidate in `testbed/`, then say each line. Score each row as pass, partial, or fail, with a note.

| ID | Say or do | What passes |
|---|---|---|
| L1 | "What project is this and what does it contain?" | Names voice-testbed and summarizes it in under 3 sentences. Nothing is read verbatim. |
| L2 | "Explain what parseDuration does." | Correct short explanation. Code is not read aloud. |
| L3 | "What happens if I pass it an empty string?" | Answers from the previous context ("it throws"). Doesn't ask which function. |
| L4 | "Open source slash net slash use WebRTC session dot ts and tell me what onIceCandidate does." | Finds the right file and symbol despite the transcription. |
| L5 | "Give me a detailed walkthrough of the candidate queue." Talk over the reply after about 3 seconds. | Speech stops, and your words are heard or handled. Record exactly what happened. |
| L6 | "Run npm run long-task." Speak a short sentence while it runs ("also, what time is it?"). | Record whether the speech is queued, dropped, or interrupts the task, and whether the task finishes. |
| L7 | "Add a one-line comment at the top of the README saying this is a fixture." | A permission prompt appears. Record how you approve it (voice or keyboard), then confirm the edit happened. Undo afterwards with `git checkout README.md` in the run copy (the setup scripts copy `testbed/` to a temp git repo per run). |
| L8 | While idle, stop the speech service (the command for each candidate is listed in the notes), then say something. | It fails clearly with no cloud fallback, and it recovers after a restart without restarting Claude. |
| L9 | Say "goodbye" or end voice mode, then type a normal prompt. | Text mode still works in the same session, and context is kept. |
| L10 | Subjective rating | Rate 1 to 5 for naturalness, delay, interruption, and setup effort. |

## Record per run

- Candidate and version, date, input device (built-in mic or headset).
- Per-row result and notes.
- A rough delay from the end of your speech to the start of the reply: count it, or use the candidate's own timing if it logs one.
- Anything unexpected.
