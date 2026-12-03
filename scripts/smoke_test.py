"""End-to-end check of the voice loop with no browser and no microphone.

Acts as both sides of a session against the running server (start it with voice-up):
  1. calls the MCP tools on localhost:9090 the way Claude Code does
  2. connects to localhost:7860 over WebRTC the way the browser tab does
  3. checks that speak() produces audible audio and that listen() returns a spoken phrase

The spoken phrase is synthesized with Kokoro and sent as the fake microphone. Nothing is
played on the speakers and nothing is written to disk.

Run with the Pipecat tool's Python:
  ~/.local/share/uv/tools/pipecat-ai-mcp-server/bin/python -I scripts/smoke_test.py
Exit code 0 = pass, 1 = a check failed, 2 = could not run.
"""

from __future__ import annotations

import asyncio
import fractions
import os
import re
import sys
import time
from pathlib import Path

import httpx
import numpy as np
import soxr
from aiortc import MediaStreamTrack, RTCPeerConnection, RTCSessionDescription
from av import AudioFrame
from kokoro_onnx import Kokoro
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

mcpUrl = "http://localhost:9090/mcp"
audioUrl = "http://localhost:7860"
modelsDir = Path(os.environ.get("CLAUDE_VOICE_MODELS", Path.home() / ".local/share/claude-voice/models"))
spokenPhrase = "Please run the unit tests and tell me what failed."
expectedWords = ["unit", "tests", "failed"]
sampleRate = 48000
frameSamples = sampleRate // 50  # 20 ms
# Peak level (of 32768) above which a received frame counts as speech rather than silence.
speechLevel = 500


class FakeMicrophone(MediaStreamTrack):
    """Audio track that sends silence, then one utterance once `speakNow` is set, then silence again."""

    kind = "audio"

    def __init__(self, utterance: np.ndarray):
        super().__init__()
        self.utterance = utterance
        self.speakNow = asyncio.Event()
        self.position = 0
        self.sent = 0
        self.startTime: float | None = None

    async def recv(self) -> AudioFrame:
        """Returns the next 20 ms frame, paced in real time."""
        if self.startTime is None:
            self.startTime = time.monotonic()
        delay = self.startTime + self.sent / sampleRate - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        chunk = np.zeros(frameSamples, dtype=np.int16)
        if self.speakNow.is_set() and self.position < len(self.utterance):
            piece = self.utterance[self.position:self.position + frameSamples]
            chunk[:len(piece)] = piece
            self.position += frameSamples
        frame = AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = sampleRate
        frame.pts = self.sent
        frame.time_base = fractions.Fraction(1, sampleRate)
        self.sent += frameSamples
        return frame


def synthesize(text: str) -> np.ndarray:
    """Renders text with Kokoro as 48 kHz int16 samples."""
    kokoro = Kokoro(str(modelsDir / "kokoro-v1.0.onnx"), str(modelsDir / "voices-v1.0.bin"))
    samples, rate = kokoro.create(text, voice="am_michael", speed=1.0, lang="en-us")
    return (np.clip(soxr.resample(samples, rate, sampleRate), -1, 1) * 32767).astype(np.int16)


async def countSpeech(track: MediaStreamTrack, heard: dict[str, float]) -> None:
    """Adds up the seconds of non-silent audio received from the server."""
    try:
        while True:
            frame = await track.recv()
            samples = frame.to_ndarray()
            if np.abs(samples).max() > speechLevel:
                heard["seconds"] += frame.samples / frame.sample_rate
    except Exception:
        # The track ends when the connection closes.
        return


async def waitFor(condition, seconds: float, what: str) -> None:
    """Polls a condition until it is true or raises TimeoutError naming what was awaited."""
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError(f"timed out waiting for {what}")
        await asyncio.sleep(0.1)


async def audioPageUp(client: httpx.AsyncClient) -> bool:
    """True once the audio page on localhost:7860 answers."""
    try:
        return (await client.get(f"{audioUrl}/client/")).status_code == 200
    except httpx.HTTPError:
        return False


