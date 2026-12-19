"""Gemini Live API transcription client (gemini-transcribe-live-1) and mock client."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal, Protocol

from aurakey.config import MAX_SOURCE_TEXT_BYTES, AppConfig, ConfigError, get_api_key

TranscriptKind = Literal["interim", "final", "turn_complete"]


@dataclass(frozen=True)
class TranscriptEvent:
    """Normalized event emitted by any live transcription backend."""

    kind: TranscriptKind
    text: str = ""
    finished: bool = False
    language_code: str | None = None


class TranscriptionError(RuntimeError):
    """Raised when opening or streaming a transcription session fails."""


class LiveSessionProtocol(Protocol):
    """Active bidirectional transcription session."""

    async def send_audio(self, pcm_bytes: bytes, sample_rate: int) -> None: ...

    async def finish_audio(self) -> None: ...

    def receive_events(self) -> AsyncIterator[TranscriptEvent]: ...


class TranscriberProtocol(Protocol):
    """Factory for live transcription sessions."""

    def open_session(
        self,
        *,
        sample_rate: int,
        source_text: str | None = None,
    ) -> AsyncIterator[LiveSessionProtocol]: ...


def build_live_config(cfg: AppConfig, *, source_text: str | None = None) -> object:
    """Build google.genai.types.LiveConnectConfig for gemini-transcribe-live-1.

    Note: In SMART mode, word_timestamp and diarization are incompatible and
    must remain unset.
    """
    from google.genai import types

    if source_text is not None:
        encoded = source_text.encode("utf-8")
        if len(encoded) > MAX_SOURCE_TEXT_BYTES:
            raise ConfigError(
                f"source_text exceeds {MAX_SOURCE_TEXT_BYTES} bytes limit."
            )

    audio_cfg = types.AudioTranscriptionConfig(
        mode=types.AudioTranscriptionConfigMode(cfg.mode),
        language_codes=list(cfg.language_codes) if cfg.language_codes else None,
        custom_vocabulary=list(cfg.custom_vocabulary) if cfg.custom_vocabulary else None,
        source_text=source_text,
    )
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.TEXT],
        input_audio_transcription=audio_cfg,
    )


def extract_events_from_server_response(response: object) -> list[TranscriptEvent]:
    """Extract normalized TranscriptEvent items from a LiveServerMessage."""
    server_content = getattr(response, "server_content", None)
    if server_content is None:
        return []

    events: list[TranscriptEvent] = []

    interim = getattr(server_content, "interim_input_transcription", None)
    if interim is not None and getattr(interim, "text", None):
        events.append(
            TranscriptEvent(
                kind="interim",
                text=str(interim.text),
                finished=bool(getattr(interim, "finished", False)),
                language_code=getattr(interim, "language_code", None),
            )
        )

    final = getattr(server_content, "input_transcription", None)
    if final is not None and getattr(final, "text", None):
        events.append(
            TranscriptEvent(
                kind="final",
                text=str(final.text),
                finished=bool(getattr(final, "finished", False)),
                language_code=getattr(final, "language_code", None),
            )
        )

    if getattr(server_content, "turn_complete", False):
        events.append(TranscriptEvent(kind="turn_complete"))

    return events


class _GeminiLiveSession:
    def __init__(self, sdk_session: object) -> None:
        self._sdk_session = sdk_session

    async def send_audio(self, pcm_bytes: bytes, sample_rate: int) -> None:
        from google.genai import types

        await self._sdk_session.send_realtime_input(  # type: ignore[attr-defined]
            audio=types.Blob(
                data=pcm_bytes,
                mime_type=f"audio/pcm;rate={sample_rate}",
            )
        )

    async def finish_audio(self) -> None:
        await self._sdk_session.send_realtime_input(audio_stream_end=True)  # type: ignore[attr-defined]

    async def receive_events(self) -> AsyncIterator[TranscriptEvent]:
        async for response in self._sdk_session.receive():  # type: ignore[attr-defined]
            for event in extract_events_from_server_response(response):
                yield event


class GeminiLiveTranscriber:
    """Streams raw 16-bit LE mono PCM to gemini-transcribe-live-1 over v1beta."""

    def __init__(self, cfg: AppConfig, api_key: str | None = None) -> None:
        self.cfg = cfg
        self._api_key = api_key

    @asynccontextmanager
    async def open_session(
        self,
        *,
        sample_rate: int | None = None,
        source_text: str | None = None,
    ) -> AsyncIterator[_GeminiLiveSession]:
        del sample_rate  # Mime type carries the per-chunk sample rate.
        from google import genai

        key = self._api_key if self._api_key is not None else get_api_key()
        client = genai.Client(
            api_key=key,
            http_options={"api_version": self.cfg.api_version},
        )
        live_config = build_live_config(self.cfg, source_text=source_text)
        try:
            async with client.aio.live.connect(
                model=self.cfg.model,
                config=live_config,
            ) as sdk_session:
                yield _GeminiLiveSession(sdk_session)
        except Exception as exc:
            raise TranscriptionError(f"Gemini Live session failed: {exc}") from exc


class _MockLiveSession:
    """Deterministic fake session for --dry-run and unit tests."""

    def __init__(
        self,
        *,
        interim_steps: list[str],
        final_text: str,
        emit_delay_s: float,
    ) -> None:
        self._interim_steps = interim_steps
        self._final_text = final_text
        self._emit_delay_s = emit_delay_s
        self._queue: asyncio.Queue[TranscriptEvent | None] = asyncio.Queue()
        self._chunks_seen = 0
        self.sent_audio_bytes = 0
        self.finished_called = False

    async def send_audio(self, pcm_bytes: bytes, sample_rate: int) -> None:
        del sample_rate
        self.sent_audio_bytes += len(pcm_bytes)
        idx = self._chunks_seen
        self._chunks_seen += 1
        if idx < len(self._interim_steps):
            await self._queue.put(
                TranscriptEvent(kind="interim", text=self._interim_steps[idx])
            )

    async def finish_audio(self) -> None:
        self.finished_called = True
        if self._emit_delay_s > 0:
            await asyncio.sleep(self._emit_delay_s)
        if self._final_text:
            await self._queue.put(
                TranscriptEvent(kind="final", text=self._final_text, finished=True)
            )
        await self._queue.put(TranscriptEvent(kind="turn_complete"))
        await self._queue.put(None)

    async def receive_events(self) -> AsyncIterator[TranscriptEvent]:
        while True:
            item = await self._queue.get()
            if item is None:
                return
            yield item


class MockTranscriber:
    """Offline mock transcriber implementing the same session protocol."""

    def __init__(
        self,
        *,
        interim_steps: list[str] | None = None,
        final_text: str = "Hello, this is a mock smart transcript.",
        emit_delay_s: float = 0.02,
        connect_delay_s: float = 0.0,
        fail_on_connect: Exception | None = None,
    ) -> None:
        self.interim_steps = (
            interim_steps
            if interim_steps is not None
            else ["um hello", "um hello this is", "um hello this is a mock"]
        )
        self.final_text = final_text
        self.emit_delay_s = emit_delay_s
        self.connect_delay_s = connect_delay_s
        self.fail_on_connect = fail_on_connect
        self.last_session: _MockLiveSession | None = None
        self.last_source_text: str | None = None

    @asynccontextmanager
    async def open_session(
        self,
        *,
        sample_rate: int | None = None,
        source_text: str | None = None,
    ) -> AsyncIterator[_MockLiveSession]:
        del sample_rate
        self.last_source_text = source_text
        if self.connect_delay_s > 0:
            await asyncio.sleep(self.connect_delay_s)
        if self.fail_on_connect is not None:
            raise self.fail_on_connect
        session = _MockLiveSession(
            interim_steps=self.interim_steps,
            final_text=self.final_text,
            emit_delay_s=self.emit_delay_s,
        )
        self.last_session = session
        yield session
