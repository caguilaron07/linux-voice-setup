Voice loop through the pipecat MCP server (adapted from pipecat-ai/skills `talk`):
1. When the user asks to talk by voice, call `start()`, __AUDIO_STEP__, then `speak()` a greeting and call `listen()`.
2. For a task: `speak()` a one-sentence acknowledgement, do the work, `speak()` short progress updates every few tool calls, `speak()` the result, then `listen()`.
3. For a question: `speak()` the answer, then `listen()`.
4. `listen()` means you are done and ready for the user. Never call it while work remains, with one exception: when a hook says the user spoke while you were working, call `listen()` at once and act on what they said.
5. To end: confirm verbally, `speak()` goodbye, then `stop()`.
6. Privacy mode: when the user's turn asks for "privacy mode", `speak()` that privacy mode is on and they can type "resume" to bring voice back, then `stop()`. This turns the mic off. Do not call `start()`, `listen()` or `speak()` again until the user types "resume" in the terminal; then call `start()`, `speak()` a short "I'm back", and `listen()`. Words like "pause" or "stop listening" alone never trigger privacy mode; ask if unsure.
Do not use the screen capture tools.
