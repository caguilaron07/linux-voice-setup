"""Load an ONNX model and report any non-localhost TCP connection this process opens.

ONNX Runtime 1.29+ on macOS contacts *.events.data.microsoft.com on model load, and
disable_telemetry_events() does not stop it (tested 2026-12-03). The Linux setup keeps the
same pin and uses this check to confirm the installed version stays quiet. Run with the Python whose
onnxruntime you want to check, for example:
  ~/.local/share/uv/tools/pipecat-ai-mcp-server/bin/python -I scripts/check_ort_telemetry.py
--provider NAME loads the model on another execution provider (default CPUExecutionProvider). For the
GPU build, put the CUDA libraries on the path first:
  LD_LIBRARY_PATH=... python -I scripts/check_ort_telemetry.py --provider CUDAExecutionProvider
Exit code 0 = no outbound connections, 1 = outbound connections seen, 2 = could not run.
"""

import argparse
import os
import subprocess
import sys
import time

modelPath = os.path.expanduser("~/.local/share/claude-voice/models/kokoro-v1.0.onnx")


def remoteConnections() -> set[str]:
    """Returns this process's TCP endpoints that are not loopback."""
    out = subprocess.run(["lsof", "-nP", "-a", "-p", str(os.getpid()), "-iTCP"],
                         capture_output=True, text=True).stdout
    names = {line.split()[8] for line in out.splitlines()[1:] if len(line.split()) > 8}
    return {n for n in names if "127.0.0.1" not in n and "[::1]" not in n and "localhost" not in n}


def main() -> int:
    """Loads the model, samples connections for 10 s, prints a verdict."""
    parser = argparse.ArgumentParser(description="Report outbound connections made while ONNX Runtime loads Kokoro.")
    parser.add_argument("--provider", default="CPUExecutionProvider", help="execution provider to load the model on")
    provider = parser.parse_args().provider
    try:
        import onnxruntime
    except ImportError:
        print("check_ort_telemetry: onnxruntime not importable from this Python")
        return 2
    if not os.path.exists(modelPath):
        print(f"check_ort_telemetry: model not found at {modelPath}; run scripts/setup.sh")
        return 2
    try:
        onnxruntime.set_default_logger_severity(3)
        options = onnxruntime.SessionOptions()
        options.log_severity_level = 3  # the CUDA provider logs harmless Memcpy and ScatterND warnings
        session = onnxruntime.InferenceSession(modelPath, options, providers=[provider])
    except Exception as e:
        print(f"check_ort_telemetry: cannot load the model on {provider}: {e}")
        return 2
    if session.get_providers()[0] != provider:
        print(f"check_ort_telemetry: {provider} did not load; the session uses {session.get_providers()[0]}")
        return 2
    seen: set[str] = set()
    for _ in range(40):
        seen |= remoteConnections()
        time.sleep(0.25)
    version = onnxruntime.__version__
    if seen:
        print(f"FAIL onnxruntime {version} opened outbound connections: {sorted(seen)}")
        return 1
    print(f"PASS onnxruntime {version} ({provider}): no outbound connections on model load")
    return 0


if __name__ == "__main__":
    sys.exit(main())
