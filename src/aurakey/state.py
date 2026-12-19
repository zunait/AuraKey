"""Dictation state machine and SMART/VERBATIM transcript buffer."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from aurakey.config import TranscriptionMode


class DictationState(StrEnum):
    """High-level states shown by the controller and status overlay."""

    IDLE = "idle"
    CONNECTING = "connecting"
    RECORDING = "recording"
    FINALIZING = "finalizing"
    PASTING = "pasting"
    DONE = "done"
    CANCELLED = "cancelled"
    ERROR = "error"


@dataclass(frozen=True)
class TranscriptSnapshot:
    """Immutable view of transcript state for UI rendering."""

    final_text: str
    interim_text: str

    @property
    def display_text(self) -> str:
        """Combined text to show inside the floating pill."""
        if self.final_text and self.interim_text:
            sep = "" if self.final_text.endswith((" ", "\n")) else " "
            return f"{self.final_text}{sep}{self.interim_text}"
        return self.final_text or self.interim_text


class TranscriptBuffer:
    """Maintains transcript text according to Gemini Live API rules.

    CRITICAL INVARIANT:
    - In SMART mode, finalized `input_transcription` payloads are CUMULATIVE
      replacements for the active session. Replace `final_text`; never append.
    - In VERBATIM mode, finalized `input_transcription` payloads are isolated
      turn segments. Append them with spacing.
    - In both modes, `interim_input_transcription` is a transient partial view
      and is cleared when a finalized update arrives.
    """

    def __init__(self, mode: TranscriptionMode = "SMART") -> None:
        self.mode: TranscriptionMode = mode
        self._final_text: str = ""
        self._interim_text: str = ""

    def reset(self) -> None:
        """Clear both finalized and interim buffers."""
        self._final_text = ""
        self._interim_text = ""

    def apply_interim(self, text: str) -> TranscriptSnapshot:
        """Store the latest transient partial hypothesis."""
        self._interim_text = text.strip()
        return self.snapshot()

    def apply_final(self, text: str) -> TranscriptSnapshot:
        """Apply a finalized turn transcript using mode-specific semantics."""
        cleaned = text.strip()
        self._interim_text = ""
        if self.mode == "SMART":
            # Cumulative replacement: handles cleanup, self-corrections, and voice edits.
            if cleaned:
                self._final_text = cleaned
        else:
            if cleaned:
                if self._final_text:
                    self._final_text = f"{self._final_text} {cleaned}"
                else:
                    self._final_text = cleaned
        return self.snapshot()

    @property
    def final_text(self) -> str:
        return self._final_text

    @property
    def interim_text(self) -> str:
        return self._interim_text

    @property
    def best_available_text(self) -> str:
        """Return finalized text if present, otherwise fallback to interim text."""
        return self._final_text or self._interim_text

    def snapshot(self) -> TranscriptSnapshot:
        return TranscriptSnapshot(final_text=self._final_text, interim_text=self._interim_text)
