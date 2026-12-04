# linux-voice-setup

Hands-free voice conversation with Claude Code on Linux, fully local. You speak, Claude works in your normal terminal session, and Claude answers out loud in short sentences. Code stays on screen.

This is the Linux port of `mac-voice-setup`. It uses the [Pipecat MCP server](https://github.com/pipecat-ai/pipecat-mcp-server) 0.0.12, pinned and patched by this repo. Speech recognition is faster-whisper, on an NVIDIA GPU when one is present and on the CPU otherwise. Speech output is Kokoro, also on the NVIDIA GPU when one is present. Turn detection is Silero VAD plus Smart Turn. Audio runs in a browser tab on `localhost:7860` by default, or through the default mic and speakers with `--local`.

Tested on Nobara 44 with an RTX 3050 Ti. Tested versions are in [`VERSIONS.md`](VERSIONS.md). The candidate comparison in [`docs/comparison.md`](docs/comparison.md) and the trial results in `results/trial-*.md` were recorded on macOS and are kept as the reason for this pick.

## Setup

Requirements: Linux on x86_64, `uv`, Claude Code, `jq`, `curl`, `lsof`, and a browser with microphone permission. On Fedora or Nobara: `sudo dnf install jq curl lsof`. An NVIDIA GPU with a working driver is optional.

Two extras are optional, and `setup.sh` picks each one up when its requirement is present:

| Extra | Requirement | Fedora or Nobara |
|---|---|---|
| Local audio (`claude-voice --local`) | PortAudio headers and a C compiler, to build PyAudio | `sudo dnf install portaudio-devel gcc` |
| Tray icon (`voice-tray`) | PySide6 or PyQt6 for the system `python3` | `sudo dnf install python3-pyside6` |

On Debian or Ubuntu the packages are `portaudio19-dev` and `python3-pyside6.qtwidgets`. Install them, then rerun `scripts/setup.sh`.

```sh
scripts/setup.sh        # install pinned server, apply patches, fetch models
scripts/diagnose.sh     # read-only checks; add --network to confirm zero outbound connections
```

`setup.sh` is safe to rerun. It never touches `~/.claude`. It links `claude-voice`, `voice-up`, `voice-down`, `voice-config` and `voice-mute` into `~/.local/bin`, plus `voice-tray` when a Qt binding is present.

Disk use is about 2.5 GB of models, plus about 4.2 GB for the server with the CUDA libraries and ONNX Runtime GPU, or 1.2 GB without them.

## Speech recognition device

`setup.sh` installs cuBLAS and cuDNN into the server's own environment when `nvidia-smi` sees a GPU. For Kokoro on the GPU it also installs ONNX Runtime GPU with the CUDA runtime, cuRAND and cuFFT. Nothing is installed system-wide. `voice-up` then picks the device at each start.

| Device | Model | Median time per phrase | Phrases with every keyword |
|---|---|---|---|
| NVIDIA GPU (`cuda`, float16) | `large-v3-turbo` | 0.52 s | 20/30 |
| CPU (`cpu`, int8) | `small.en` | 0.94 s | 20/30 |

The numbers come from `scripts/bench/stt_bench.py` on the test machine, with 15 technical phrases in 2 Kokoro voices. The GPU model uses about 2.2 GB of VRAM. The large models take about 5.5 s per phrase on the CPU, which is why the CPU default is `small.en`.

Override the choice for one server start with environment variables:

```sh
CLAUDE_VOICE_STT_DEVICE=cpu voice-up              # force the CPU, for example to keep the GPU free
CLAUDE_VOICE_STT_MODEL=base.en voice-up           # any faster-whisper model; download it first without HF_HUB_OFFLINE. Wins over the sttModel voice setting.
CLAUDE_VOICE_STT_COMPUTE=int8_float16 voice-up    # any CTranslate2 compute type
```

Run `CLAUDE_VOICE_STT_DEVICE=cpu CLAUDE_VOICE_TTS_DEVICE=cpu scripts/setup.sh` on a GPU machine to skip the CUDA libraries. With only one of the two set to `cpu`, the CUDA libraries still install for the other. So after `CLAUDE_VOICE_STT_DEVICE=cpu scripts/setup.sh` alone, the libraries that Kokoro needs also put speech recognition on the GPU at the next `voice-up`. Set `CLAUDE_VOICE_STT_DEVICE=cpu` when you run `voice-up` to keep it on the CPU. Auto mode then needs only 1300 MiB free to put Kokoro on the GPU.

## Speech synthesis device

On a GPU machine `setup.sh` also installs ONNX Runtime GPU 1.26.0 in place of the CPU build, so Kokoro can run on the GPU. It uses about 1.2 GB of VRAM, and about 3.1 GB together with the GPU speech recognition model.

| Device | Median time per sentence | Real-time factor |
|---|---|---|
| NVIDIA GPU (`cuda`) | 0.32 s | 0.12 |
| CPU (`cpu`) | 1.28 s | 0.50 |

The numbers come from a 40-sentence Kokoro benchmark on the test machine. In the live server, the silence after a short first sentence such as "Found it." dropped from about 3.5 s on the CPU to 0.26 s on the GPU, which is Kokoro's own pause.

The default, `auto`, picks the GPU when ONNX Runtime GPU is installed, `nvidia-smi` works, and GPU 0 has enough free memory at `voice-up`: 1300 MiB, or 3400 MiB when speech recognition is on the GPU too. Otherwise Kokoro runs on the CPU. The 3400 MiB figure is measured with the default GPU speech recognition model, `large-v3-turbo`. With another `sttModel`, set `ttsDevice` explicitly if auto picks the wrong device. When CUDA fails at load or during synthesis, Kokoro moves to the CPU for the rest of that voice session and leaves an empty `~/.cache/claude-voice/tts-cpu-fallback` file. `voice-up` then reports the running server as `cpu (fell back from cuda)`, and `scripts/diagnose.sh` reports both. While a voice server runs, it reports that server's device and skips its own CUDA load probe, so it never competes for video memory. Run `voice-down` first to probe.

```sh
CLAUDE_VOICE_TTS_DEVICE=cpu voice-up              # force the CPU for one server start
CLAUDE_VOICE_TTS_THREADS=4 voice-up               # CPU threads for Kokoro; the default is one per performance core
voice-config set ttsDevice cpu                    # the same as a setting, from the next server start
```

`CLAUDE_VOICE_TTS_DEVICE` set to `cuda` or `cpu` restarts a running server that uses the other device. That drops voice for every Claude session using it. The `ttsDevice` setting never restarts a running server. It applies at the next server start. Any restart picks the device again, so auto mode measures free memory with the old server gone.

`CLAUDE_VOICE_TTS_DEVICE=cuda` without ONNX Runtime GPU makes `voice-up` exit with an error and leaves a running server alone. `ttsDevice cuda` from the voice settings falls back to the CPU with a warning instead, and `voice-config` refuses to set it until `setup.sh` has installed the GPU build.

`setup.sh` also reads `ttsDevice`. Run `voice-config set ttsDevice cpu` before `scripts/setup.sh` to install the CPU build of ONNX Runtime instead of the GPU build. `CLAUDE_VOICE_TTS_DEVICE=cpu scripts/setup.sh` does the same for one run only, and the next plain `setup.sh` reinstalls the GPU build.

## Daily use

1. In any project, run `claude-voice` instead of `claude`. It starts the voice server and opens Claude Code with the voice config loaded for this session only.
2. Say or type "let's talk".
3. Open `http://localhost:7860` and click Connect. Claude greets you.
4. Talk normally. In browser mode you can interrupt by speaking over Claude. While Claude works on a task, what you say reaches it after its next tool call, so you can stop or redirect a running task by voice. Only the session that started voice gets that signal, never its subagents or other sessions.
5. Say "privacy mode" to have a side conversation. Claude confirms and turns the mic off, so nothing is heard or queued. Type "resume" in the terminal to turn voice back on. "Pause" alone does not trigger it.
6. Say "goodbye" to end voice. The Claude session continues in text.
7. Run `voice-down` to free the memory and the GPU.

The status line at the bottom of the Claude session shows the voice state: listening, speaking, working, muted, or voice off.

To skip the browser, run `claude-voice --local`. `claude-voice --browser` uses the browser tab. Plain `claude-voice` reuses a running server's mode, or starts in browser mode. The `CLAUDE_VOICE_TRANSPORT=local|browser` variable does the same as the flags. In local mode, audio uses the desktop's default mic and speakers through PyAudio. There is no echo cancellation, so wear headphones. The mic is ignored while Claude speaks, so you cannot talk over it in this mode. When the last local `claude-voice` session exits, it stops the voice server so the mic does not stay live. Other local sessions keep voice until then.

Switching modes, changing the pause length, or forcing another speech synthesis device with `CLAUDE_VOICE_TTS_DEVICE`, restarts the voice server. That drops voice for any other Claude session using it.

`CLAUDE_VOICE_STOP_SECS` sets how long a pause, in seconds, ends your turn. The default is 0.8 and the allowed range is 0.2 to 3. Raise it if Claude answers before you finish a sentence.

Don't press Esc while Claude is listening. It desyncs the server (upstream issue #10). If it happens, say "let's talk" again or run `voice-down` and restart.

## Mic mute and the tray icon

`voice-mute` mutes the mic, and `voice-mute` again unmutes it. `voice-mute on`, `off` and `status` set or show the state. While muted, the voice server turns mic audio into silence, so nothing you say is heard, transcribed, or queued. Mute stays on until you turn it off, even across restarts. It works in browser and local mode.

Bind `voice-mute` to a key to get a mute button. In KDE Plasma: System Settings, Keyboard, Shortcuts, Add New, Command or Script, then enter `voice-mute` and pick a key. In GNOME: Settings, Keyboard, View and Customize Shortcuts, Custom Shortcuts. Run from a shortcut, `voice-mute` shows the new state as a desktop notification. The macOS version uses F5. On Linux no key is bound for you, because F5 is the reload key in browsers and a global shortcut would take it away from them.

`voice-tray` puts an icon in the system tray that shows the same states as the status line. Click it, or use its menu, to mute and unmute. `voice-up` starts it when `setup.sh` linked it. Set `CLAUDE_VOICE_TRAY=0` to keep it from starting.

## Voice settings

`voice-config` shows the current settings. `voice-config set KEY VALUE` changes one, and `voice-config reset` goes back to the defaults. Settings live in `~/.config/claude-voice/voice.json`.

| Key | Default | Values | Applies |
|---|---|---|---|
| `voice` | `af_heart` | Any Kokoro voice from `voice-config voices`. The prefix gives accent and gender, for example `af` for American female and `bm` for British male. | Next voice start |
| `speed` | `1.0` | `0.5` to `2.0` | Next voice start |
| `noiseSuppression` | `false` | `true` runs RNNoise on the mic before speech detection, in local and browser mode. It is off by default because live speech was misheard and cut short with it on in the macOS version. Try it in a noisy room. | Next voice start |
| `sttModel` | `auto` | `auto` uses the default for the device, `large-v3-turbo` on the GPU and `small.en` on the CPU. Any other value is a faster-whisper model already downloaded, used on both devices. The server runs offline, so download a model before you select it. | Next server start |
| `ttsDevice` | `auto` | `auto` puts Kokoro on the GPU when it has enough free memory, `cuda` forces the GPU, and `cpu` the CPU. `cuda` needs ONNX Runtime GPU from `setup.sh`. `CLAUDE_VOICE_TTS_DEVICE` wins over it. | Next server start |

"Next voice start" means saying "goodbye" and then "let's talk". "Next server start" means `voice-down`, then `claude-voice`.

Every value is checked again at start. A bad value logs a warning and falls back to the default, so a typo never blocks voice.

Set `CLAUDE_VOICE_DEBUG=1` to write a server log to `~/.cache/claude-voice/pipecat.log`. The log contains transcripts, so delete it afterwards.

## Checking it works without a microphone

```sh
voice-up
~/.local/share/uv/tools/pipecat-ai-mcp-server/bin/python -I scripts/smoke_test.py
```

`smoke_test.py` plays both sides of a session. It calls the MCP tools like Claude does, connects over WebRTC like the browser tab does, checks that `speak()` returns audio, and checks that `listen()` transcribes a Kokoro-spoken phrase. It also checks the voice state flags, the flag that lets speech interrupt a task, mic mute, and that `stop()` drops speech nobody listened to. Nothing plays on the speakers. It needs the browser transport and an unmuted mic flag.

The unit tests need no server:

```sh
python3 -m pytest -q
```

## Privacy and permissions

- Speech recognition and synthesis run on this machine. There is no cloud fallback.
- Both ports listen on loopback only. Google STUN is removed, and `HF_HUB_OFFLINE=1` blocks Hugging Face calls. `diagnose.sh --network` loads Kokoro on the CPU, and on the CUDA provider when Kokoro runs on the GPU, and checks for outbound connections.
- No audio, transcripts or logs are saved by default. The server, the hook, the status line and the tray icon talk through empty flag files in `~/.cache/claude-voice`, such as `pending` while speech waits for Claude. They hold no words, and the directory is readable only by you.
- In local mode the mic belongs to the voice server. `stop()` releases it, and the server stops when the last local session exits.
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
| `scripts/` | `setup.sh`, `diagnose.sh`, `uninstall.sh`, `claude-voice`, `voice-up`, `voice-down`, `voice-config`, `voice-mute`, `voice-status-line`, `voice-tray`, `patch-pipecat.sh`, `voice-common.sh`, `smoke_test.py`, unit tests, telemetry check, STT benchmark, resource monitor |
| `scripts/hooks/` | `voice-pending.sh`, which lets speech interrupt a running task, plus the text-to-speech Stop hook, kept as the fallback option (`claude-voice --profile hook`) |
| `configs/` | Per-session MCP and settings files, plus spoken-style prompts |
| `testbed/` | Small fixture project for the live test script |
| `docs/` | Test script, comparison, and notes on discrepancies and dead ends |
| `results/` | STT benchmark JSON for Linux (`faster-whisper-*`), plus the macOS trial records |

## Open issues

- **Not yet tested with a real microphone**, in a browser or in local mode. The smoke test covers the browser path with synthetic audio. Local mode was run once through two virtual PipeWire devices, with PyAudio built against PortAudio 19.7.0 unpacked from the Fedora package. Run the live script in [`docs/test-script.md`](docs/test-script.md) to close this.
- **Kokoro on the GPU is not yet confirmed by ear.** It was added to remove the pauses between sentences that made speech stutter on the CPU. Benchmarks and the smoke test pass. The fallback to the CPU was tested with simulated CUDA failures only.
- **Local audio** has no echo cancellation, so it needs headphones.
- **Duplicate utterances during tool runs.** Patched and verified in simulation on macOS, not yet retested live.
- **Noise suppression is untested on live speech here.** RNNoise loads with the `av<17` pin and passes the smoke test on Kokoro speech. On macOS it misheard live speech, so it stays off by default.
- **No mute key is bound for you.** See "Mic mute and the tray icon".
- **The tray icon was checked on KDE Plasma 6 only.** GNOME needs the AppIndicator extension to show tray icons at all.
- **Screen capture is X11 only upstream and was not tested.** The test machine runs Wayland. The prompt tells Claude not to use those tools.
- **Esc during `listen()`** desyncs the server (upstream #10).
- **Upstream inactive** since 2026-02-12. Upgrading any pinned package can break the setup.
- **Speech during a running task** reaches Claude after its next tool call, not during a long one. The server side is covered by the smoke test and the hook by unit tests. It is not yet tested in a live Claude session.

## Manual tests still to run

- A live `claude-voice` session with a real microphone, in the browser and with `--local` and headphones. Listen for pauses between sentences with Kokoro on the GPU, and run `diagnose.sh` during it to confirm there was no CPU fallback.
- Interrupting a running task by voice, and "privacy mode" followed by "resume".
- `voice-mute` from a keyboard shortcut during a live session.
