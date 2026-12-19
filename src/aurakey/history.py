"""Local JSONL dictation history store with opt-in toggle and safe permissions."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path


@dataclass(frozen=True)
class DictationRecord:
    """Single saved dictation entry (contains text only, never audio or keys)."""

    timestamp: str
    text: str
    mode: str
    duration_s: float
    pasted: bool
    model: str

    @classmethod
    def create(
        cls,
        text: str,
        mode: str,
        duration_s: float,
        pasted: bool,
        model: str,
    ) -> DictationRecord:
        return cls(
            timestamp=datetime.now(UTC).isoformat(),
            text=text,
            mode=mode,
            duration_s=round(duration_s, 2),
            pasted=pasted,
            model=model,
        )


class HistoryStore:
    """Append-only local JSONL store for recent dictations."""

    def __init__(self, path: Path, enabled: bool = True) -> None:
        self.path = path
        self.enabled = enabled

    def append(self, record: DictationRecord) -> None:
        if not self.enabled or not record.text.strip():
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(asdict(record), ensure_ascii=False) + "\n"
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)

    def list_recent(self, limit: int = 20) -> list[DictationRecord]:
        if limit <= 0 or not self.path.is_file():
            return []
        lines = [
            line.strip()
            for line in self.path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        records: list[DictationRecord] = []
        for raw in lines[-limit:]:
            data = json.loads(raw)
            records.append(
                DictationRecord(
                    timestamp=str(data["timestamp"]),
                    text=str(data["text"]),
                    mode=str(data.get("mode", "SMART")),
                    duration_s=float(data.get("duration_s", 0.0)),
                    pasted=bool(data.get("pasted", False)),
                    model=str(data.get("model", "")),
                )
            )
        return records

    def clear(self) -> None:
        if self.path.is_file():
            self.path.unlink()
