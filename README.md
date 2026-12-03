# linux-voice-setup

Hands-free voice conversation with Claude Code on Linux, fully local. You speak, Claude works in your normal terminal session, and Claude answers out loud in short sentences. Code stays on screen.

This is the Linux port of `mac-voice-setup`. It uses the [Pipecat MCP server](https://github.com/pipecat-ai/pipecat-mcp-server) 0.0.12, pinned and patched by this repo. Speech recognition is faster-whisper, on an NVIDIA GPU when one is present and on the CPU otherwise. Speech output is Kokoro, and turn detection is Silero VAD plus Smart Turn. Audio runs in a browser tab on `localhost:7860`.

Tested on Nobara 44 with an RTX 3050 Ti. Tested versions are in [`VERSIONS.md`](VERSIONS.md). The candidate comparison in [`docs/comparison.md`](docs/comparison.md) and the trial results in `results/trial-*.md` were recorded on macOS and are kept as the reason for this pick.

## Setup

Requirements: Linux on x86_64, `uv`, Claude Code, `jq`, `curl`, `lsof`, and a browser with microphone permission. On Fedora or Nobara: `sudo dnf install jq curl lsof`. An NVIDIA GPU with a working driver is optional.

```sh
scripts/setup.sh        # install pinned server, apply patches, fetch models
scripts/diagnose.sh     # read-only checks; add --network to confirm zero outbound connections
```

`setup.sh` is safe to rerun. It never touches `~/.claude`. It links `claude-voice`, `voice-up` and `voice-down` into `~/.local/bin`.

Disk use is about 2.5 GB of models, plus 3.3 GB for the server with the CUDA libraries or 1.2 GB without them.

## Speech recognition device

`setup.sh` installs cuBLAS and cuDNN into the server's own environment when `nvidia-smi` sees a GPU. Nothing is installed system-wide. `voice-up` then picks the device at each start.

| Device | Model | Median time per phrase | Phrases with every keyword |
|---|---|---|---|
| NVIDIA GPU (`cuda`, float16) | `large-v3-turbo` | 0.52 s | 20/30 |
| CPU (`cpu`, int8) | `small.en` | 0.94 s | 20/30 |

The numbers come from `scripts/bench/stt_bench.py` on the test machine, with 15 technical phrases in 2 Kokoro voices. The GPU model uses about 2.2 GB of VRAM. The large models take about 5.5 s per phrase on the CPU, which is why the CPU default is `small.en`.

Override the choice for one server start with environment variables:

```sh
CLAUDE_VOICE_STT_DEVICE=cpu voice-up              # force the CPU, for example to keep the GPU free
CLAUDE_VOICE_STT_MODEL=base.en voice-up           # any faster-whisper model; download it first without HF_HUB_OFFLINE
CLAUDE_VOICE_STT_COMPUTE=int8_float16 voice-up    # any CTranslate2 compute type
```

Run `CLAUDE_VOICE_STT_DEVICE=cpu scripts/setup.sh` on a GPU machine to skip the 2 GB of CUDA libraries.

## Daily use

1. In any project, run `claude-voice` instead of `claude`. It starts the voice server and opens Claude Code with the voice config loaded for this session only.
2. Say or type "let's talk".
3. Open `http://localhost:7860` and click Connect. Claude greets you.
4. Talk normally. Interrupt any time by speaking over it.
5. Say "goodbye" to end voice. The Claude session continues in text.
6. Run `voice-down` to free the memory and the GPU.

Don't press Esc while Claude is listening. It desyncs the server (upstream issue #10). If it happens, say "let's talk" again or run `voice-down` and restart.

Set `CLAUDE_VOICE_DEBUG=1` to write a server log to `~/.cache/claude-voice/pipecat.log`. The log contains transcripts, so delete it afterwards.

## Checking it works without a microphone

```sh
voice-up
~/.local/share/uv/tools/pipecat-ai-mcp-server/bin/python -I scripts/smoke_test.py
```

`smoke_test.py` plays both sides of a session. It calls the MCP tools like Claude does, connects over WebRTC like the browser tab does, checks that `speak()` returns audio, and checks that `listen()` transcribes a Kokoro-spoken phrase. Nothing plays on the speakers.

## Privacy and permissions

- Speech recognition and synthesis run on this machine. There is no cloud fallback.
- Both ports listen on loopback only. Google STUN is removed, and `HF_HUB_OFFLINE=1` blocks Hugging Face calls. `diagnose.sh --network` loads a model and checks for outbound connections.
- No audio, transcripts or logs are saved by default.
- The voice MCP server exists only in `claude-voice` sessions.
- `claude-voice` runs with `--permission-mode bypassPermissions`. Claude acts on what it heard without asking, so a misheard command runs unconfirmed. Run `CLAUDE_VOICE_PERMISSION_MODE=default claude-voice` to get prompts back for a session. With `default`, only `mcp__pipecat__start`, `listen`, `speak` and `stop` skip the prompt.

## Undo

```sh
scripts/uninstall.sh --dry-run   # show what would be removed
scripts/uninstall.sh             # remove server, models, caches and command links
```

Your Claude Code settings are never changed.

## Repo layout

| Path | Contents |
|---|---|
| `scripts/` | `setup.sh`, `diagnose.sh`, `uninstall.sh`, `claude-voice`, `voice-up`, `voice-down`, `patch-pipecat.sh`, `voice-common.sh`, `smoke_test.py`, telemetry check, STT benchmark, resource monitor |
| `scripts/hooks/` | Text-to-speech Stop hook, kept as the fallback option (`claude-voice --profile hook`) |
| `configs/` | Per-session MCP and settings files, plus spoken-style prompts |
| `testbed/` | Small fixture project for the live test script |
| `docs/` | Test script, comparison, and notes on discrepancies and dead ends |
| `results/` | STT benchmark JSON for Linux (`faster-whisper-*`), plus the macOS trial records |

## Open issues

- **Not yet tested with a real microphone in a browser.** The smoke test covers the same path with synthetic audio. Run the live script in [`docs/test-script.md`](docs/test-script.md) to close this.
- **Duplicate utterances during tool runs.** Patched and verified in simulation on macOS, not yet retested live.
- **RNNoise unavailable** with `av` 19. The browser's noise suppression and echo cancellation still apply.
- **Screen capture is X11 only upstream and was not tested.** The test machine runs Wayland. The prompt tells Claude not to use those tools.
- **Esc during `listen()`** desyncs the server (upstream #10).
- **Upstream inactive** since 2026-02-12. Upgrading any pinned package can break the setup.
- **Speech during a running task** is answered after the task, not during it.
