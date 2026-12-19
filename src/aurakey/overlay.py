"""Status overlay backends: terminal (always available) and optional Tk pill."""

from __future__ import annotations

import sys
import threading
from typing import Protocol

from aurakey.state import DictationState, TranscriptSnapshot


class StatusOverlay(Protocol):
    """Non-blocking status UI updated by the dictation controller."""

    def update(
        self,
        state: DictationState,
        transcript: TranscriptSnapshot,
        *,
        level: float = 0.0,
        message: str = "",
    ) -> None: ...

    def close(self) -> None: ...


class NullOverlay:
    """No-op overlay for quiet CLI or test runs."""

    def update(
        self,
        state: DictationState,
        transcript: TranscriptSnapshot,
        *,
        level: float = 0.0,
        message: str = "",
    ) -> None:
        del state, transcript, level, message

    def close(self) -> None:
        pass


class TerminalOverlay:
    """Compact single-line status display for stderr."""

    def __init__(self, stream: object | None = None) -> None:
        self._stream = stream if stream is not None else sys.stderr
        self._last_line = ""

    def update(
        self,
        state: DictationState,
        transcript: TranscriptSnapshot,
        *,
        level: float = 0.0,
        message: str = "",
    ) -> None:
        bars = "#" * min(8, int(round(level * 24)))
        preview = transcript.display_text.replace("\n", " ")
        if len(preview) > 72:
            preview = "..." + preview[-69:]
        label = state.value.upper()
        detail = message or preview
        line = f"[{label:<10}] [{bars:<8}] {detail}"
        if line == self._last_line:
            return
        self._last_line = line
        self._stream.write(f"\r{line:<100}")  # type: ignore[attr-defined]
        if state in (
            DictationState.DONE,
            DictationState.CANCELLED,
            DictationState.ERROR,
        ):
            self._stream.write("\n")  # type: ignore[attr-defined]
        self._stream.flush()  # type: ignore[attr-defined]

    def close(self) -> None:
        if self._last_line:
            self._stream.write("\n")  # type: ignore[attr-defined]
            self._stream.flush()  # type: ignore[attr-defined]
            self._last_line = ""


class TkPillOverlay:
    """Optional always-on-top, non-focusable floating pill built with tkinter.

    Runs Tk on a dedicated daemon thread and safely receives state updates.
    If tkinter cannot initialize, callers should fall back to TerminalOverlay.
    """

    def __init__(self) -> None:
        import tkinter as tk  # noqa: F401 - probe availability up front

        self._lock = threading.Lock()
        self._pending: tuple[DictationState, TranscriptSnapshot, float, str] | None = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._init_error: Exception | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        if self._init_error is not None:
            raise self._init_error

    def _run(self) -> None:
        try:
            import tkinter as tk

            root = tk.Tk()
            root.title("AuraKey")
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            root.configure(bg="#111827")

            status_var = tk.StringVar(value="AuraKey")
            text_var = tk.StringVar(value="")

            frame = tk.Frame(root, bg="#111827", padx=16, pady=10)
            frame.pack()
            status_lbl = tk.Label(
                frame,
                textvariable=status_var,
                fg="#60A5FA",
                bg="#111827",
                font=("sans-serif", 10, "bold"),
                anchor="w",
            )
            status_lbl.pack(fill="x")
            text_lbl = tk.Label(
                frame,
                textvariable=text_var,
                fg="#F9FAFB",
                bg="#111827",
                font=("sans-serif", 11),
                wraplength=520,
                justify="left",
                anchor="w",
            )
            text_lbl.pack(fill="x")

            root.update_idletasks()
            screen_w = root.winfo_screenwidth()
            screen_h = root.winfo_screenheight()
            root.geometry(f"+{(screen_w - 420) // 2}+{screen_h - 140}")
            root.withdraw()
            self._ready.set()

            colors = {
                DictationState.CONNECTING: "#FBBF24",
                DictationState.RECORDING: "#34D399",
                DictationState.FINALIZING: "#60A5FA",
                DictationState.PASTING: "#60A5FA",
                DictationState.DONE: "#34D399",
                DictationState.CANCELLED: "#9CA3AF",
                DictationState.ERROR: "#F87171",
            }

            def _poll() -> None:
                if self._stop.is_set():
                    root.destroy()
                    return
                with self._lock:
                    item = self._pending
                    self._pending = None
                if item is not None:
                    state, transcript, level, message = item
                    if state == DictationState.IDLE:
                        root.withdraw()
                    else:
                        bars = "|" * min(10, max(1, int(round(level * 28))))
                        status_lbl.configure(fg=colors.get(state, "#60A5FA"))
                        meter = bars if state == DictationState.RECORDING else ""
                        status_var.set(f"{state.value.upper()}  {meter}")
                        preview = message or transcript.display_text
                        if len(preview) > 180:
                            preview = "..." + preview[-177:]
                        text_var.set(preview)
                        root.deiconify()
                        root.lift()
                root.after(40, _poll)

            root.after(40, _poll)
            root.mainloop()
        except Exception as exc:
            self._init_error = exc
            self._ready.set()

    def update(
        self,
        state: DictationState,
        transcript: TranscriptSnapshot,
        *,
        level: float = 0.0,
        message: str = "",
    ) -> None:
        with self._lock:
            self._pending = (state, transcript, level, message)

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1.5)
