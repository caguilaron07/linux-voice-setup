# Notes: what was tried, what the docs got wrong, and why

## Process

1. Inspected the machine without changing it. Found `voiceEnabled: true`, no voice MCP servers or plugins, and the global `permissions.defaultMode` set to `bypassPermissions`.
2. Researched each candidate from upstream source, not only READMEs, using four parallel research passes. Each claim was marked source-verified, docs only, or unclear.
3. Tested candidates one at a time. Between trials, services were stopped, MCP registrations removed, and LaunchAgents disabled. Every config edit was preceded by a timestamped backup in `~/.claude/backups/voice-setup-20261203-120449/`.
4. Ran the same live script for each candidate in a disposable git copy of `testbed/`. Automated checks ran alongside: STT benchmark, socket bind check, outbound connection monitor, audio file search, and CPU/RSS sampling.

## Design decisions

- **No global registration.** Banshee's `connect` and VoiceMode's README both register MCP servers and hooks globally. Banshee's global Stop hook would push a "speak your status" turn into every Claude session, including text ones. This repo loads the voice MCP server, hooks and allow rules only in `claude-voice` sessions, through `--mcp-config` and `--settings`. Normal sessions are unaffected.
- **Permission mode.** Trials ran with `--permission-mode default` (observed working in L7). After testing, `claude-voice` was switched to `bypassPermissions` at your request. `CLAUDE_VOICE_PERMISSION_MODE=default` restores prompts. In `default` mode only the four loop tools are allowed. Bash, Edit, Write and the Pipecat screen-capture tools all prompt. The README examples that allow `Bash`, `Edit`, `Write` and `mcp__pipecat__*` were not copied.
- **Spoken style.** `configs/prompts/voice-style.md` is appended to the system prompt. It asks for one to three sentences, no code, diffs, paths or URLs read aloud, and confirmation when a heard identifier doesn't exist.

## Discrepancies found

| Source said | Reality |
|---|---|
| Pipecat README: install `pipecat-mcp-server` | The PyPI name is `pipecat-ai-mcp-server`. The executable is `pipecat-mcp-server`. |
| Pipecat README: `/talk`; skills repo: `/pipecat-mcp-server:talk` | Two names for the same skill. This repo uses a system prompt instead. |
| Pipecat `server.py` docstring: stdio | It is streamable HTTP on `localhost:9090`. |
| Pipecat README: Faster Whisper | MLX Whisper on macOS. Faster Whisper is used elsewhere. |
| Pipecat dependency floors | They are uncapped, so a fresh install resolves to versions that break it. |
| VoiceMode docs: services bind to localhost | The start scripts use `--host 0.0.0.0`. |
| VoiceMode docs: `VOICEMODE_PREFER_LOCAL`, `VOICEMODE_CONVERSATION_LOG`, `VOICEMODE_SAVE_RECORDINGS` | Routing ignores PREFER_LOCAL, and the source never reads the other two. |
| VoiceMode: `VOICEMODE_SERVICE_AUTO_ENABLE=false` | The plists are still written with RunAtLoad and would load at login. |
| VoiceMode docs: two marketplace names (`voicemode@voicemode`, `voicemode@mbailey`) and four different `claude mcp add` strings | Not reconciled upstream. |
| Banshee `status`: "microphone ✓" | The login daemon recorded pure silence. The microphone grant was never requested. |
| Banshee defaults | `keep_audio = 7d` and `save_history = true`, which contradicts the "nothing leaves the machine" framing. It stays local but is retained. |
| ONNX Runtime `disable_telemetry_events()` | Does not stop the outbound connection in 1.29–1.32 on macOS. |
| Claude Code docs: `voiceEnabled` | Documented as the "older single-key form" of `voice.enabled`. Your settings use the old form. |

## Dead ends

- **VoiceMode Kokoro under launchd.** The first start failed while building `text2num` with `httpx.ConnectError: [Errno 9] Bad file descriptor`. It looped under KeepAlive. A manual `uv pip install -e .` worked. The root cause was not found.
- **Banshee microphone.** `tccutil reset`, opening the window app, and toggling permissions all failed. Running `banshee serve` from a Ghostty tab worked, using Ghostty's grant, but that lost the hotkey. The daemon later hung on `stop`.
- **RNNoise in Pipecat.** It needs `av.option`, which is gone in `av` 18 and 19. Pinning `av<19` did not help, and it was reverted.
- **First dedupe patch (5 s window).** Duplicates arrived further apart than 5 s. It was replaced with an already-queued-or-15-s rule.

## Linux port (2026-12-03)

