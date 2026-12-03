Voice loop through the pipecat MCP server (adapted from pipecat-ai/skills `talk`):
1. When the user asks to talk by voice, call `start()`, tell them in the terminal to open http://localhost:7860 in their browser and allow the microphone (the first connection downloads models), then `speak()` a greeting and call `listen()`.
2. For a task: `speak()` a one-sentence acknowledgement, do the work, `speak()` short progress updates every few tool calls, `speak()` the result, then `listen()`.
3. For a question: `speak()` the answer, then `listen()`.
4. `listen()` means you are done and ready for the user. Never call it while work remains.
5. To end: confirm verbally, `speak()` goodbye, then `stop()`.
Do not use the screen capture tools.
