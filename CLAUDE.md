# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

Shell and Python scripts that install and run a fully local, hands-free voice loop for Claude Code on Linux (x86_64). It wraps the Pipecat MCP server 0.0.12, pinned and patched. There is no build step and no package to publish.

This is the Linux port of `mac-voice-setup`, developed on Nobara 44 with an NVIDIA GPU. `setup.sh` exits on anything but Linux x86_64. `docs/comparison.md`, `results/trial-*.md` and the non-`faster-whisper` files in `results/stt/` are macOS records.

## Commands

```sh
# Full test suite, as CI runs it (needs pytest; no voice server needed)
PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q
PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -k first_run    # single test by name

# Hook tests only (stdlib unittest, no pytest needed)
python3 -m unittest discover -s scripts/hooks

# Lint shell scripts (only SC2015 info notes in diagnose.sh are expected)
shellcheck scripts/*.sh scripts/claude-voice scripts/voice-up scripts/voice-down \
  scripts/voice-config scripts/voice-mute scripts/voice-status-line scripts/hooks/*.sh

scripts/setup.sh                 # idempotent install: pinned server, patches, models, command links
scripts/diagnose.sh [--network]  # read-only PASS/WARN/FAIL/SKIP checks; exit 0 when no FAIL
scripts/uninstall.sh --dry-run   # preview removal
scripts/voice-config [voices|set KEY VALUE|reset]   # show or change ~/.config/claude-voice/voice.json
scripts/voice-mute [toggle|on|off|status]           # mic mute flag
scripts/voice-tray --self-test   # tray icon state table and Qt binding check
scripts/monitor.sh <label>       # CPU/RSS sampling to results/raw/ (gitignored)

# These run in the Pipecat tool's Python, so setup.sh must have run
scripts/bench/stt_bench.py --engine faster-whisper --device cuda|cpu --model <name> --label <label>   # writes results/stt/<label>.json
voice-up && ~/.local/share/uv/tools/pipecat-ai-mcp-server/bin/python -I scripts/smoke_test.py         # end-to-end, no mic or speakers
```

`smoke_test.py` is the verification for any change to `voice-up`, `voice-down`, `patch-pipecat.sh` or the pins. It drives the MCP tools and a WebRTC session against the running server, and checks the flag files, the interrupt flag, mic mute and `stop()`. Run it once with the default devices, once with `CLAUDE_VOICE_STT_DEVICE=cpu voice-up`, and once with `CLAUDE_VOICE_TTS_DEVICE=cpu voice-up`. When the server runs Kokoro on `cuda`, it also checks that Kokoro did not fall back to the CPU. It covers the browser transport only. Nothing automated covers local audio.

`scripts/test_patch_pipecat.py` runs the patcher against pristine sources from the pinned wheels (`pipecat-ai-mcp-server==0.0.12`, `pipecat-ai==0.0.101`). It downloads them with `pip download`, or reads them from `PIPECAT_WHEEL_DIR`, and skips when neither works. A skip means the patcher was not tested, so CI sets `CLAUDE_VOICE_REQUIRE_WHEELS=1`, which turns the skip into a failure.

`pytest.ini` limits collection to `test_*.py`, because `smoke_test.py` needs a running server. CI is `.github/workflows/test.yml`. It runs on `ubuntu-latest` for pull requests and pushes to `master`, checks every bash script with `bash -n` and `shellcheck --severity=warning`, then runs `python -m pytest -q -rs`. The workflow finds bash scripts by their first line, so a new one needs no entry there. Actions are pinned to commit SHAs.

To try `setup.sh` without touching the real install, run it with `HOME` set to a scratch directory and `UV_CACHE_DIR` and `UV_PYTHON_INSTALL_DIR` pointed at the real ones. Everything the scripts write lives under `HOME`.

## Architecture

### Session-scoped voice config

Nothing is registered globally and `~/.claude` is never edited. `scripts/claude-voice` is the single entry point. It runs `claude` with three per-session inputs:

- `--append-system-prompt`: `configs/prompts/voice-style.md` plus `configs/prompts/<profile>.md`. `__AUDIO_STEP__` in the pipecat prompt is replaced with the browser or local audio instructions.
- `--mcp-config configs/<profile>/mcp.json`, when the file exists.
- `--settings configs/<profile>/settings.json`, when the file exists. `jq` replaces `__REPO__` in every string with the shell-quoted repo path, so hook and status line commands work from any clone location.

The profile defaults to `pipecat` (`--profile` or `CLAUDE_VOICE_PROFILE` overrides it). `hook` and `voicemode` are leftover trial profiles from the macOS comparison. `voicemode` was never set up on Linux. Keep this no-global-registration design when adding anything: a new profile is a directory under `configs/` plus a prompt file.

