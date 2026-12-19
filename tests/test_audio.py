"""Tests for PCM buffering, RMS metering, and WAV chunking."""

from __future__ import annotations

import struct
import wave
from pathlib import Path

import pytest

from aurakey.audio import AudioError, PcmChunkBuffer, iter_wav_pcm_chunks, pcm16_rms_level


def test_pcm_chunk_buffer_bounds_oldest_chunks() -> None:
    buf = PcmChunkBuffer(max_bytes=6)
    buf.push(b"12")
    buf.push(b"34")
    buf.push(b"56")
    buf.push(b"78")
    assert buf.total_bytes == 6
    assert buf.drain() == [b"34", b"56", b"78"]
    assert buf.total_bytes == 0


def test_pcm16_rms_level() -> None:
    silence = b"\x00\x00" * 100
    assert pcm16_rms_level(silence) == 0.0
    loud = struct.pack("<100h", *([16384] * 100))
    level = pcm16_rms_level(loud)
    assert 0.49 < level < 0.51


def test_iter_wav_pcm_chunks_valid_and_invalid(tmp_path: Path) -> None:
    valid_wav = tmp_path / "ok.wav"
    with wave.open(str(valid_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x01\x00" * 3200)

    chunks = list(iter_wav_pcm_chunks(valid_wav, chunk_ms=100))
    assert len(chunks) == 2
    assert all(rate == 16000 and len(data) == 3200 for data, rate in chunks)

    bad_wav = tmp_path / "stereo.wav"
    with wave.open(str(bad_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 100)

    with pytest.raises(AudioError):
        list(iter_wav_pcm_chunks(bad_wav))
