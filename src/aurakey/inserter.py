"""Text insertion via clipboard save -> copy -> paste -> restore."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from typing import Protocol


class InsertError(RuntimeError):
    """Raised when text cannot be pasted into the active application."""


class TextInserter(Protocol):
    """Inserts final transcript text into the user's target destination."""

    def insert(self, text: str) -> None: ...


class StdoutTextInserter:
    """Prints final transcript text to stdout (used in CLI and file modes)."""

    def insert(self, text: str) -> None:
        print(text, flush=True)


def detect_display_session() -> str:
    """Return one of: macos, windows, wayland, x11, headless."""
    if sys.platform == "darwin":
        return "macos"
    if sys.platform == "win32":
        return "windows"
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return "headless"


def _copy_clipboard(text: str, session_type: str) -> None:
    if session_type == "macos" and shutil.which("pbcopy"):
        subprocess.run(["pbcopy"], input=text, text=True, check=True)
        return
    if session_type == "x11" and shutil.which("xclip"):
        subprocess.run(
            ["xclip", "-selection", "clipboard"],
            input=text,
            text=True,
            check=True,
        )
        return
    if session_type == "wayland" and shutil.which("wl-copy"):
        subprocess.run(["wl-copy"], input=text, text=True, check=True)
        return
    try:
        import pyperclip

        pyperclip.copy(text)
    except Exception as exc:
        raise InsertError(f"Could not write clipboard: {exc}") from exc


def _read_clipboard(session_type: str) -> str | None:
    try:
        if session_type == "macos" and shutil.which("pbpaste"):
            return subprocess.run(
                ["pbpaste"], capture_output=True, text=True, check=True
            ).stdout
        if session_type == "x11" and shutil.which("xclip"):
            return subprocess.run(
                ["xclip", "-selection", "clipboard", "-o"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        if session_type == "wayland" and shutil.which("wl-paste"):
            return subprocess.run(
                ["wl-paste", "--no-newline"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        import pyperclip

        return pyperclip.paste()
    except Exception:
        return None


def _trigger_paste(shortcut: str, session_type: str) -> None:
    normalized = shortcut.strip().lower()
    if session_type == "x11" and shutil.which("xdotool"):
        xdo_key = "ctrl+shift+v" if normalized == "ctrl+shift+v" else "ctrl+v"
        subprocess.run(["xdotool", "key", "--clearmodifiers", xdo_key], check=True)
        return
    if session_type == "macos" and shutil.which("osascript"):
        subprocess.run(
            [
                "osascript",
                "-e",
                'tell application "System Events" to keystroke "v" using command down',
            ],
            check=True,
        )
        return
    if session_type == "wayland":
        raise InsertError(
            "Text copied to clipboard, but automatic Wayland paste is not wired in this "
            "prototype yet. Press Ctrl+V manually or use X11/ydotool."
        )

    try:
        from pynput.keyboard import Controller, Key

        kb = Controller()
        if sys.platform == "darwin" or normalized == "cmd+v":
            with kb.pressed(Key.cmd):
                kb.press("v")
                kb.release("v")
        elif normalized == "ctrl+shift+v":
            with kb.pressed(Key.ctrl), kb.pressed(Key.shift):
                kb.press("v")
                kb.release("v")
        else:
            with kb.pressed(Key.ctrl):
                kb.press("v")
                kb.release("v")
    except Exception as exc:
        raise InsertError(f"Could not trigger paste shortcut: {exc}") from exc


class DesktopTextInserter:
    """Saves old text clipboard, pastes transcript, and restores old clipboard."""

    def __init__(self, paste_shortcut: str = "ctrl+v", restore_delay_ms: int = 180) -> None:
        self.paste_shortcut = paste_shortcut
        self.restore_delay_s = restore_delay_ms / 1000.0

    def insert(self, text: str) -> None:
        if not text:
            return
        session_type = detect_display_session()
        if session_type == "headless":
            raise InsertError("No graphical display detected (headless session).")

        previous = _read_clipboard(session_type)
        _copy_clipboard(text, session_type)
        time.sleep(0.03)
        try:
            _trigger_paste(self.paste_shortcut, session_type)
        finally:
            if previous is not None and self.restore_delay_s >= 0 and session_type != "wayland":
                time.sleep(self.restore_delay_s)
                try:
                    _copy_clipboard(previous, session_type)
                except Exception:
                    pass