Everything above this section was recorded on macOS for `mac-voice-setup`. This section records what changed for Linux.

- **Speech recognition engine.** The server uses MLX Whisper only on macOS. On Linux it uses faster-whisper with `Systran/faster-distil-whisper-large-v3` and `device="auto"`.
- **`device="auto"` selects CUDA without its libraries.** CTranslate2 reports one CUDA device on this machine, so `auto` picks the GPU. The server's dependencies do not include cuBLAS or cuDNN, and the system has neither `libcublas.so.12` nor `libcudnn.so.9`. A run without them was not tried. `setup.sh` adds the `nvidia-cublas-cu12` and `nvidia-cudnn-cu12` wheels and `voice-up` puts them on `LD_LIBRARY_PATH`. A third patch makes the server read the model, device and compute type from the environment.
- **Model choice.** `large-v3-turbo` beat the upstream default on the GPU at the same speed (20/30 against 16/30 phrases). Both large models take about 5.5 s per phrase on the CPU with int8, so the CPU default is `small.en` at 0.94 s. The table is in `VERSIONS.md`.
- **faster-whisper cannot decode files here.** faster-whisper 1.1.1 calls `av.open(metadata_errors=...)`, which `av` 19 rejects. The live pipeline passes arrays and is unaffected. The benchmark passes arrays for the same reason.
- **The dedupe and STUN patches apply unchanged.** `pipecat-ai` 0.0.101 and the server are the same versions as on macOS.
- **The child process still uses `spawn`.** The server forces it, so the `voice-down` process pattern for the audio child is the same as on macOS.
- **ONNX Runtime telemetry.** The `onnxruntime<1.29` pin was needed on macOS. On Linux, 1.28.0 opened no outbound connection on model load (`diagnose.sh --network`). 1.29+ was not tested on Linux, so the pin stays.
- **Banshee profile removed.** Banshee is a macOS app. VoiceMode and Handy were not trialed on Linux.
- **macOS commands replaced.** `shasum` became `sha256sum`, `afplay` became the first of `pw-play`, `paplay`, `aplay` or `ffplay`, and `say` became `espeak-ng` or `spd-say`. The benchmark synthesizes its input with Kokoro where it used `say`.

## Mac feature port (2026-12-03)

This section records what changed when the features added to `mac-voice-setup` after the fork were ported.

- **RNNoise loads on Linux with `av<17`.** The pin resolves to `av` 16.1.0 with the same `aiortc` 1.17.2 and `faster-whisper` 1.1.1 as before. With `noiseSuppression` on, the filter starts and the smoke test passes on Kokoro speech, on the GPU. Live speech was not tested. The RNNoise entry above predates this pin.
- **PyAudio has no Linux wheel.** It builds from source and needs `portaudio.h` and a C compiler, so `setup.sh` adds it only when both are present. The base install never depends on it.
- **Local audio goes through PipeWire without extra setup.** PortAudio's default host is ALSA, and the ALSA default device is the PipeWire plugin. The server's streams show up as `PipeWire ALSA [python3.12]`, capturing 16 kHz mono and playing 24 kHz mono.
- **Local audio was verified through virtual devices, not a real mic.** Two `module-null-sink` nodes stood in for the speaker and the mic, and a scratch `~/.asoundrc` pointed the ALSA default at them. `speak()`, `listen()`, the mic being ignored while Claude speaks, and the mic being released on `stop()` all passed.
- **`pw-play --target` falls back to the real speakers for a virtual source.** To feed an `Audio/Source/Virtual` node, start the player with `node.autoconnect = false` and connect it with `pw-link`.
- **`sttModel` is read by `voice-up`, not by the server.** The model already reaches the server through `CLAUDE_VOICE_STT_MODEL`, so the voice setting slots in below that variable and above the device default. It takes effect at the next server start, unlike `voice` and `speed`.
- **No global mute key.** The macOS app binds F5 through Carbon. On Wayland an app cannot grab a key itself, and F5 reloads the page in browsers, so `voice-mute` is a command to bind in the desktop's shortcut settings.
- **`voice-down` escalated to `kill -9` on every stop in these runs.** The audio child and its helper process outlived the 3 s wait each time.
- **A second `start()` leaves the first one's flag files in place** until the new audio child sets them again. `active` can therefore show a moment before the new pipeline is up.

## Kokoro on the GPU (2026-12-04)

This section records the research behind running Kokoro on the NVIDIA GPU.

