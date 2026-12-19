"""Tests for local JSONL history storage."""

from __future__ import annotations

import stat
from pathlib import Path

from aurakey.history import DictationRecord, HistoryStore


def test_history_append_list_clear_and_permissions(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    store = HistoryStore(path, enabled=True)
    store.append(DictationRecord.create("First", "SMART", 1.2, True, "gemini-transcribe-live-1"))
    store.append(DictationRecord.create("Second", "SMART", 2.4, False, "gemini-transcribe-live-1"))

    recent = store.list_recent(limit=10)
    assert [r.text for r in recent] == ["First", "Second"]
    assert recent[1].pasted is False

    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600

    store.clear()
    assert store.list_recent() == []


def test_history_disabled_writes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    store = HistoryStore(path, enabled=False)
    store.append(DictationRecord.create("Secret text", "SMART", 1.0, True, "m"))
    assert not path.exists()
