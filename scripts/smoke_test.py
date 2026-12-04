"""End-to-end check of the voice loop with no browser and no microphone.

Acts as both sides of a session against the running server (start it with voice-up):
  1. calls the MCP tools on localhost:9090 the way Claude Code does
  2. connects to localhost:7860 over WebRTC the way the browser tab does
  3. checks that speak() produces audible audio and that listen() returns a spoken phrase
  4. checks the patched-in features: the voice state flags, the flag that lets speech interrupt a
     task, mic mute, and that stop() drops speech nobody listened to
  5. when the server runs speech synthesis on cuda, checks that Kokoro did not fall back to the CPU

The spoken phrases are synthesized with Kokoro and sent as the fake microphone. Nothing is
played on the speakers. The only files touched are the empty flag files in ~/.cache/claude-voice,
and the mute flag is removed again.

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
from typing import NamedTuple

import httpx
import numpy as np
import onnxruntime
import soxr
from aiortc import MediaStreamTrack, RTCPeerConnection, RTCSessionDescription
from av import AudioFrame
from kokoro_onnx import Kokoro
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

mcpUrl = "http://localhost:9090/mcp"
audioUrl = "http://localhost:7860"
modelsDir = Path(os.environ.get("CLAUDE_VOICE_MODELS", Path.home() / ".local/share/claude-voice/models"))
stateDir = Path.home() / ".cache/claude-voice"
# One phrase per check: the server drops a phrase it already heard in the last 15 s.
class Phrase(NamedTuple):
    """A sentence for the fake microphone and the words its transcript must contain."""
    text: str
    words: list[str]


listenPhrase = Phrase("Please run the unit tests and tell me what failed.", ["unit", "tests", "failed"])
interruptPhrase = Phrase("Stop that and open the read me file instead.", ["stop", "open", "file"])
mutedPhrase = "This sentence is spoken while the microphone is muted."
unheardPhrase = "Nobody listens to this sentence before voice stops."
sampleRate = 48000
frameSamples = sampleRate // 50  # 20 ms
# Peak level (of 32768) above which a received frame counts as speech rather than silence.
speechLevel = 500


class FakeMicrophone(MediaStreamTrack):
    """Audio track that sends silence, and plays an utterance each time `say` is called."""

    kind = "audio"

    def __init__(self):
        super().__init__()
        self.utterance = np.zeros(0, dtype=np.int16)
        self.position = 0
        self.sent = 0
        self.startTime: float | None = None

    def say(self, utterance: np.ndarray) -> None:
        """Starts playing an utterance from its beginning."""
        self.utterance = utterance
        self.position = 0

    @property
    def seconds(self) -> float:
        """Length of the current utterance."""
        return len(self.utterance) / sampleRate

    async def recv(self) -> AudioFrame:
        """Returns the next 20 ms frame, paced in real time."""
        if self.startTime is None:
            self.startTime = time.monotonic()
        delay = self.startTime + self.sent / sampleRate - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        chunk = np.zeros(frameSamples, dtype=np.int16)
        if self.position < len(self.utterance):
            piece = self.utterance[self.position:self.position + frameSamples]
            chunk[:len(piece)] = piece
            self.position += frameSamples
        frame = AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = sampleRate
        frame.pts = self.sent
        frame.time_base = fractions.Fraction(1, sampleRate)
        self.sent += frameSamples
        return frame


def synthesize(kokoro: Kokoro, text: str) -> np.ndarray:
    """Renders text with Kokoro as 48 kHz int16 samples."""
    samples, rate = kokoro.create(text, voice="am_michael", speed=1.0, lang="en-us")
    return (np.clip(soxr.resample(samples, rate, sampleRate), -1, 1) * 32767).astype(np.int16)


def serverTtsDevice() -> str | None:
    """CLAUDE_VOICE_TTS_DEVICE in the running server's environment, as voice-up resolved it. A server started
    without it runs Kokoro on the CPU. None when the PID file or the environment cannot be read."""
    try:
        pid = (stateDir / "pipecat.pid").read_text().strip()
        environ = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except (OSError, ValueError):
        return None
    for entry in environ:
        if entry.startswith(b"CLAUDE_VOICE_TTS_DEVICE="):
            return entry.split(b"=", 1)[1].decode(errors="replace")
    return "cpu"


def flagSet(name: str) -> bool:
    """True while the voice server's flag file of that name exists."""
    return (stateDir / name).exists()


def transcriptOf(result) -> str:
    """Joins the text items of an MCP tool result."""
    return " ".join(getattr(item, "text", "") for item in result.content)


def missingWords(transcript: str, words: list[str]) -> list[str]:
    """Returns the expected words that the transcript lacks, ignoring case and punctuation."""
    normalized = re.sub(r"[^a-z0-9 ]", "", transcript.lower())
    return [word for word in words if word not in normalized]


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


def check(passed: bool, what: str) -> int:
    """Prints one PASS or FAIL line and returns the number of failures it adds."""
    print(f"{'PASS' if passed else 'FAIL'} {what}")
    return 0 if passed else 1


async def waitForFlag(name: str, wanted: bool, seconds: float) -> bool:
    """Waits until a flag file exists (or is gone); False when that does not happen in time."""
    try:
        await waitFor(lambda: flagSet(name) == wanted, seconds, name)
        return True
    except TimeoutError:
        return False