- **CUDA 13 and cuDNN collision.** `onnxruntime-gpu` 1.27 and later are built for CUDA 13. Their cuDNN wheel writes into the same `nvidia/cudnn/lib` folder as `nvidia-cudnn-cu12`, and Kokoro then failed with `CUDNN_STATUS_SUBLIBRARY_VERSION_MISMATCH`. 1.26.0 is the last CUDA 12 build, and it shares the cuBLAS and cuDNN wheels with ctranslate2.
- **Exactly one ONNX Runtime package.** `onnxruntime` and `onnxruntime-gpu` write the same files. GPU installs pass `--excludes onnxruntime` to `uv tool install` and drop the `<1.29` pin. uv stores the excluded names in the tool receipt, so a later `uv tool upgrade` keeps the CPU package out.
- **TensorRT banner.** kokoro-onnx's default provider list asks for TensorRT first, which logs errors on a GPU install and can crash when no CUDA device is visible. The patch, `smoke_test.py` and `stt_bench.py` pass providers explicitly.
- **Quiet CPU fallback with two lib dirs.** With only the cuBLAS and cuDNN dirs on `LD_LIBRARY_PATH`, the CUDA provider fails to load and the session comes up on the CPU without an exception. It needs the CUDA runtime, cuRAND and cuFFT dirs too, so `cudaLibPath` now globs `nvidia/*/lib`, and `voice-up` sets the path when either device is `cuda`.
- **Dead ends.** `cudnn_conv_algo_search` made no measurable difference, and `arena_extend_strategy=kSameAsRequested` used more VRAM. A `gpu_mem_limit` below 1 GiB broke long sentences.
- **CPU speed of the GPU wheel.** In interleaved runs its CPU provider matched the `onnxruntime` 1.28 CPU build within noise, but the host load (average 22 to 35) was too high to call it. CPU-only installs keep plain `onnxruntime<1.29`, the version the telemetry check passed on.
- **Linux only.** The Mac counterpart, the CoreML execution provider, was not investigated.

### Live measurements on the RTX 3050 Ti (2026-12-04)

These ran against the live server from a scratch `HOME`, with `smoke_test.py` and a WebRTC client that timed the audio it received.

- **Smoke test.** It passed on all four device combinations, and `tts-cpu-fallback` stayed absent with Kokoro on `cuda`.
- **Video memory.** Whisper `large-v3-turbo` alone peaked at 2244 MiB in the audio process. Kokoro alone peaked at 1184 MiB, and its arena stops growing at about 1134 MiB in a standalone process, because kokoro-onnx caps a batch at 510 tokens. Both together peaked at 3130 MiB, about 300 MiB less than the sum, because they share one CUDA context. `sttVramMiB` went from 2300 to 2100, so `auto` needs 3400 MiB free next to Whisper, about 270 MiB above the peak.
- **Sentence gap.** The test reply was a short sentence, "Found it.", followed by a 170-character sentence. On `cuda` the silence after "Found it." was 0.26 s, which is Kokoro's own pause, and the long sentence took 0.44 to 0.63 s to synthesize. On `cpu` the silence was 3.2 to 3.7 s, and the long sentence took 3.8 to 4.2 s. The first audio arrived 0.3 s after `speak()` on `cuda` and 0.7 s after it on `cpu`. The whole reply ended after 15.1 s on `cuda` and 18.4 to 18.9 s on `cpu`.
- **CPU-only install.** With `nvidia-smi` hidden behind a stub that exits 1, `setup.sh` installed `onnxruntime` 1.28.0 with no `onnxruntime-gpu`, no NVIDIA wheels and no `excludes` line, at 1.2 GB. `diagnose.sh --network` and the smoke test passed on `cpu`. The GPU install took 4.2 GB.
- **Switching builds.** `CLAUDE_VOICE_TTS_DEVICE=cpu setup.sh` reinstalled cleanly to `onnxruntime` 1.28.0, and the next plain `setup.sh` switched back to `onnxruntime-gpu` 1.26.0 with `excludes`. The variable lasts one run. The `ttsDevice` voice setting is what keeps the CPU build. A rerun with nothing to change reinstalled nothing.
- **cuDNN differs by install.** The switch to the CPU build resolved a different `nvidia-cudnn-cu12` (688.9 MiB) from the one the `onnxruntime-gpu` extras pin. That install was not smoke-tested with speech recognition on `cuda`.
- **Not covered live.** The CPU fallback at load and at run time never triggered, so only the unit tests with fakes cover it. No session used a real mic and speakers.
- **`voice-down` forced every stop.** It printed `forcing: <pids>` after every run, including `cpu`/`cpu`, so the cause is probably not the GPU. It matches the forced stops recorded in the Mac feature port section above.
