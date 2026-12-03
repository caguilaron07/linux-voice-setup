#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["kokoro-onnx==0.6.1", "onnxruntime<1.29", "soundfile>=0.13"]
# ///
"""Speak text locally with Kokoro (ONNX), falling back to espeak-ng or spd-say.

Usage: kokoro_say.py "text to speak"
Env:   CLAUDE_VOICE_KOKORO_VOICE (default af_sky), CLAUDE_VOICE_SPEED (default 1.1),
       CLAUDE_VOICE_MODELS (default ~/.local/share/claude-voice/models)

Playback uses the first of pw-play, paplay, aplay or ffplay that is installed.
Audio goes to a temp WAV in ~/.cache/claude-voice/tmp, deleted after playback or on hush. Only timings (no text)
are appended to ~/.cache/claude-voice/timing.log.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

modelsDir = Path(os.environ.get("CLAUDE_VOICE_MODELS", Path.home() / ".local/share/claude-voice/models"))
timingLog = Path.home() / ".cache/claude-voice/timing.log"
# speak.sh empties this dir on every hush, so a killed playback never leaves audio behind.
tmpDir = Path.home() / ".cache/claude-voice/tmp"


def logTiming(kind: str, seconds: float, chars: int) -> None:
    """Appends one timing line; failures are ignored so speech never breaks on logging."""
    try:
        timingLog.parent.mkdir(parents=True, exist_ok=True)
        with timingLog.open("a") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{kind}\t{seconds:.3f}\t{chars}\n")
    except OSError:
        pass


# Players in order of preference: PipeWire, PulseAudio, ALSA, then ffmpeg's player.
players = [["pw-play"], ["paplay"], ["aplay", "-q"], ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"]]
# Local fallback synthesizers, used when Kokoro fails. 210 is words per minute for espeak-ng.
fallbackSpeakers = [["espeak-ng", "-s", "210"], ["spd-say", "--wait"]]


def firstInstalled(commands: list[list[str]]) -> list[str] | None:
    """Returns the first command whose executable is on PATH, or None."""
    return next((cmd for cmd in commands if shutil.which(cmd[0])), None)


def speakKokoro(text: str) -> None:
    """Synthesizes with Kokoro ONNX and plays the WAV with the first installed player."""
    player = firstInstalled(players)
    if player is None:
        raise RuntimeError("no audio player found (pw-play, paplay, aplay or ffplay)")
    import soundfile
    from kokoro_onnx import Kokoro

    start = time.perf_counter()
    kokoro = Kokoro(str(modelsDir / "kokoro-v1.0.onnx"), str(modelsDir / "voices-v1.0.bin"))
    samples, sampleRate = kokoro.create(
        text,
        voice=os.environ.get("CLAUDE_VOICE_KOKORO_VOICE", "af_sky"),
        speed=float(os.environ.get("CLAUDE_VOICE_SPEED", "1.1")),
        lang="en-us",
    )
    tmpDir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir=tmpDir) as fh:
        wavPath = Path(fh.name)
    try:
        soundfile.write(wavPath, samples, sampleRate)
        logTiming("kokoro_ready", time.perf_counter() - start, len(text))
        subprocess.run([*player, str(wavPath)], check=False)
    finally:
        wavPath.unlink(missing_ok=True)


def main() -> int:
    """Speaks argv[1]; on any Kokoro failure uses a local fallback so the user still hears the reply."""
    # Turn SIGTERM (sent by `speak.sh hush`) into a normal exit so the temp WAV is deleted.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    text = " ".join(sys.argv[1:]).strip()
    if not text:
        return 0
    try:
        speakKokoro(text)
    except Exception as error:
        fallback = firstInstalled(fallbackSpeakers)
        if fallback is None:
            sys.stderr.write(f"kokoro_say: Kokoro failed ({error}); no espeak-ng or spd-say to fall back to\n")
            return 0
        sys.stderr.write(f"kokoro_say: Kokoro failed ({error}); using {fallback[0]}\n")
        start = time.perf_counter()
        subprocess.run([*fallback, text], check=False)
        logTiming("fallback", time.perf_counter() - start, len(text))
    return 0


if __name__ == "__main__":
    sys.exit(main())
