# Tested versions

Tested on 2026-12-03 (America/Chicago). The ONNX Runtime GPU and extra NVIDIA rows, and the speech synthesis benchmark, were tested on 2026-12-04.

## Machine

| Item | Version |
|---|---|
| Hardware | Dell XPS 15 9520, Intel Core i9-12900HK (20 threads), 32 GB RAM, NVIDIA GeForce RTX 3050 Ti Laptop (4 GB) |
| OS | Nobara Linux 44, kernel 7.3.6-200.nobara.fc44.x86_64 |
| Desktop | KDE Plasma 6.8.3 on Wayland, PipeWire 1.6.11 |
| NVIDIA driver | 620.70.06 |
| Claude Code | 2.1.336 |
| uv | 0.11.19 |
| Browser for audio | Brave 158.1.100.59 (installed; a live microphone session is not yet tested) |

## Installed setup

| Package | Version | Pin reason |
|---|---|---|
| pipecat-ai-mcp-server | 0.0.12 | latest; upstream inactive since 2026-02-12 |
| Python (uv-managed) | 3.12.13 | kokoro-onnx requires <3.14 |
| pipecat-ai | 0.0.101 | `<0.0.102`: the run_tts signature change breaks the bundled Kokoro service |
| mcp | 1.30.0 | `<2`: 2.x removed `mcp.server.fastmcp` |
| onnxruntime | 1.28.0 | CPU installs only; `<1.29`: 1.29+ sent telemetry on macOS. Kept so Linux runs the version the network check passed on. |
| onnxruntime-gpu | 1.26.0 | GPU installs, `==1.26.0`: last PyPI build for CUDA 12 / cuDNN 9, shared with ctranslate2. 1.27+ are CUDA 13 and their cuDNN wheel collides with nvidia-cudnn-cu12. Replaces onnxruntime (`uv --excludes`). |
| kokoro-onnx | 0.6.1 | |
| faster-whisper | 1.1.1 | |
| ctranslate2 | 4.9.1 | needs CUDA 12 cuBLAS and cuDNN 9 for the GPU |
| nvidia-cublas-cu12 | 12.9.3.13 | GPU only (not pinned) |
| nvidia-cudnn-cu12 | 9.28.1.4 | GPU only, `>=9,<10`: ctranslate2 4.x loads `libcudnn.so.9` |
| nvidia-cuda-runtime-cu12 | 12.9.79 | GPU speech synthesis only, `==12.9.79`: the CUDA 12.9 set tested with onnxruntime-gpu 1.26.0 |
| nvidia-curand-cu12 | 10.3.10.19 | GPU speech synthesis only, `==10.3.10.19`: the CUDA 12.9 set tested with onnxruntime-gpu 1.26.0 |
| nvidia-cufft-cu12 | 11.4.1.4 | GPU speech synthesis only, `==11.4.1.4`: the CUDA 12.9 set tested with onnxruntime-gpu 1.26.0 |
| nvidia-nvjitlink-cu12 | 12.9.86 | GPU speech synthesis only, through cuFFT (not pinned) |
| aiortc | 1.17.2 | |
| av | 16.1.0 | `<17`: pyrnnoise imports `av.option`, which av 17 removed; without it RNNoise noise suppression cannot load |
| pyaudio | 0.2.14 | optional, `==0.2.14`: local audio transport (`--local`); builds from source, so the tested version is pinned |
| PortAudio | 19.7.0 (Fedora `portaudio-devel`) | optional; needed to build PyAudio (not pinned) |
| PySide6 (system `python3`) | 6.11.2 | optional; tray icon (not pinned) |
| Model: GPU speech recognition | `large-v3-turbo` = `mobiuslabsgmbh/faster-whisper-large-v3-turbo` (snapshot `0a363e91`) | |
| Model: CPU speech recognition | `small.en` = `Systran/faster-whisper-small.en` (snapshot `d1d751a5`) | |
| Model: Kokoro | `kokoro-v1.0.onnx` sha256 `7d5df8ec…3636a6c5`, `voices-v1.0.bin` sha256 `bca610b8…1fbf7d` | |

The `av`, `pyaudio` and PortAudio rows come from a second install in a scratch home directory on the same machine. There, PyAudio was built against PortAudio unpacked from the Fedora packages into a user directory, because `portaudio-devel` is not installed system-wide.

## Speech recognition benchmark

`scripts/bench/stt_bench.py`, 15 phrases in 2 Kokoro voices (30 samples), warm model. Full output is in `results/stt/faster-whisper-*.json`.

| Model | Device | Phrases with every keyword | Keyword recall | Median seconds |
|---|---|---|---|---|
| `large-v3-turbo` | cuda, float16 | 20/30 | 0.814 | 0.523 |
| `Systran/faster-distil-whisper-large-v3` (upstream default) | cuda, float16 | 16/30 | 0.757 | 0.511 |
| `small.en` | cpu, int8 | 20/30 | 0.857 | 0.937 |
| `base.en` | cpu, int8 | 16/30 | 0.743 | 0.359 |
| `distil-small.en` | cpu, int8 | 12/30 | 0.643 | 0.860 |
| `large-v3-turbo` | cpu, int8 | 18/30 | 0.771 | 5.661 |
| `Systran/faster-distil-whisper-large-v3` | cpu, int8 | 16/30 | 0.757 | 5.445 |

The macOS result files in `results/stt/` used `say` voices as input, so they are not comparable with these.

## Speech synthesis benchmark

Kokoro `kokoro-v1.0.onnx`, 40 distinct sentences synthesized once in order, warm session, on the machine above with a load average below 1.

| Device | Median seconds per sentence | Real-time factor |
|---|---|---|
| cuda (onnxruntime-gpu 1.26.0) | 0.32 | 0.12 |
| cpu | 1.28 | 0.50 |

In the live server, Kokoro alone peaked at 1184 MiB of VRAM, and Kokoro with `large-v3-turbo` at 3130 MiB. The live sentence-gap timings are in `docs/notes.md`.

## Trialed on macOS and removed

These were tested for `mac-voice-setup` and not on Linux.

| Candidate | Version | Notes |
|---|---|---|
| VoiceMode | 9.2.1 (PyPI `voice-mode`), Python 3.12 | whisper.cpp built by VoiceMode with `large-v3-turbo` and Core ML. Kokoro-FastAPI v0.2.4 (`6b1e9d91`, through the `ai-cora` fork). |
| Banshee | 0.18.0 (Homebrew tap `yamanahlawat/banshee`) | Parakeet unified en 0.6B, Pocket TTS |
| Handy | 0.10.2 (Homebrew cask) | Parakeet V3 |
| TTS hook (this repo) | kokoro-onnx 0.6.1, onnxruntime <1.29 | kept in `scripts/hooks/` for reuse |
