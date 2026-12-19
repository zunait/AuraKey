"""Audio capture, pre-connect PCM buffering, RMS metering, and WAV replay."""

from __future__ import annotations

import array
import math
import sys
import threading
import wave
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Protocol

from aurakey.config import ALLOWED_SAMPLE_RATES


class AudioError(RuntimeError):
    """Raised when audio capture or WAV reading fails."""


def pcm16_rms_level(pcm_bytes: bytes) -> float:
    """Return normalized RMS loudness in [0.0, 1.0] for 16-bit LE mono PCM."""
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable <= 0:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm_bytes[:usable])
    if sys.byteorder != "little":
        samples.byteswap()
    mean_sq = sum(s * s for s in samples) / len(samples)
    rms = math.sqrt(mean_sq) / 32768.0
    return min(1.0, rms)


class PcmChunkBuffer:
    """Thread-safe bounded FIFO buffer for raw PCM chunks.

    Used to hold audio captured between hotkey press and WebSocket open so the
    first spoken words are not lost.
    """

    def __init__(self, max_bytes: int) -> None:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        self._max_bytes = max_bytes
        self._chunks: deque[bytes] = deque()
        self._total_bytes = 0
        self._lock = threading.Lock()

    def push(self, chunk: bytes) -> None:
        if not chunk:
            return
        with self._lock:
            self._chunks.append(chunk)
            self._total_bytes += len(chunk)
            while self._total_bytes > self._max_bytes and self._chunks:
                dropped = self._chunks.popleft()
                self._total_bytes -= len(dropped)

    def drain(self) -> list[bytes]:
        with self._lock:
            items = list(self._chunks)
            self._chunks.clear()
            self._total_bytes = 0
            return items

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._total_bytes = 0

    @property
    def total_bytes(self) -> int:
        with self._lock:
            return self._total_bytes


class AudioCapture(Protocol):
    """Interface for microphone or test audio capture."""

    def start(self, on_chunk: Callable[[bytes], None]) -> None: ...

    def stop(self) -> None: ...


class SoundDeviceCapture:
    """Live microphone capture producing raw 16-bit LE mono PCM chunks."""

    def __init__(
        self,
        sample_rate: int = 16000,
        chunk_frames: int = 1600,
        device: int | str | None = None,
    ) -> None:
        if sample_rate not in ALLOWED_SAMPLE_RATES:
            raise AudioError(f"Unsupported sample rate: {sample_rate}")
        self.sample_rate = sample_rate
        self.chunk_frames = chunk_frames
        self.device = device
        self._stream: object | None = None

    def start(self, on_chunk: Callable[[bytes], None]) -> None:
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise AudioError(
                "sounddevice is not installed. Install desktop extras with: "
                "pip install -e '.[desktop]'"
            ) from exc

        def _callback(indata: object, _frames: int, _time_info: object, _status: object) -> None:
            on_chunk(bytes(indata))

        try:
            stream = sd.RawInputStream(
                samplerate=self.sample_rate,
                blocksize=self.chunk_frames,
                channels=1,
                dtype="int16",
                device=self.device,
                callback=_callback,
            )
            stream.start()
        except Exception as exc:
            raise AudioError(f"Failed to open microphone stream: {exc}") from exc
        self._stream = stream

    def stop(self) -> None:
        stream = self._stream
        self._stream = None
        if stream is None:
            return
        try:
            stream.stop()  # type: ignore[attr-defined]
            stream.close()  # type: ignore[attr-defined]
        except Exception:
            pass


def read_wav_info(path: Path) -> tuple[int, int, int]:
    """Return (sample_rate, channels, sample_width_bytes) for a WAV file."""
    with wave.open(str(path), "rb") as wf:
        return wf.getframerate(), wf.getnchannels(), wf.getsampwidth()


def iter_wav_pcm_chunks(path: Path, chunk_ms: int = 100) -> Iterator[tuple[bytes, int]]:
    """Yield (pcm_chunk_bytes, sample_rate) from a 16-bit mono WAV file.

    Raises AudioError if the file is not mono 16-bit PCM at 8 kHz or 16 kHz.
    """
    if not path.is_file():
        raise AudioError(f"WAV file not found: {path}")
    with wave.open(str(path), "rb") as wf:
        rate = wf.getframerate()
        channels = wf.getnchannels()
        width = wf.getsampwidth()
        if channels != 1:
            raise AudioError(f"WAV must be mono (1 channel), got {channels}.")
        if width != 2:
            raise AudioError(f"WAV must be 16-bit PCM (2 bytes/sample), got {width}.")
        if rate not in ALLOWED_SAMPLE_RATES:
            raise AudioError(
                f"WAV sample rate must be one of {ALLOWED_SAMPLE_RATES}, got {rate}."
            )
        frames_per_chunk = max(1, (rate * chunk_ms) // 1000)
        while True:
            data = wf.readframes(frames_per_chunk)
            if not data:
                break
            yield data, rate
