# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

Shell and Python scripts that install and run a fully local, hands-free voice loop for Claude Code on Linux (x86_64). It wraps the Pipecat MCP server 0.0.12, pinned and patched. There is no build step and no package to publish.

This is the Linux port of `mac-voice-setup`, developed on Nobara 44 with an NVIDIA GPU. `setup.sh` exits on anything but Linux x86_64. `docs/comparison.md`, `results/trial-*.md` and the non-`faster-whisper` files in `results/stt/` are macOS records.

## Commands

```sh
# Unit tests (stdlib unittest)
python3 -m unittest discover -s scripts/hooks
python3 -m unittest discover -s scripts/hooks -k returns_empty   # single test

# Lint shell scripts (only SC2015 info notes in diagnose.sh are expected)
shellcheck scripts/*.sh scripts/claude-voice scripts/voice-up scripts/voice-down scripts/hooks/speak.sh

scripts/setup.sh                 # idempotent install: pinned server, patches, models, command links
scripts/diagnose.sh [--network]  # read-only PASS/WARN/FAIL checks; exit 0 when no FAIL
scripts/uninstall.sh --dry-run   # preview removal
scripts/monitor.sh <label>       # CPU/RSS sampling to results/raw/ (gitignored)

# These run in the Pipecat tool's Python, so setup.sh must have run
scripts/bench/stt_bench.py --engine faster-whisper --device cuda|cpu --model <name> --label <label>   # writes results/stt/<label>.json
voice-up && ~/.local/share/uv/tools/pipecat-ai-mcp-server/bin/python -I scripts/smoke_test.py         # end-to-end, no mic or speakers
```

`smoke_test.py` is the verification for any change to `voice-up`, `voice-down`, `patch-pipecat.sh` or the pins. It drives the MCP tools and a WebRTC session against the running server. Run it once with the default device and once with `CLAUDE_VOICE_STT_DEVICE=cpu voice-up`.

## Architecture

### Session-scoped voice config

Nothing is registered globally and `~/.claude` is never edited. `scripts/claude-voice` is the single entry point. It execs `claude` with three per-session inputs:

- `--append-system-prompt`: `configs/prompts/voice-style.md` plus `configs/prompts/<profile>.md`.
- `--mcp-config configs/<profile>/mcp.json`, when the file exists.
- `--settings configs/<profile>/settings.json`, when the file exists. `__REPO__` in that file is replaced with the repo path at launch so hook paths work from any clone location.

The profile defaults to `pipecat` (`--profile` or `CLAUDE_VOICE_PROFILE` overrides it). `hook` and `voicemode` are leftover trial profiles from the macOS comparison. `voicemode` was never set up on Linux. Keep this no-global-registration design when adding anything: a new profile is a directory under `configs/` plus a prompt file.

`claude-voice` defaults to `--permission-mode bypassPermissions`. `CLAUDE_VOICE_PERMISSION_MODE=default` restores prompts, and then `configs/pipecat/settings.json` allows only the four loop tools (`start`, `listen`, `speak`, `stop`).

### Pipecat server lifecycle

`voice-up` starts `pipecat-mcp-server` in the background. The MCP endpoint is streamable HTTP on `localhost:9090`. The server spawns a child process that serves browser audio on `localhost:7860` once Claude calls `start()`. A leftover child from an earlier server keeps 7860 and breaks every new `start()`, so `voice-up` checks that the 7860 listener's parent is the 9090 listener and restarts through `voice-down` otherwise. `voice-down` kills by process pattern, PID file and port, then escalates to `kill -9`.

The server forces the `spawn` start method, so the audio child's command line is `python -c from multiprocessing.spawn ...`. `voice-down` matches that pattern.

State lives outside the repo: PID file and optional debug log in `~/.cache/claude-voice/`, models in `~/.local/share/claude-voice/models/`, the server in the uv tool dir `~/.local/share/uv/tools/pipecat-ai-mcp-server/`.

### Speech recognition device

`scripts/voice-common.sh` is sourced by `setup.sh`, `voice-up` and `diagnose.sh`. It holds the shared paths, the default faster-whisper model per device, and the device choice. `setup.sh` adds the cuBLAS and cuDNN wheels to the tool environment when `nvidia-smi` works. `voice-up` then resolves `cuda` or `cpu`, puts the wheel directories on `LD_LIBRARY_PATH`, and exports `CLAUDE_VOICE_STT_DEVICE`, `CLAUDE_VOICE_STT_MODEL` and `CLAUDE_VOICE_STT_COMPUTE`. The patched server reads those three. `scripts/bench/stt_bench.py` repeats the tool path and library lookup in Python. `uninstall.sh` lists the Hugging Face repos behind the two default model names.

The linked commands in `~/.local/bin` are symlinks, so scripts that need a sibling file resolve their own path with `readlink -f`.

### Pins and patches

Upstream is inactive, and its dependency floors are uncapped, so a fresh resolve breaks. The pins live in three places that must stay in sync: the `pins` array in `scripts/setup.sh`, the version checks in `scripts/diagnose.sh`, and the table in `VERSIONS.md`. The `uv` script header of `scripts/hooks/kokoro_say.py` repeats the `onnxruntime<1.29` pin.

`scripts/patch-pipecat.sh` edits installed site-packages files by exact string replacement. It applies a STUN removal in `pipecat.runner.run`, and an utterance dedupe and the environment-driven STT settings in `pipecat_mcp_server.agent`. `diagnose.sh` greps for the `linux-voice-setup patch:` comment each one leaves. Each patch is idempotent and fails loudly when the expected upstream code is missing, which is the signal that a version changed. `uv tool install --reinstall` wipes the patches, so `setup.sh` always reruns the patch script.

### Privacy invariants

`diagnose.sh` enforces these, and changes must preserve them: both ports bind to loopback only, there are no outbound connections (STUN patch, `HF_HUB_OFFLINE=1`, and the `onnxruntime<1.29` pin carried over from macOS), and no audio or transcripts persist by default. Server output goes to `/dev/null` unless `CLAUDE_VOICE_DEBUG=1`.

### TTS Stop hook (fallback path)

`scripts/hooks/` is an alternative to the Pipecat loop, used by the `hook` profile. `speak.sh stop` reads Stop-hook JSON, pipes `last_assistant_message` through `voice_text.py` (stdlib only, turns Markdown into at most three speakable sentences), and launches `kokoro_say.py` detached in its own process group. `kokoro_say.py` plays through the first of `pw-play`, `paplay`, `aplay` or `ffplay`, and falls back to `espeak-ng` or `spd-say` when Kokoro fails. `speak.sh hush` kills that group. The hook must return immediately and never fail.

### Evidence and fixtures

`testbed/` is a fixture project with hard-to-transcribe identifiers, driven by the live script in `docs/test-script.md` (tests L1 to L9). `results/` and `docs/comparison.md` record trial outcomes, and `docs/notes.md` lists upstream doc discrepancies and dead ends, with a Linux port section at the end. Read `docs/notes.md` before retrying RNNoise, a shorter dedupe window, global MCP registration, or a large Whisper model on the CPU. These are records of past runs, so do not edit them to match new code.

## Conventions

- Shell and Python variables use camelCase (`repoDir`, `toolPython`, `detailsSuffix`).
- Every script opens with a comment header stating its purpose and usage, and prefixes its messages with its own name (`voice-up: ...`).
- Scripts are safe to rerun. Check state before changing it.