`claude-voice` defaults to `--permission-mode bypassPermissions`. `CLAUDE_VOICE_PERMISSION_MODE=default` restores prompts, and then `configs/pipecat/settings.json` allows only the four loop tools (`start`, `listen`, `speak`, `stop`).

The pipecat `settings.json` also registers the `voice-pending.sh` PostToolUse hook and `voice-status-line` as the status line, refreshed every second.

### Audio transports

Browser audio is the default. `claude-voice --local` or `CLAUDE_VOICE_TRANSPORT=local` uses the default mic and speakers through PyAudio, and `--browser` forces the browser tab. Plain `claude-voice` reuses the running server's transport.

PyAudio is optional. It has no Linux wheel, so `setup.sh` adds it only when a C compiler finds `portaudio.h`, and falls back to an install without it when the build fails. `voice-up` refuses the local transport with install instructions when PyAudio is missing. `localAudioReady` in `voice-common.sh` is the one check for it.

Local audio has no echo cancellation, so it needs headphones, and the server ignores the mic while Claude speaks. Browser mode allows talking over Claude.

Local audio captures the room mic until the server stops. Each local `claude-voice` session registers its PID in `~/.cache/claude-voice/sessions/`, and an EXIT trap stops the server when the last one exits. An entry counts only while its PID is a running `claude-voice`, so a reused PID cannot keep the mic open, and the trap leaves the server alone if another session has switched it to browser audio. That is why `claude-voice` runs `claude` as a child in local mode and `exec`s it in browser mode. An unreadable transport file counts as local, so the mic still gets stopped.

### Pipecat server lifecycle

`voice-up` starts `pipecat-mcp-server` in the background. The MCP endpoint is streamable HTTP on `localhost:9090`. In browser mode the server spawns a child process that serves audio on `localhost:7860` once Claude calls `start()`. A leftover child from an earlier server keeps 7860 and breaks every new `start()`, so `voice-up` checks that the 7860 listener's parent is the 9090 listener and restarts through `voice-down` otherwise.

Transport and pause length (`CLAUDE_VOICE_STOP_SECS`, default 0.8, range 0.2 to 3) are fixed at server start. `voice-up` records them in `~/.cache/claude-voice/transport` and restarts the server when either variable is set to a different value. A restart drops voice for every Claude session on that server. When the file is missing, `voice-up` reads both values from `/proc/<pid>/environ`. The speech synthesis device is not in that file, because other scripts read its format. `voice-up` reads it from `/proc/<pid>/environ` with `serverTtsDevice`, and restarts the server when `CLAUDE_VOICE_TTS_DEVICE` forces `cuda` or `cpu` and the server runs the other one. The `ttsDevice` voice setting never restarts a running server.

`voice-down` kills by process pattern, PID file and port, then escalates to `kill -9`. It only kills processes running from the tool's virtualenv, so another program on 9090 or 7860, or a process that reused a stale PID, is left alone. The server forces the `spawn` start method, so the audio child's command line is `python -c from multiprocessing.spawn ...`, and the pattern matches that. `voice-status-line` and `voice-tray` treat the PID file the same way: it counts only while `/proc/<pid>/cmdline` names the tool.

`voice-up` also starts `voice-tray` when `setup.sh` linked it, a desktop session is present, and `CLAUDE_VOICE_TRAY` is not `0`.

### State files

State lives outside the repo.

- `~/.cache/claude-voice/` (mode 700) holds the PID file, the optional debug log, `transport`, `sessions/`, `tray.lock`, and the flag files below.
- `~/.config/claude-voice/voice.json` holds the voice settings.
- `~/.local/share/claude-voice/models/` holds the Kokoro files.
- `~/.local/share/uv/tools/pipecat-ai-mcp-server/` is the server's uv tool dir.

The patched server, the hook, the status line, `voice-mute` and the tray icon talk through flag files in `~/.cache/claude-voice/`. They are empty, except `voice-session`, which holds a session ID. None of them holds speech content.

| File | Written by | Meaning |
|---|---|---|
| `pending` | server | Speech is queued and Claude has not called `listen()` yet |
| `voice-session` | `voice-pending.sh` | Session ID that last called `start()` (the one file with content) |
| `active`, `listening`, `speaking` | server | Voice is on, `listen()` is waiting, Claude's voice is playing |
| `muted` | `voice-mute`, `voice-tray` | Server replaces mic audio with silence |
| `tts-cpu-fallback` | server | Kokoro asked for CUDA and runs on the CPU |

`voice-down` removes all of them except `muted` and `sessions/`. Mute persists across restarts on purpose. `voice-up` also deletes a leftover `tts-cpu-fallback`, and the patched server removes it when Kokoro loads on the device it asked for.

### Mid-task interrupt and privacy mode

`scripts/hooks/voice-pending.sh` runs after every tool call. When `pending` exists it returns `additionalContext` telling Claude to call `listen()` now. Speech reaches Claude after its next tool call, and a single long tool call still runs to the end.

