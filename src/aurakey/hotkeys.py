"""Global hotkey state logic and pynput adapter.

Gesture model:
- Hold hotkey -> push-to-talk (release stops and pastes)
- Double-tap hotkey -> hands-free toggle (next tap stops and pastes)
- Press Esc while active -> cancel without pasting
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from enum import StrEnum


class HotkeyEvent(StrEnum):
    """High-level events emitted by HotkeyStateTracker."""

    START_PTT = "start_ptt"
    STOP_PTT = "stop_ptt"
    LOCK_HANDS_FREE = "lock_hands_free"
    STOP_HANDS_FREE = "stop_hands_free"
    CANCEL = "cancel"


class HotkeyStateTracker:
    """Pure, deterministic tracker for hold vs double-tap vs Esc cancel."""

    def __init__(self, double_tap_ms: int = 350, hold_threshold_ms: int = 250) -> None:
        self.double_tap_s = double_tap_ms / 1000.0
        self.hold_threshold_s = hold_threshold_ms / 1000.0
        self._is_down = False
        self._active = False
        self._hands_free = False
        self._press_time = 0.0
        self._last_tap_release_time = 0.0

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def is_hands_free(self) -> bool:
        return self._hands_free

    def reset(self) -> None:
        """Reset active recording state (e.g., after external error or stop)."""
        self._active = False
        self._hands_free = False

    def on_key_down(self, now: float) -> HotkeyEvent | None:
        """Handle hotkey press. Filters OS key-repeat events."""
        if self._is_down:
            return None
        self._is_down = True
        self._press_time = now

        if self._hands_free:
            self._hands_free = False
            self._active = False
            self._last_tap_release_time = 0.0
            return HotkeyEvent.STOP_HANDS_FREE

        if (
            self._last_tap_release_time > 0.0
            and (now - self._last_tap_release_time) <= self.double_tap_s
        ):
            self._hands_free = True
            self._active = True
            self._last_tap_release_time = 0.0
            return HotkeyEvent.LOCK_HANDS_FREE

        self._active = True
        return HotkeyEvent.START_PTT

    def on_key_up(self, now: float) -> HotkeyEvent | None:
        """Handle hotkey release."""
        if not self._is_down:
            return None
        self._is_down = False

        if self._hands_free or not self._active:
            return None

        held_s = now - self._press_time
        if held_s < self.hold_threshold_s:
            # Record tap release so a fast second press can lock hands-free mode.
            self._last_tap_release_time = now
        else:
            self._last_tap_release_time = 0.0

        self._active = False
        return HotkeyEvent.STOP_PTT

    def on_escape(self) -> HotkeyEvent | None:
        """Handle Escape key press to cancel active recording."""
        if not self._active and not self._hands_free:
            return None
        self._active = False
        self._hands_free = False
        self._last_tap_release_time = 0.0
        return HotkeyEvent.CANCEL


class HotkeyError(RuntimeError):
    """Raised when global hotkey listener cannot start."""


def _matches_key(key: object, target_name: str) -> bool:
    """Compare a pynput key object against a normalized name like 'ctrl_r'."""
    name = getattr(key, "name", None)
    if isinstance(name, str) and name.lower() == target_name:
        return True
    char = getattr(key, "char", None)
    if isinstance(char, str) and char.lower() == target_name:
        return True
    return False


class PynputHotkeyListener:
    """Global keyboard listener backed by pynput (lazy import)."""

    def __init__(
        self,
        hotkey: str,
        on_event: Callable[[HotkeyEvent], None],
        double_tap_ms: int = 350,
        hold_threshold_ms: int = 250,
    ) -> None:
        self.hotkey = hotkey.strip().lower()
        self._on_event = on_event
        self._tracker = HotkeyStateTracker(
            double_tap_ms=double_tap_ms,
            hold_threshold_ms=hold_threshold_ms,
        )
        self._lock = threading.Lock()
        self._listener: object | None = None

    def reset_state(self) -> None:
        with self._lock:
            self._tracker.reset()

    def start(self) -> None:
        try:
            from pynput import keyboard
        except ImportError as exc:
            raise HotkeyError(
                "pynput is not installed. Install desktop extras with: "
                "pip install -e '.[desktop]'"
            ) from exc

        def _on_press(key: object) -> None:
            event: HotkeyEvent | None = None
            with self._lock:
                if key == keyboard.Key.esc:
                    event = self._tracker.on_escape()
                elif _matches_key(key, self.hotkey):
                    event = self._tracker.on_key_down(time.monotonic())
            if event is not None:
                self._on_event(event)

        def _on_release(key: object) -> None:
            event: HotkeyEvent | None = None
            with self._lock:
                if _matches_key(key, self.hotkey):
                    event = self._tracker.on_key_up(time.monotonic())
            if event is not None:
                self._on_event(event)

        try:
            listener = keyboard.Listener(on_press=_on_press, on_release=_on_release)
            listener.start()
        except Exception as exc:
            raise HotkeyError(f"Failed to start global hotkey listener: {exc}") from exc
        self._listener = listener

    def stop(self) -> None:
        listener = self._listener
        self._listener = None
        if listener is not None:
            listener.stop()  # type: ignore[attr-defined]
