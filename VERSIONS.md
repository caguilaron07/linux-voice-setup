# Tested versions

Tested on 2026-12-03 (America/Chicago).

## Machine

| Item | Version |
|---|---|
| Hardware | MacBook Pro, Apple M5, 32 GB RAM, built-in mic and speakers |
| macOS | 26.6.2 (25G83) |
| Terminal | Ghostty |
| Claude Code | 2.1.335 (Opus 5.5, high effort) |
| uv | 0.11.28 |
| Homebrew | 7.0.13 (ffmpeg 9.1) |
| Browser for audio | Chrome or Brave, already granted the microphone |

## Recommended setup (installed)

| Package | Version | Pin reason |
|---|---|---|
| pipecat-ai-mcp-server | 0.0.12 | latest; upstream inactive since 2026-02-12 |
| Python (uv-managed) | 3.12.13 | kokoro-onnx requires <3.14 |
| pipecat-ai | 0.0.101 | `<0.0.102`: the run_tts signature change breaks the bundled Kokoro service |
| mcp | 1.30.0 | `<2`: 2.x removed `mcp.server.fastmcp` |
| onnxruntime | 1.28.0 | `<1.29`: 1.29+ sends telemetry on macOS |
| kokoro-onnx | 0.6.1 | |
| mlx-whisper | 0.4.3 | |
| aiortc | 1.17.2 | |
| av | 19.0.2 | RNNoise is unavailable with this version (not pinned) |
| Model: MLX Whisper | `mlx-community/whisper-large-v3-turbo` (snapshot `a4aaeec0`) | |
| Model: Kokoro | `kokoro-v1.0.onnx` sha256 `7d5df8ec…3636a6c5`, `voices-v1.0.bin` sha256 `bca610b8…1fbf7d` | |

## Trialed and removed

| Candidate | Version | Notes |
|---|---|---|
| VoiceMode | 9.2.1 (PyPI `voice-mode`), Python 3.12 | whisper.cpp built by VoiceMode with `large-v3-turbo` and Core ML. Kokoro-FastAPI v0.2.4 (`6b1e9d91`, through the `ai-cora` fork). |
| Banshee | 0.18.0 (Homebrew tap `yamanahlawat/banshee`) | Parakeet unified en 0.6B, Pocket TTS |
| Handy | 0.10.2 (Homebrew cask) | Parakeet V3 |
| TTS hook (this repo) | kokoro-onnx 0.6.1, onnxruntime <1.29 | kept in `scripts/hooks/` for reuse |
| Benchmarked only | parakeet-mlx (`mlx-community/parakeet-tdt-0.6b-v3`) | |
