"""Load an ONNX model and report any non-localhost TCP connection this process opens.

ONNX Runtime 1.29+ on macOS contacts *.events.data.microsoft.com on model load, and
disable_telemetry_events() does not stop it (tested 2026-12-03). The Linux setup keeps the
same pin and uses this check to confirm the installed version stays quiet. Run with the Python whose
onnxruntime you want to check, for example:
  ~/.local/share/uv/tools/pipecat-ai-mcp-server/bin/python -I scripts/check_ort_telemetry.py
Exit code 0 = no outbound connections, 1 = outbound connections seen, 2 = could not run.
"""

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
    try:
        import onnxruntime
    except ImportError:
        print("check_ort_telemetry: onnxruntime not importable from this Python")
        return 2
    if not os.path.exists(modelPath):
        print(f"check_ort_telemetry: model not found at {modelPath}; run scripts/setup.sh")
        return 2
    onnxruntime.InferenceSession(modelPath, providers=["CPUExecutionProvider"])
    seen: set[str] = set()
    for _ in range(40):
        seen |= remoteConnections()
        time.sleep(0.25)
    version = onnxruntime.__version__
    if seen:
        print(f"FAIL onnxruntime {version} opened outbound connections: {sorted(seen)}")
        return 1
    print(f"PASS onnxruntime {version}: no outbound connections on model load")
    return 0


if __name__ == "__main__":
    sys.exit(main())
