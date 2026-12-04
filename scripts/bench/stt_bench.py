#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["requests>=2.32"]
# ///
"""Speech-to-text benchmark for technical phrases.

Synthesizes each phrase in scripts/bench/phrases.tsv with Kokoro (local),
sends it to one STT engine, and scores whether the expected keywords survive.
Audio is written to a temp dir and deleted afterwards; nothing is kept.

Synthesis and the faster-whisper engine run in the Pipecat tool's own Python, so the
benchmark measures the installed stack. Run scripts/setup.sh first.

The macOS results in results/stt/ used `say` voices as input. Kokoro voices are a
different input, so compare Linux results with each other, not with those.

Engines:
  http            OpenAI-compatible /audio/transcriptions endpoint on localhost
  faster-whisper  faster-whisper (Pipecat's Linux STT), in-process

Usage:
  scripts/bench/stt_bench.py --engine faster-whisper --device cuda --label distil-large-v3-cuda
  scripts/bench/stt_bench.py --engine faster-whisper --device cpu --model large-v3-turbo --label turbo-cpu
  scripts/bench/stt_bench.py --engine http --url http://127.0.0.1:2022/v1 --label whispercpp-turbo
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

benchDir = Path(__file__).resolve().parent
repoDir = benchDir.parent.parent
toolDir = Path.home() / ".local/share/uv/tools/pipecat-ai-mcp-server"
toolPython = toolDir / "bin/python"
modelsDir = Path(os.environ.get("CLAUDE_VOICE_MODELS", Path.home() / ".local/share/claude-voice/models"))
defaultVoices = ["af_heart", "am_michael"]
defaultModel = "Systran/faster-distil-whisper-large-v3"

# Runs in the tool Python: argv = model path, voices path, then a JSON list of [text, voice, wavPath].
synthesizeCode = """
import json, sys, wave
import numpy as np, onnxruntime, soxr
from kokoro_onnx import Kokoro
# CPU only: Kokoro's default provider list asks for TensorRT first on GPU installs.
kokoro = Kokoro.from_session(onnxruntime.InferenceSession(sys.argv[1], providers=["CPUExecutionProvider"]), sys.argv[2])
for text, voice, wavPath in json.loads(sys.argv[3]):
    samples, sampleRate = kokoro.create(text, voice=voice, speed=1.0, lang="en-us")
    pcm = (np.clip(soxr.resample(samples, sampleRate, 16000), -1, 1) * 32767).astype(np.int16)
    with wave.open(wavPath, "wb") as fh:
        fh.setnchannels(1); fh.setsampwidth(2); fh.setframerate(16000); fh.writeframes(pcm.tobytes())
"""

# Runs in the tool Python: loads the model once, warms up on the first file, then times each file.
# Audio goes in as a float32 array, the way Pipecat's Whisper service passes it. (Passing a file path
# fails: faster-whisper 1.1.1 calls av.open(metadata_errors=...), which av 19 does not accept.)
transcribeCode = """
import json, sys, time, wave
import numpy as np
from faster_whisper import WhisperModel
model = WhisperModel(sys.argv[1], device=sys.argv[2], compute_type=sys.argv[3])
files = sys.argv[4:]
def run(f):
    with wave.open(f, "rb") as fh:
        audio = np.frombuffer(fh.readframes(fh.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    segments, _ = model.transcribe(audio, language="en")
    return " ".join(s.text for s in segments)
run(files[0])
out = []
for f in files:
    t = time.perf_counter(); text = run(f)
    out.append([f, text, time.perf_counter() - t])
print(json.dumps(out))
"""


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


def runToolPython(code: str, args: list[str], env: dict[str, str] | None = None) -> str:
    """Runs a snippet in the Pipecat tool's Python and returns its stdout."""
    result = subprocess.run([str(toolPython), "-I", "-c", code, *args], capture_output=True, text=True, env=env)
    if result.returncode != 0:
        raise SystemExit(f"tool Python failed:\n{result.stderr[-2000:]}")
    return result.stdout


def synthesizeAll(jobs: list[tuple[str, str, Path]]) -> None:
    """Renders every (text, voice, wavPath) job to a 16 kHz mono WAV with Kokoro in one process."""
    payload = json.dumps([[text, voice, str(wav)] for text, voice, wav in jobs])
    runToolPython(synthesizeCode, [str(modelsDir / "kokoro-v1.0.onnx"), str(modelsDir / "voices-v1.0.bin"), payload])


def cudaLibPath() -> str:
    """Returns the tool's bundled cuBLAS and cuDNN directories joined with ':', or '' when absent."""
    return ":".join(str(d) for name in ("cublas", "cudnn")
                    for d in toolDir.glob(f"lib/python*/site-packages/nvidia/{name}/lib"))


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


def transcribeFasterWhisper(wavs: list[Path], model: str, device: str, compute: str) -> dict[Path, tuple[str, float]]:
    """Runs faster-whisper over all files in one process; returns text and warm seconds per file."""
    env = dict(os.environ, HF_HUB_DISABLE_TELEMETRY="1")
    if device == "cuda":
        libPath = cudaLibPath()
        if not libPath:
            raise SystemExit("cuda requested but the NVIDIA libraries are not installed; run scripts/setup.sh")
        env["LD_LIBRARY_PATH"] = f"{libPath}:{env['LD_LIBRARY_PATH']}" if env.get("LD_LIBRARY_PATH") else libPath
    stdout = runToolPython(transcribeCode, [model, device, compute, *map(str, wavs)], env)
    rows = json.loads(stdout.strip().splitlines()[-1])
    return {Path(f): (text, secs) for f, text, secs in rows}


def main() -> int:
    """Runs the benchmark and writes a JSON result plus a one-line summary."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine", choices=["http", "faster-whisper"], required=True)
    parser.add_argument("--url", default="http://127.0.0.1:2022/v1")
    parser.add_argument("--model", default=defaultModel)
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--compute", default="", help="CTranslate2 compute type; default float16 on cuda, int8 on cpu")
    parser.add_argument("--label", required=True)
    parser.add_argument("--voices", default=",".join(defaultVoices))
    args = parser.parse_args()

    if not toolPython.exists():
        raise SystemExit("Pipecat tool not installed; run scripts/setup.sh")

    phrases = loadPhrases(benchDir / "phrases.tsv")
    voices = [v for v in args.voices.split(",") if v]
    rows = []
    with tempfile.TemporaryDirectory(prefix="stt-bench-") as tmp:
        tmpDir = Path(tmp)
        items = [(i, text, kws, voice, tmpDir / f"p{i}-{voice}.wav")
                 for i, (text, kws) in enumerate(phrases) for voice in voices]
        synthesizeAll([(text, voice, wav) for _, text, _, voice, wav in items])
        if args.engine == "http":
            # Warm-up request so the first measured call does not include model load.
            transcribeHttp(items[0][4], args.url)
            for i, text, kws, voice, wav in items:
                start = time.perf_counter()
                heard = transcribeHttp(wav, args.url)
                rows.append((i, text, kws, voice, heard, time.perf_counter() - start))
        else:
            compute = args.compute or ("float16" if args.device == "cuda" else "int8")
            heardBy = transcribeFasterWhisper([it[4] for it in items], args.model, args.device, compute)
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
        **({"model": args.model, "device": args.device} if args.engine != "http" else {}),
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