The flag is shared by every session on the server, so the hook stays silent for subagents (`agent_id` set), for sessions other than the one in `voice-session`, and right after `listen()` itself. `voice-up` deletes a leftover `pending` when it starts a server, and the patched `start()` clears it too. `claude-voice` does not touch it when it joins a running server, because the flag may belong to another session.

Privacy mode is prompt-driven (`configs/prompts/pipecat.md`): Claude calls `stop()` and waits for a typed "resume". The stop patch drops unheard speech and clears `pending`, so nothing replays afterwards. The server enforces the mic-off part: after `stop()`, the patched `listen()` and `speak()` return without restarting the pipeline, and only a new `start()` turns voice back on.

### Mute, status line and tray

`voice-mute` creates or removes `muted`. There is no global hotkey: the user binds `voice-mute` to a key in the desktop's shortcut settings, and without a terminal the command reports through `notify-send`. Do not bind F5 by default. It is the reload key in browsers.

`voice-status-line` and `voice-tray` show the same states in the same order: off, voice not started, speaking, muted, listening, working. The order is written twice, in the shell script and in `voiceState()` in `voice-tray`, and the two must stay in step. `voice-tray` is a single-file Qt app for the system `python3` with PySide6 or PyQt6. It is read-only apart from the mute toggle. `--self-test` runs its state table and `--print-state` prints the current state for `diagnose.sh`. `setup.sh` links it only when `--self-test` passes.

### Speech recognition and synthesis devices

`scripts/voice-common.sh` is sourced by `setup.sh`, `voice-up`, `voice-config` and `diagnose.sh`. It holds the shared paths, the default faster-whisper model per device, and the device choice. `setup.sh` adds the NVIDIA wheels to the tool environment when `nvidia-smi` works: cuBLAS and cuDNN for Whisper, plus the CUDA runtime, cuRAND and cuFFT, pinned, only when Kokoro may use the GPU. `voice-up` then resolves `cuda` or `cpu`, puts the wheel directories on `LD_LIBRARY_PATH`, and exports `CLAUDE_VOICE_STT_DEVICE`, `CLAUDE_VOICE_STT_MODEL` and `CLAUDE_VOICE_STT_COMPUTE`. The patched server reads those three. `scripts/bench/stt_bench.py` repeats the tool path in Python and looks up only the cuBLAS and cuDNN dirs, which are all that faster-whisper needs. `uninstall.sh` lists the Hugging Face repos behind the two default model names.

The model comes from `sttModelFor`: `CLAUDE_VOICE_STT_MODEL` first, then the `sttModel` voice setting, then the device default. `voice-up` falls back to the default when a model from the voice settings is not downloaded, because the server runs offline.

Kokoro has its own device. `ttsDevice` in `voice-common.sh` takes `CLAUDE_VOICE_TTS_DEVICE` (`cuda` or `cpu`) first, then the `ttsDevice` voice setting, then `auto`. `auto` gives `cuda` only when `ttsGpuRuntime` finds the ONNX Runtime CUDA provider and its NVIDIA lib dirs, `nvidia-smi` works, and GPU 0 has `ttsVramMiB` (1300) free, plus `sttVramMiB` (2100) when speech recognition is on `cuda`. Both values come from live measurements on the RTX 3050 Ti, recorded in `docs/notes.md`. `sttVramMiB` is for the default model, `large-v3-turbo` float16, so another `sttModel` may need `ttsDevice` set explicitly. `voice-up` also exports `CUDA_DEVICE_ORDER=PCI_BUS_ID`, so CUDA device 0 is the GPU 0 that `nvidia-smi -i 0` measured. `voice-up` exports the resolved `CLAUDE_VOICE_TTS_DEVICE`, and puts the NVIDIA wheel dirs (`cudaLibPath` globs `nvidia/*/lib`) on `LD_LIBRARY_PATH` when either device is `cuda`. Without the full set, ONNX Runtime falls back to the CPU without an error. The patched server treats an unset or invalid value as `cpu`. `ttsDevice` applies at the next server start, like `sttModel`. `setup.sh` reads `ttsDeviceSetting` too, and installs ONNX Runtime GPU unless it says `cpu`.

The linked commands in `~/.local/bin` are symlinks, so scripts that need a sibling file resolve their own path with `readlink -f`.

### Voice settings

`scripts/voice-config` edits `voice.json` with five keys: `voice`, `speed`, `noiseSuppression`, `sttModel` and `ttsDevice`. The patched server reads the first three on every `start()` and falls back to the default for any bad value, so a typo never blocks voice. Their defaults are duplicated in `voice-config` and in the `voiceConfigCode` block of `patch-pipecat.sh`, and they must match. `sttModel` and `ttsDevice` are different: `voice-up` reads them, so they apply at the next server start, and `test_server_defaults_match_voice_config` skips them.

