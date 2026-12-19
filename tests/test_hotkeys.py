"""Tests for push-to-talk, double-tap hands-free, and Escape cancel logic."""

from aurakey.hotkeys import HotkeyEvent, HotkeyStateTracker


def test_hold_push_to_talk_and_key_repeat_filter() -> None:
    t = HotkeyStateTracker(double_tap_ms=350, hold_threshold_ms=250)
    assert t.on_key_down(1.0) == HotkeyEvent.START_PTT
    assert t.on_key_down(1.1) is None  # OS key repeat ignored
    assert t.on_key_up(1.8) == HotkeyEvent.STOP_PTT
    assert t.on_key_up(1.9) is None


def test_double_tap_locks_hands_free_and_next_tap_stops() -> None:
    t = HotkeyStateTracker(double_tap_ms=350, hold_threshold_ms=250)
    assert t.on_key_down(1.00) == HotkeyEvent.START_PTT
    assert t.on_key_up(1.10) == HotkeyEvent.STOP_PTT
    assert t.on_key_down(1.25) == HotkeyEvent.LOCK_HANDS_FREE
    assert t.is_hands_free is True
    assert t.on_key_up(1.35) is None
    assert t.on_key_down(5.00) == HotkeyEvent.STOP_HANDS_FREE
    assert t.is_hands_free is False
    assert t.on_key_up(5.10) is None


def test_escape_cancels_active_session() -> None:
    t = HotkeyStateTracker()
    assert t.on_escape() is None
    assert t.on_key_down(1.0) == HotkeyEvent.START_PTT
    assert t.on_escape() == HotkeyEvent.CANCEL
    assert t.is_active is False
    assert t.on_key_up(1.5) is None
