"""Core async dictation controller wiring audio, Gemini Live, overlay, and paste."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from aurakey.audio import AudioCapture, PcmChunkBuffer, pcm16_rms_level
from aurakey.config import AppConfig
from aurakey.history import DictationRecord, HistoryStore
from aurakey.inserter import InsertError, TextInserter
from aurakey.overlay import StatusOverlay
from aurakey.state import DictationState, TranscriptBuffer, TranscriptSnapshot
from aurakey.transcriber import TranscriberProtocol


@dataclass(frozen=True)
class DictationResult:
    """Outcome of a single dictation session."""

    state: DictationState
    text: str
    duration_s: float
    pasted: bool
    error: str | None = None


class AuraKeyController:
    """Coordinates one live dictation session at a time."""

    def __init__(
        self,
        config: AppConfig,
        transcriber: TranscriberProtocol,
        inserter: TextInserter,
        overlay: StatusOverlay,
        history: HistoryStore,
    ) -> None:
        self.config = config
        self.transcriber = transcriber
        self.inserter = inserter
        self.overlay = overlay
        self.history = history
        self.state: DictationState = DictationState.IDLE
        self.buffer = TranscriptBuffer(mode=config.mode)

    def _emit(
        self,
        state: DictationState,
        *,
        level: float = 0.0,
        message: str = "",
    ) -> None:
        self.state = state
        self.overlay.update(
            state,
            self.buffer.snapshot(),
            level=level,
            message=message,
        )

    async def run_session(
        self,
        audio_capture: AudioCapture,
        stop_event: asyncio.Event,
        cancel_event: asyncio.Event,
        *,
        source_text: str | None = None,
    ) -> DictationResult:
        """Record until stop_event or cancel_event, then finalize and insert text."""
        self.buffer.reset()
        started_at = time.monotonic()

        max_buffer_bytes = int(
            self.config.sample_rate * 2 * self.config.pre_connect_buffer_s
        )
        pcm_queue = PcmChunkBuffer(max_bytes=max_buffer_bytes)
        audio_ready = asyncio.Event()
        loop = asyncio.get_running_loop()
        total_audio_bytes = 0
        latest_level = 0.0

        def _on_chunk(chunk: bytes) -> None:
            nonlocal total_audio_bytes, latest_level
            pcm_queue.push(chunk)
            total_audio_bytes += len(chunk)
            latest_level = pcm16_rms_level(chunk)
            loop.call_soon_threadsafe(audio_ready.set)

        self._emit(DictationState.CONNECTING, message="Listening...")
        try:
            audio_capture.start(_on_chunk)
        except Exception as exc:
            err = f"Audio start failed: {exc}"
            self._emit(DictationState.ERROR, message=err)
            return DictationResult(
                state=DictationState.ERROR,
                text="",
                duration_s=time.monotonic() - started_at,
                pasted=False,
                error=err,
            )

        turn_done = asyncio.Event()
        stop_sent = False
        session_error: str | None = None
        max_deadline = started_at + self.config.max_session_s

        try:
            async with self.transcriber.open_session(
                sample_rate=self.config.sample_rate,
                source_text=source_text,
            ) as session:
                if cancel_event.is_set():
                    self._emit(DictationState.CANCELLED, message="Cancelled")
                    return DictationResult(
                        state=DictationState.CANCELLED,
                        text="",
                        duration_s=time.monotonic() - started_at,
                        pasted=False,
                    )

                self._emit(DictationState.RECORDING, level=latest_level)

                async def _receive_loop() -> None:
                    nonlocal session_error
                    try:
                        async for event in session.receive_events():
                            if event.kind == "interim":
                                self.buffer.apply_interim(event.text)
                                if self.state == DictationState.RECORDING:
                                    self._emit(DictationState.RECORDING, level=latest_level)
                            elif event.kind == "final":
                                self.buffer.apply_final(event.text)
                                if self.state in (
                                    DictationState.RECORDING,
                                    DictationState.FINALIZING,
                                ):
                                    self._emit(self.state, level=latest_level)
                            elif event.kind == "turn_complete":
                                if stop_sent:
                                    turn_done.set()
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        session_error = str(exc)
                        turn_done.set()
                    else:
                        if stop_sent:
                            turn_done.set()

                recv_task = asyncio.create_task(_receive_loop())
                try:
                    # Stream pre-connect buffer and live chunks until stop/cancel/max time.
                    while True:
                        if cancel_event.is_set():
                            self._emit(DictationState.CANCELLED, message="Cancelled")
                            return DictationResult(
                                state=DictationState.CANCELLED,
                                text="",
                                duration_s=time.monotonic() - started_at,
                                pasted=False,
                            )

                        chunks = pcm_queue.drain()
                        for chunk in chunks:
                            await session.send_audio(chunk, self.config.sample_rate)
                        if chunks:
                            self._emit(DictationState.RECORDING, level=latest_level)

                        if stop_event.is_set() or time.monotonic() >= max_deadline:
                            break

                        audio_ready.clear()
                        try:
                            await asyncio.wait_for(audio_ready.wait(), timeout=0.05)
                        except TimeoutError:
                            pass

                    # Stop microphone and flush any final captured chunks.
                    audio_capture.stop()
                    for chunk in pcm_queue.drain():
                        await session.send_audio(chunk, self.config.sample_rate)

                    duration_s = time.monotonic() - started_at
                    min_bytes = int(self.config.sample_rate * 2 * (self.config.min_audio_ms / 1000))
                    if total_audio_bytes < min_bytes:
                        self._emit(DictationState.DONE, message="No speech")
                        return DictationResult(
                            state=DictationState.DONE,
                            text="",
                            duration_s=duration_s,
                            pasted=False,
                        )

                    self._emit(DictationState.FINALIZING, message="Cleaning...")
                    stop_sent = True
                    await session.finish_audio()

                    done_task = asyncio.create_task(turn_done.wait())
                    cancel_task = asyncio.create_task(cancel_event.wait())
                    try:
                        _done, pending = await asyncio.wait(
                            {done_task, cancel_task},
                            timeout=self.config.finalize_timeout_s,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        for task in pending:
                            task.cancel()
                    finally:
                        for task in (done_task, cancel_task):
                            if not task.done():
                                task.cancel()

                    if cancel_event.is_set():
                        self._emit(DictationState.CANCELLED, message="Cancelled")
                        return DictationResult(
                            state=DictationState.CANCELLED,
                            text="",
                            duration_s=time.monotonic() - started_at,
                            pasted=False,
                        )
                finally:
                    recv_task.cancel()
                    try:
                        await recv_task
                    except asyncio.CancelledError:
                        pass
        except Exception as exc:
            session_error = str(exc)
        finally:
            audio_capture.stop()

        duration_s = time.monotonic() - started_at
        final_text = self.buffer.best_available_text

        if session_error and not final_text:
            self._emit(DictationState.ERROR, message=session_error)
            return DictationResult(
                state=DictationState.ERROR,
                text="",
                duration_s=duration_s,
                pasted=False,
                error=session_error,
            )

        if not final_text:
            self._emit(DictationState.DONE, message="No speech")
            return DictationResult(
                state=DictationState.DONE,
                text="",
                duration_s=duration_s,
                pasted=False,
            )

        return self._insert_and_record(final_text, duration_s, partial_error=session_error)

    def _insert_and_record(
        self,
        text: str,
        duration_s: float,
        *,
        partial_error: str | None = None,
    ) -> DictationResult:
        self._emit(DictationState.PASTING, message="Pasting...")
        pasted = False
        error = partial_error
        try:
            self.inserter.insert(text)
            pasted = True
        except InsertError as exc:
            error = str(exc)
        except Exception as exc:
            error = f"Paste failed: {exc}"

        self.history.append(
            DictationRecord.create(
                text=text,
                mode=self.config.mode,
                duration_s=duration_s,
                pasted=pasted,
                model=self.config.model,
            )
        )

        if pasted:
            self._emit(DictationState.DONE, message=text)
            return DictationResult(
                state=DictationState.DONE,
                text=text,
                duration_s=duration_s,
                pasted=True,
                error=partial_error,
            )

        self._emit(DictationState.ERROR, message=error or "Paste failed")
        return DictationResult(
            state=DictationState.ERROR,
            text=text,
            duration_s=duration_s,
            pasted=False,
            error=error,
        )

    def reset_idle(self) -> None:
        self.buffer.reset()
        self.state = DictationState.IDLE
        self.overlay.update(DictationState.IDLE, TranscriptSnapshot("", ""))
