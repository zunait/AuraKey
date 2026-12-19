"""Tests for TranscriptBuffer and state invariants."""

from aurakey.state import TranscriptBuffer


def test_smart_mode_replaces_cumulative_transcript() -> None:
    buf = TranscriptBuffer(mode="SMART")
    snap = buf.apply_interim("um meet at three")
    assert snap.display_text == "um meet at three"

    snap = buf.apply_final("Meet at 3.")
    assert snap.final_text == "Meet at 3."
    assert snap.interim_text == ""

    # Second SMART turn returns the full updated session text, not a delta.
    snap = buf.apply_final("Meet at 4 instead.")
    assert snap.final_text == "Meet at 4 instead."
    assert "3" not in snap.final_text


def test_smart_mode_clears_interim_on_final() -> None:
    buf = TranscriptBuffer(mode="SMART")
    buf.apply_interim("um raw words")
    snap = buf.apply_final("Clean words.")
    assert snap.display_text == "Clean words."


def test_verbatim_mode_appends_turns() -> None:
    buf = TranscriptBuffer(mode="VERBATIM")
    buf.apply_final("First sentence.")
    snap = buf.apply_final("Second sentence.")
    assert snap.final_text == "First sentence. Second sentence."


def test_best_available_text_falls_back_to_interim() -> None:
    buf = TranscriptBuffer(mode="SMART")
    buf.apply_interim("partial speech")
    assert buf.best_available_text == "partial speech"
    buf.apply_final("Final speech.")
    assert buf.best_available_text == "Final speech."


def test_display_text_joins_final_and_interim() -> None:
    buf = TranscriptBuffer(mode="SMART")
    buf.apply_final("First line.")
    snap = buf.apply_interim("second line")
    assert snap.display_text == "First line. second line"
