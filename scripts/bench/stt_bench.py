#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["requests>=2.32"]
# ///
"""Speech-to-text benchmark for technical phrases.

Synthesizes each phrase in scripts/bench/phrases.tsv with macOS `say` (local),
sends it to one STT engine, and scores whether the expected keywords survive.
Audio is written to a temp dir and deleted afterwards; nothing is kept.

Engines:
  http       OpenAI-compatible /audio/transcriptions endpoint (whisper.cpp, Kokoro-FastAPI style servers)
  mlx        mlx-whisper (Pipecat's macOS default model), in-process via uvx
  parakeet   parakeet-mlx (same Parakeet model family Handy and Banshee use)

Usage:
  scripts/bench/stt_bench.py --engine http --url http://127.0.0.1:2022/v1 --label voicemode-whispercpp-turbo
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

benchDir = Path(__file__).resolve().parent
repoDir = benchDir.parent.parent
defaultVoices = ["Samantha", "Daniel"]


def loadPhrases(path: Path) -> list[tuple[str, list[str]]]:
    """Reads `phrase<TAB>kw1,kw2` lines, skipping comments and blanks."""
    phrases: list[tuple[str, list[str]]] = []
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        text, keywords = line.split("\t")
        phrases.append((text, [k.strip() for k in keywords.split(",") if k.strip()]))
    if not phrases:
        raise SystemExit(f"no phrases in {path}")
    return phrases


def normalize(text: str) -> str:
    """Lowercases and drops everything except letters and digits so `use WebRTC` matches `usewebrtc`."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def synthesize(text: str, voice: str, outDir: Path, index: int) -> Path:
    """Renders one phrase to a 16 kHz mono WAV with `say` + ffmpeg."""
    aiff = outDir / f"p{index}-{voice}.aiff"
    wav = outDir / f"p{index}-{voice}.wav"
    subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-i", str(aiff), "-ar", "16000", "-ac", "1", str(wav)],
        check=True,
    )
    aiff.unlink(missing_ok=True)
    return wav


def transcribeHttp(wav: Path, url: str) -> str:
    """POSTs the WAV to an OpenAI-compatible transcription endpoint on localhost."""
    if not re.match(r"^http://(127\.0\.0\.1|localhost)(:\d+)?/", url):
        raise SystemExit("refusing non-localhost URL: this benchmark must stay local")
    with wav.open("rb") as fh:
        response = requests.post(
            f"{url.rstrip('/')}/audio/transcriptions",
            files={"file": (wav.name, fh, "audio/wav")},
            data={"model": "whisper-1", "response_format": "json"},
            timeout=120,
        )
    response.raise_for_status()
    return response.json().get("text", "")


# In-process runners: load the model once, warm up on the first file, then time each file.
# (The mlx_whisper CLI writes only the first output when given several files, so it is not used.)
inProcessRunners = {
    "mlx": ("mlx-whisper", """
import json, sys, time, mlx_whisper
model, files = sys.argv[1], sys.argv[2:]
mlx_whisper.transcribe(files[0], path_or_hf_repo=model, language="en")
out = []
for f in files:
    t = time.perf_counter(); r = mlx_whisper.transcribe(f, path_or_hf_repo=model, language="en")
    out.append([f, r["text"], time.perf_counter() - t])
print(json.dumps(out))
"""),
    "parakeet": ("parakeet-mlx", """
import json, sys, time
from parakeet_mlx import from_pretrained
model, files = from_pretrained(sys.argv[1]), sys.argv[2:]
model.transcribe(files[0])
out = []
for f in files:
    t = time.perf_counter(); r = model.transcribe(f)
    out.append([f, r.text, time.perf_counter() - t])
print(json.dumps(out))
"""),
}


def transcribeInProcess(wavs: list[Path], engine: str, model: str) -> dict[Path, tuple[str, float]]:
    """Runs a local MLX engine over all files in one process; returns text and warm seconds per file."""
    if engine not in inProcessRunners:
        raise SystemExit(f"unknown engine {engine}")
    package, code = inProcessRunners[engine]
    cmd = ["uvx", "--python", "3.12", "--from", package, "python", "-c", code, model, *map(str, wavs)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"{engine} failed:\n{result.stderr[-2000:]}")
    rows = json.loads(result.stdout.strip().splitlines()[-1])
    return {Path(f): (text, secs) for f, text, secs in rows}


def main() -> int:
    """Runs the benchmark and writes a JSON result plus a one-line summary."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine", choices=["http", "mlx", "parakeet"], required=True)
    parser.add_argument("--url", default="http://127.0.0.1:2022/v1")
    parser.add_argument("--model", default="")
    parser.add_argument("--label", required=True)
    parser.add_argument("--voices", default=",".join(defaultVoices))
    args = parser.parse_args()

    for tool in ("say", "ffmpeg"):
        if shutil.which(tool) is None:
            raise SystemExit(f"missing required tool: {tool}")

    phrases = loadPhrases(benchDir / "phrases.tsv")
    voices = [v for v in args.voices.split(",") if v]
    rows = []
    with tempfile.TemporaryDirectory(prefix="stt-bench-") as tmp:
        tmpDir = Path(tmp)
        items = [(i, text, kws, voice, synthesize(text, voice, tmpDir, i))
                 for i, (text, kws) in enumerate(phrases) for voice in voices]
        if args.engine == "http":
            # Warm-up request so the first measured call does not include model load.
            transcribeHttp(items[0][4], args.url)
            for i, text, kws, voice, wav in items:
                start = time.perf_counter()
                heard = transcribeHttp(wav, args.url)
                rows.append((i, text, kws, voice, heard, time.perf_counter() - start))
        else:
            model = args.model or {
                "mlx": "mlx-community/whisper-large-v3-turbo",
                "parakeet": "mlx-community/parakeet-tdt-0.6b-v3",
            }[args.engine]
            heardBy = transcribeInProcess([it[4] for it in items], args.engine, model)
            rows = [(i, text, kws, voice, *heardBy[wav]) for i, text, kws, voice, wav in items]

    results = []
    keywordHits = keywordTotal = phrasePass = 0
    for i, text, kws, voice, heard, secs in rows:
        norm = normalize(heard)
        missing = [k for k in kws if k not in norm]
        keywordHits += len(kws) - len(missing)
        keywordTotal += len(kws)
        phrasePass += not missing
        results.append({"phrase": i, "voice": voice, "said": text, "heard": heard.strip(),
                        "missing": missing, "seconds": round(secs, 3)})

    latencies = sorted(r["seconds"] for r in results)
    summary = {
        "label": args.label,
        "engine": args.engine,
        "date": time.strftime("%Y-%m-%d"),
        "samples": len(results),
        "phrasesAllKeywords": f"{phrasePass}/{len(results)}",
        "keywordRecall": round(keywordHits / keywordTotal, 3),
        "medianSeconds": latencies[len(latencies) // 2],
        "note": "in-process transcription time per file after one warm-up"
        if args.engine != "http" else "per-request latency after one warm-up",
    }
    outDir = repoDir / "results" / "stt"
    outDir.mkdir(parents=True, exist_ok=True)
    (outDir / f"{args.label}.json").write_text(json.dumps({"summary": summary, "results": results}, indent=2))
    print(json.dumps(summary))
    for r in results:
        if r["missing"]:
            print(f"  MISS {r['voice']:<8} {r['said']!r} -> {r['heard']!r} (missing {r['missing']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