`noiseSuppression` is off by default. RNNoise loads with `av<17`, but live speech was misheard and cut short with it on in the macOS version.

### Pins and patches

Upstream is inactive, and its dependency floors are uncapped, so a fresh resolve breaks. The pins live in three places that must stay in sync: the `pins` array in `scripts/setup.sh`, the version checks in `scripts/diagnose.sh`, and the table in `VERSIONS.md`. `setup.sh` also checks installed versions to decide whether to reinstall. GPU installs replace `onnxruntime<1.29` with `onnxruntime-gpu==1.26.0`, the last CUDA 12 build, and pass `--excludes onnxruntime` to `uv`, because the two packages write the same files. Exactly one of them must be installed, and `setup.sh` and `diagnose.sh` check that. The `uv` script header of `scripts/hooks/kokoro_say.py` repeats the `onnxruntime<1.29` pin. `scripts/test_patch_pipecat.py` repeats the server and `pipecat-ai` versions in `wheelPins`.

`scripts/patch-pipecat.sh` edits four installed site-packages files by exact string replacement: `pipecat/runner/run.py`, and `agent.py`, `agent_ipc.py` and `processors/kokoro_tts.py` in `pipecat_mcp_server`. Its header lists the patches. The `patches` list in the embedded Python is ordered, and each entry applies to the result of the previous one, so several entries use an earlier patch's output as their anchor. Reordering or rewording one can break the ones after it. A later patch may add lines before or after an earlier patch's text, but it must never change that text, or the earlier patch stops being recognized.

The first three patches (STUN, dedupe, STT settings) keep the exact text of the first Linux release, so an install patched by that release upgrades in place. `test_patch_pipecat.py` checks this.

The patcher checks every target before writing any file, so a version change never leaves a half-patched install. Each patch is idempotent and fails loudly when the expected upstream code is missing. A whole-block patch carries a marker (the block's first line), which lets a rerun replace an older version of the block in place. Every patch comment starts with `linux-voice-setup patch:`, and `diagnose.sh` greps for those markers. Changing a marker's wording means updating `diagnose.sh` too.

`uv tool install --reinstall` wipes the patches, so `setup.sh` always reruns the patch script. After changing a patch, run the pytest suite and the smoke test. A running server keeps the old code until it restarts. `voice-up` compares the server's start time with the patched files and restarts a server that is older.

### Privacy invariants

`diagnose.sh` enforces these, and changes must preserve them: both ports bind to loopback only, there are no outbound connections (STUN patch, `HF_HUB_OFFLINE=1`, and ONNX Runtime below 1.29, a pin carried over from macOS; `--network` checks the CPU provider, plus the CUDA provider when Kokoro runs on it and no voice server is running), and no audio or transcripts persist by default. Server output goes to `/dev/null` unless `CLAUDE_VOICE_DEBUG=1`. Flag files stay empty (`voice-session` holds only a session ID), queued speech stays in server memory, and `~/.cache/claude-voice` is mode 700. In local mode the mic must stop when the last session exits.

### TTS Stop hook (fallback path)

The rest of `scripts/hooks/` is an alternative to the Pipecat loop, used by the `hook` profile. `speak.sh stop` reads Stop-hook JSON, pipes `last_assistant_message` through `voice_text.py` (stdlib only, turns Markdown into at most three speakable sentences), and launches `kokoro_say.py` detached in its own process group. `kokoro_say.py` plays through the first of `pw-play`, `paplay`, `aplay` or `ffplay`, and falls back to `espeak-ng` or `spd-say` when Kokoro fails. `speak.sh hush` kills that group. Every hook here must return immediately and never fail.

### Evidence and fixtures

`testbed/` is a fixture project with hard-to-transcribe identifiers, driven by the live script in `docs/test-script.md` (tests L1 to L9). `results/` and `docs/comparison.md` record trial outcomes, and `docs/notes.md` lists upstream doc discrepancies and dead ends, with a Linux port section and a Mac feature port section at the end. Read `docs/notes.md` before retrying a shorter dedupe window, global MCP registration, a large Whisper model on the CPU, or a local audio test through virtual devices. These are records of past runs, so do not edit them to match new code. Add a dated section instead.

## Conventions

- Shell and Python variables use camelCase (`repoDir`, `toolPython`, `detailsSuffix`). Names injected into Pipecat by a patch take an `lvs` or `Lvs` prefix (`lvsVoiceConfig`, `LvsMicMute`).
- Every script opens with a comment header stating its purpose and usage, and prefixes its messages with its own name (`voice-up: ...`).
- Scripts are safe to rerun. Check state before changing it.
- A new user command needs a symlink entry in `setup.sh`, a link check in `diagnose.sh`, and a removal entry in `uninstall.sh`.
