"""End-to-end async controller tests using MockTranscriber and fakes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

from aurakey.config import AppConfig
from aurakey.controller import AuraKeyController
from aurakey.history import HistoryStore
from aurakey.inserter import InsertError
from aurakey.state import DictationState, TranscriptSnapshot
from aurakey.transcriber import MockTranscriber


class _FakeCapture:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self._on_chunk: Callable[[bytes], None] | None = None
        self.stopped = False

    def start(self, on_chunk: Callable[[bytes], None]) -> None:
        self._on_chunk = on_chunk
        for chunk in self._chunks:
            on_chunk(chunk)

    def stop(self) -> None:
        self.stopped = True


class _FakeInserter:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.inserted: list[str] = []

    def insert(self, text: str) -> None:
        if self.fail:
            raise InsertError("Simulated paste failure")
        self.inserted.append(text)


class _FakeOverlay:
    def __init__(self) -> None:
        self.states: list[DictationState] = []

    def update(
        self,
        state: DictationState,
        transcript: TranscriptSnapshot,
        *,
        level: float = 0.0,
        message: str = "",
    ) -> None:
        del transcript, level, message
        self.states.append(state)

    def close(self) -> None:
        pass


def _make_controller(
    tmp_path: Path,
    *,
    transcriber: MockTranscriber | None = None,
    fail_insert: bool = False,
) -> tuple[AuraKeyController, _FakeInserter, _FakeOverlay, HistoryStore, MockTranscriber]:
    cfg = AppConfig(
        mode="SMART",
        min_audio_ms=50,
        finalize_timeout_s=1.0,
        history_path=tmp_path / "history.jsonl",
    )
    mock = transcriber or MockTranscriber()
    inserter = _FakeInserter(fail=fail_insert)
    overlay = _FakeOverlay()
    history = HistoryStore(cfg.history_path, enabled=True)
    controller = AuraKeyController(cfg, mock, inserter, overlay, history)
    return controller, inserter, overlay, history, mock


def test_happy_path_buffers_pre_connect_audio_and_pastes_final(tmp_path: Path) -> None:
    mock = MockTranscriber(
        interim_steps=["um hello", "um hello world"],
        final_text="Hello world.",
        connect_delay_s=0.03,
        emit_delay_s=0.01,
    )
    controller, inserter, overlay, history, mock = _make_controller(tmp_path, transcriber=mock)
    chunk = b"\x10\x00" * 1600  # 100 ms at 16 kHz
    capture = _FakeCapture([chunk, chunk])
    stop = asyncio.Event()
    cancel = asyncio.Event()
    stop.set()

    result = asyncio.run(controller.run_session(capture, stop, cancel))
    assert result.state == DictationState.DONE
    assert result.text == "Hello world."
    assert result.pasted is True
    assert inserter.inserted == ["Hello world."]
    assert capture.stopped is True
    assert mock.last_session is not None
    # Pre-connect buffered chunks were flushed completely.
    assert mock.last_session.sent_audio_bytes == len(chunk) * 2
    assert mock.last_session.finished_called is True
    assert [r.text for r in history.list_recent()] == ["Hello world."]
    assert DictationState.CONNECTING in overlay.states
    assert DictationState.FINALIZING in overlay.states


def test_escape_cancels_without_pasting(tmp_path: Path) -> None:
    controller, inserter, _overlay, history, _mock = _make_controller(tmp_path)
    capture = _FakeCapture([b"\x01\x00" * 1600])
    stop = asyncio.Event()
    cancel = asyncio.Event()
    cancel.set()

    result = asyncio.run(controller.run_session(capture, stop, cancel))
    assert result.state == DictationState.CANCELLED
    assert inserter.inserted == []
    assert history.list_recent() == []


def test_too_short_audio_skips_paste(tmp_path: Path) -> None:
    controller, inserter, _overlay, _history, _mock = _make_controller(tmp_path)
    capture = _FakeCapture([b"\x00\x00" * 10])  # < 50 ms
    stop = asyncio.Event()
    cancel = asyncio.Event()
    stop.set()

    result = asyncio.run(controller.run_session(capture, stop, cancel))
    assert result.state == DictationState.DONE
    assert result.text == ""
    assert inserter.inserted == []


def test_paste_failure_saves_transcript_in_history(tmp_path: Path) -> None:
    controller, _inserter, _overlay, history, _mock = _make_controller(tmp_path, fail_insert=True)
    capture = _FakeCapture([b"\x01\x00" * 1600])
    stop = asyncio.Event()
    cancel = asyncio.Event()
    stop.set()

    result = asyncio.run(controller.run_session(capture, stop, cancel))
    assert result.state == DictationState.ERROR
    assert result.pasted is False
    assert result.text == "Hello, this is a mock smart transcript."
    saved = history.list_recent()
    assert len(saved) == 1
    assert saved[0].pasted is False


def test_connect_error_reports_error_cleanly(tmp_path: Path) -> None:
    mock = MockTranscriber(fail_on_connect=RuntimeError("network down"))
    controller, inserter, _overlay, _history, _mock = _make_controller(tmp_path, transcriber=mock)
    capture = _FakeCapture([b"\x01\x00" * 1600])
    stop = asyncio.Event()
    cancel = asyncio.Event()

    result = asyncio.run(controller.run_session(capture, stop, cancel))
    assert result.state == DictationState.ERROR
    assert "network down" in (result.error or "")
    assert inserter.inserted == []