async def run() -> int:
    """Runs the checks in order and prints one PASS or FAIL line each."""
    failures = 0
    # The phrases are made on the CPU. Kokoro's default provider list asks for TensorRT first on GPU installs.
    phraseSession = onnxruntime.InferenceSession(str(modelsDir / "kokoro-v1.0.onnx"), providers=["CPUExecutionProvider"])
    kokoro = Kokoro.from_session(phraseSession, str(modelsDir / "voices-v1.0.bin"))
    ttsDevice = serverTtsDevice()
    print(f"INFO speech synthesis device of the running server: {ttsDevice or 'unknown'}")
    listenAudio = synthesize(kokoro, listenPhrase.text)
    interruptAudio = synthesize(kokoro, interruptPhrase.text)
    mutedAudio = synthesize(kokoro, mutedPhrase)
    unheardAudio = synthesize(kokoro, unheardPhrase)
    microphone = FakeMicrophone()
    heard = {"seconds": 0.0}
    peer: RTCPeerConnection | None = None
    stopped = False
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

            # The voice pipeline starts once the audio client connects, and loads the speech models.
            failures += check(await waitForFlag("active", True, 120), "voice state: active flag set after start()")

            # The first speak() can still be loading the speech models, so allow time for that.
            await asyncio.wait_for(session.call_tool("speak", {"text": "This is the voice smoke test."}), 120)
            spoke = await waitForFlag("speaking", True, 60)
            try:
                await waitFor(lambda: heard["seconds"] >= 0.5, 60, "speech audio")
                print("PASS speak(): received speech audio")
            except TimeoutError:
                failures += 1
                print(f"FAIL speak(): only {heard['seconds']:.2f} s of audio arrived")
            # Let the reply finish so the phrase is not treated as an interruption.
            spoke = spoke and await waitForFlag("speaking", False, 30)
            failures += check(spoke, "voice state: speaking flag set while Claude's voice plays, then cleared")
            if ttsDevice is None:
                failures += check(False, "speech synthesis: the server's device cannot be read from its PID file and environment")
            elif ttsDevice == "cuda":
                failures += check(not flagSet("tts-cpu-fallback"), "speech synthesis: Kokoro runs on cuda with no CPU fallback")
            await asyncio.sleep(1)

            listening = asyncio.ensure_future(session.call_tool("listen", {}))
            failures += check(await waitForFlag("listening", True, 10), "voice state: listening flag set while listen() waits")
            startedAt = time.monotonic()
            microphone.say(listenAudio)
            result = await asyncio.wait_for(listening, 60)
            elapsed = time.monotonic() - startedAt - microphone.seconds
            transcript = transcriptOf(result)
            missing = missingWords(transcript, listenPhrase.words)
            if result.isError or missing:
                failures += 1
                print(f"FAIL listen(): heard {transcript!r}, missing {missing}")
            else:
                print(f"PASS listen(): heard {transcript.strip()!r}, {elapsed:.1f} s after the phrase ended")
            failures += check(await waitForFlag("listening", False, 5) and not flagSet("pending"),
                                    "voice state: listening and pending flags cleared after listen() returns")

            # Speech while Claude works: nobody is in listen(), so the server must raise the pending flag.
            microphone.say(interruptAudio)
            failures += check(await waitForFlag("pending", True, microphone.seconds + 30),
                                    "interrupt: speech during a task sets the pending flag")
            result = await asyncio.wait_for(session.call_tool("listen", {}), 30)
            transcript = transcriptOf(result)
            missing = missingWords(transcript, interruptPhrase.words)
            failures += check(not result.isError and not missing and await waitForFlag("pending", False, 5),
                                    f"interrupt: the next listen() returned {transcript.strip()!r} and cleared the flag")

            # Mic mute: with the mute flag set, the same kind of speech must leave no trace.
            (stateDir / "muted").touch()
            await asyncio.sleep(0.5)
            microphone.say(mutedAudio)
            await asyncio.sleep(microphone.seconds + 6)
            failures += check(not flagSet("pending"), "mute: speech with the mute flag set is not heard or queued")
            (stateDir / "muted").unlink(missing_ok=True)
            await asyncio.sleep(0.5)

            # Privacy mode ends with stop(): speech nobody listened to must be dropped with its flag.
            microphone.say(unheardAudio)
            queued = await waitForFlag("pending", True, microphone.seconds + 30)
            failures += check(queued, "mute: speech is heard again after unmuting")
            await asyncio.wait_for(session.call_tool("stop", {}), 20)
            stopped = True
            await asyncio.sleep(0.5)
            leftover = [name for name in ("pending", "active", "listening", "speaking") if flagSet(name)]
            failures += check(not leftover, f"stop(): unheard speech dropped and state flags cleared (left: {leftover or 'none'})")
            # Privacy latch: upstream speak() and listen() would restart the pipeline, and the mic, on their own.
            await asyncio.wait_for(session.call_tool("speak", {"text": "This must stay silent."}), 20)
            latched = await asyncio.wait_for(session.call_tool("listen", {}), 20)
            await asyncio.sleep(2)
            latchText = " ".join(getattr(item, "text", "") for item in latched.content)
            failures += check("Voice is off" in latchText and not flagSet("active") and not flagSet("speaking"),
                              "stop(): speak() and listen() do not turn voice back on")
        finally:
            (stateDir / "muted").unlink(missing_ok=True)
            if not stopped:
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
    if flagSet("muted"):
        print("smoke_test: the mic is muted, so the server would hear nothing; run voice-mute off first")
        return 2
    try:
        transport = (stateDir / "transport").read_text().split()[0]
    except (OSError, IndexError):
        transport = "browser"
    if transport != "browser":
        print(f"smoke_test: the voice server runs {transport} audio, and this test needs the browser transport; "
              "run CLAUDE_VOICE_TRANSPORT=browser voice-up first")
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