async def connectWebRtc(client: httpx.AsyncClient, microphone: FakeMicrophone, heard: dict[str, float]) -> RTCPeerConnection:
    """Opens the WebRTC session the browser tab would open, with no ICE servers."""
    peer = RTCPeerConnection()
    peer.addTrack(microphone)
    tasks: list[asyncio.Task] = []

    @peer.on("track")
    def onTrack(track: MediaStreamTrack) -> None:
        if track.kind == "audio":
            tasks.append(asyncio.ensure_future(countSpeech(track, heard)))

    await peer.setLocalDescription(await peer.createOffer())
    await waitFor(lambda: peer.iceGatheringState == "complete", 10, "ICE gathering")
    response = await client.post(f"{audioUrl}/api/offer",
                                 json={"sdp": peer.localDescription.sdp, "type": peer.localDescription.type})
    response.raise_for_status()
    answer = response.json()
    await peer.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type=answer["type"]))
    await waitFor(lambda: peer.connectionState == "connected", 15, "the WebRTC connection")
    return peer


async def run() -> int:
    """Runs the checks in order and prints one PASS or FAIL line each."""
    failures = 0
    microphone = FakeMicrophone(synthesize(spokenPhrase))
    heard = {"seconds": 0.0}
    peer: RTCPeerConnection | None = None
    async with httpx.AsyncClient(timeout=10) as client, \
            streamablehttp_client(mcpUrl) as (readStream, writeStream, _), \
            ClientSession(readStream, writeStream) as session:
        await session.initialize()
        try:
            await session.call_tool("start", {})
            deadline = time.monotonic() + 60
            while not await audioPageUp(client):
                if time.monotonic() > deadline:
                    raise TimeoutError("timed out waiting for the audio page on localhost:7860")
                await asyncio.sleep(0.25)
            print("PASS start(): audio page is up on localhost:7860")

            peer = await connectWebRtc(client, microphone, heard)
            print("PASS WebRTC connected with no ICE servers")

            # The first speak() loads the speech models, so allow time for that.
            await asyncio.wait_for(session.call_tool("speak", {"text": "This is the voice smoke test."}), 120)
            try:
                await waitFor(lambda: heard["seconds"] >= 0.5, 60, "speech audio")
                print("PASS speak(): received speech audio")
            except TimeoutError:
                failures += 1
                print(f"FAIL speak(): only {heard['seconds']:.2f} s of audio arrived")
            # Let the reply finish so the phrase is not treated as an interruption.
            await asyncio.sleep(3)

            listening = asyncio.ensure_future(session.call_tool("listen", {}))
            await asyncio.sleep(0.5)
            startedAt = time.monotonic()
            microphone.speakNow.set()
            result = await asyncio.wait_for(listening, 60)
            elapsed = time.monotonic() - startedAt - len(microphone.utterance) / sampleRate
            transcript = " ".join(getattr(item, "text", "") for item in result.content)
            normalized = re.sub(r"[^a-z0-9 ]", "", transcript.lower())
            missing = [word for word in expectedWords if word not in normalized]
            if result.isError or missing:
                failures += 1
                print(f"FAIL listen(): heard {transcript!r}, missing {missing}")
            else:
                print(f"PASS listen(): heard {transcript.strip()!r}, {elapsed:.1f} s after the phrase ended")
        finally:
            try:
                await asyncio.wait_for(session.call_tool("stop", {}), 20)
            except Exception as error:
                print(f"smoke_test: stop() did not finish cleanly ({error!r})")
            if peer is not None:
                await peer.close()
    return 1 if failures else 0


def main() -> int:
    """Entry point: maps setup problems to exit code 2."""
    if not (modelsDir / "kokoro-v1.0.onnx").exists():
        print(f"smoke_test: Kokoro model not found in {modelsDir}; run scripts/setup.sh")
        return 2
    try:
        return asyncio.run(run())
    except TimeoutError as error:
        print(f"FAIL {error}")
        return 1
    except (httpx.HTTPError, OSError) as error:
        print(f"smoke_test: could not reach the voice server ({error!r}); run voice-up first")
        return 2


if __name__ == "__main__":
    sys.exit(main())
