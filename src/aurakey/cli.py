"""Command-line interface for AuraKey."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import os
import shutil
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from aurakey.audio import SoundDeviceCapture, iter_wav_pcm_chunks
from aurakey.config import AppConfig, ConfigError, load_config, load_dotenv
from aurakey.controller import AuraKeyController
from aurakey.history import HistoryStore
from aurakey.hotkeys import HotkeyEvent, PynputHotkeyListener
from aurakey.inserter import (
    DesktopTextInserter,
    StdoutTextInserter,
    detect_display_session,
)
from aurakey.overlay import StatusOverlay, TerminalOverlay, TkPillOverlay
from aurakey.transcriber import GeminiLiveTranscriber, MockTranscriber, TranscriberProtocol


class _WavCapture:
    """Streams a local WAV file through the AudioCapture interface."""

    def __init__(self, wav_path: Path, chunk_ms: int, realtime: bool) -> None:
        self.wav_path = wav_path
        self.chunk_ms = chunk_ms
        self.realtime = realtime
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.done = threading.Event()

    def start(self, on_chunk: Callable[[bytes], None]) -> None:
        chunks = list(iter_wav_pcm_chunks(self.wav_path, chunk_ms=self.chunk_ms))

        def _worker() -> None:
            for data, _rate in chunks:
                if self._stop.is_set():
                    break
                on_chunk(data)
                if self.realtime:
                    time.sleep(self.chunk_ms / 1000.0)
            self.done.set()

        self._thread = threading.Thread(target=_worker, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)


def _pick_overlay(use_tk: bool) -> StatusOverlay:
    if use_tk and detect_display_session() != "headless":
        try:
            return TkPillOverlay()
        except Exception:
            pass
    return TerminalOverlay()


def _build_transcriber(cfg: AppConfig, use_mock: bool) -> TranscriberProtocol:
    if use_mock:
        return MockTranscriber()
    return GeminiLiveTranscriber(cfg)


def _cmd_doctor(cfg: AppConfig) -> int:
    load_dotenv()
    api_key_set = bool(os.environ.get("GEMINI_API_KEY", "").strip()) and (
        os.environ.get("GEMINI_API_KEY", "").strip() != "your_gemini_api_key_here"
    )
    print(f"Python: {sys.version.split()[0]}")
    print(f"Display session: {detect_display_session()}")
    print(f"Model: {cfg.model} (api_version={cfg.api_version}, mode={cfg.mode})")
    print(f"Sample rate: {cfg.sample_rate} Hz, chunk: {cfg.chunk_ms} ms")
    print(f"GEMINI_API_KEY: {'SET' if api_key_set else 'NOT SET'}")
    for mod in ("google.genai", "sounddevice", "pynput", "pyperclip", "tkinter"):
        ok = importlib.util.find_spec(mod) is not None
        print(f"Module {mod}: {'OK' if ok else 'MISSING'}")
    for tool in ("xclip", "xdotool", "wl-copy", "wl-paste", "pbcopy", "osascript"):
        path = shutil.which(tool)
        if path:
            print(f"Tool {tool}: {path}")
    return 0


def _cmd_history(cfg: AppConfig, action: str, limit: int) -> int:
    store = HistoryStore(cfg.history_path, enabled=cfg.enable_history)
    if action == "clear":
        store.clear()
        print("History cleared.")
        return 0
    records = store.list_recent(limit=limit)
    if not records:
        print("No history entries.")
        return 0
    for rec in records:
        status = "pasted" if rec.pasted else "saved"
        print(f"[{rec.timestamp}] ({rec.mode}, {rec.duration_s}s, {status}) {rec.text}")
    return 0


async def _cmd_transcribe_file(
    cfg: AppConfig,
    wav_path: Path,
    use_mock: bool,
    realtime: bool,
) -> int:
    overlay = TerminalOverlay()
    history = HistoryStore(cfg.history_path, enabled=cfg.enable_history)
    controller = AuraKeyController(
        config=cfg,
        transcriber=_build_transcriber(cfg, use_mock),
        inserter=StdoutTextInserter(),
        overlay=overlay,
        history=history,
    )
    capture = _WavCapture(wav_path, chunk_ms=cfg.chunk_ms, realtime=realtime)
    stop_event = asyncio.Event()
    cancel_event = asyncio.Event()

    async def _wait_eof() -> None:
        while not capture.done.is_set():
            await asyncio.sleep(0.02)
        stop_event.set()

    eof_task = asyncio.create_task(_wait_eof())
    try:
        result = await controller.run_session(capture, stop_event, cancel_event)
    finally:
        eof_task.cancel()
        overlay.close()
    if result.error:
        print(f"Error: {result.error}", file=sys.stderr)
        return 1
    return 0


async def _cmd_push(cfg: AppConfig, use_mock: bool) -> int:
    overlay = TerminalOverlay()
    history = HistoryStore(cfg.history_path, enabled=cfg.enable_history)
    controller = AuraKeyController(
        config=cfg,
        transcriber=_build_transcriber(cfg, use_mock),
        inserter=StdoutTextInserter(),
        overlay=overlay,
        history=history,
    )
    capture = SoundDeviceCapture(
        sample_rate=cfg.sample_rate,
        chunk_frames=cfg.chunk_frames,
        device=cfg.input_device,
    )
    loop = asyncio.get_running_loop()
    try:
        while True:
            input("Press Enter to start recording (Ctrl+C to quit)...")
            stop_event = asyncio.Event()
            cancel_event = asyncio.Event()

            def _wait_stop(ev: asyncio.Event = stop_event) -> None:
                input()
                loop.call_soon_threadsafe(ev.set)

            stopper = threading.Thread(target=_wait_stop, daemon=True)
            stopper.start()
            print("Recording... press Enter to stop.", file=sys.stderr)
            result = await controller.run_session(capture, stop_event, cancel_event)
            if result.error:
                print(f"Error: {result.error}", file=sys.stderr)
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        overlay.close()
    return 0


async def _cmd_run(cfg: AppConfig, use_mock: bool, use_tk: bool) -> int:
    session_type = detect_display_session()
    if session_type == "headless":
        print(
            "No graphical display detected. Use 'aurakey push' or "
            "'aurakey transcribe-file <path.wav>' on headless hosts.",
            file=sys.stderr,
        )
        return 1

    overlay = _pick_overlay(use_tk)
    history = HistoryStore(cfg.history_path, enabled=cfg.enable_history)
    controller = AuraKeyController(
        config=cfg,
        transcriber=_build_transcriber(cfg, use_mock),
        inserter=DesktopTextInserter(
            paste_shortcut=cfg.paste_shortcut,
            restore_delay_ms=cfg.paste_restore_delay_ms,
        ),
        overlay=overlay,
        history=history,
    )
    capture = SoundDeviceCapture(
        sample_rate=cfg.sample_rate,
        chunk_frames=cfg.chunk_frames,
        device=cfg.input_device,
    )

    loop = asyncio.get_running_loop()
    active_task: asyncio.Task[object] | None = None
    stop_event = asyncio.Event()
    cancel_event = asyncio.Event()
    shutdown_event = asyncio.Event()

    def _start_session() -> None:
        nonlocal active_task, stop_event, cancel_event
        if active_task is not None and not active_task.done():
            return
        stop_event = asyncio.Event()
        cancel_event = asyncio.Event()
        active_task = loop.create_task(
            controller.run_session(capture, stop_event, cancel_event)
        )

        def _cleanup(_task: asyncio.Task[object]) -> None:
            listener.reset_state()

        active_task.add_done_callback(_cleanup)

    def _handle_hotkey(event: HotkeyEvent) -> None:
        if event in (HotkeyEvent.START_PTT, HotkeyEvent.LOCK_HANDS_FREE):
            loop.call_soon_threadsafe(_start_session)
        elif event in (HotkeyEvent.STOP_PTT, HotkeyEvent.STOP_HANDS_FREE):
            loop.call_soon_threadsafe(stop_event.set)
        elif event == HotkeyEvent.CANCEL:
            loop.call_soon_threadsafe(cancel_event.set)

    listener = PynputHotkeyListener(
        hotkey=cfg.hotkey,
        on_event=_handle_hotkey,
        double_tap_ms=cfg.double_tap_ms,
        hold_threshold_ms=cfg.hold_threshold_ms,
    )
    listener.start()
    print(
        f"AuraKey running (hotkey={cfg.hotkey}, mode={cfg.mode}, model={cfg.model}). "
        "Hold to talk, double-tap for hands-free, Esc to cancel, Ctrl+C to quit.",
        file=sys.stderr,
    )
    try:
        await shutdown_event.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        cancel_event.set()
        listener.stop()
        if active_task is not None:
            active_task.cancel()
        overlay.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aurakey",
        description="Real-time voice typing prototype using gemini-transcribe-live-1.",
    )
    parser.add_argument("--config", type=Path, default=None, help="Path to JSON config file.")
    parser.add_argument(
        "--mode",
        choices=("SMART", "VERBATIM"),
        default=None,
        help="Override transcription mode.",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run desktop global hotkey voice typing.")
    run_p.add_argument("--mock", action="store_true", help="Use offline mock transcriber.")
    run_p.add_argument("--no-tk", action="store_true", help="Force terminal status overlay.")

    push_p = sub.add_parser("push", help="Terminal Enter-to-record live mic mode.")
    push_p.add_argument("--mock", action="store_true", help="Use offline mock transcriber.")

    file_p = sub.add_parser("transcribe-file", help="Stream a 16-bit mono WAV file.")
    file_p.add_argument("path", type=Path, help="Path to 8 kHz or 16 kHz mono 16-bit WAV file.")
    file_p.add_argument("--mock", action="store_true", help="Use offline mock transcriber.")
    file_p.add_argument(
        "--fast",
        action="store_true",
        help="Send chunks immediately instead of real-time pacing.",
    )

    hist_p = sub.add_parser("history", help="View or clear local dictation history.")
    hist_p.add_argument("action", choices=("list", "clear"), nargs="?", default="list")
    hist_p.add_argument("--limit", type=int, default=20, help="Number of entries to show.")

    sub.add_parser("doctor", help="Check environment, deps, and API key status.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config)
        if args.mode is not None:
            cfg.mode = args.mode
            cfg.validate()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2

    if args.command == "doctor":
        return _cmd_doctor(cfg)
    if args.command == "history":
        return _cmd_history(cfg, args.action, args.limit)
    if args.command == "transcribe-file":
        return asyncio.run(
            _cmd_transcribe_file(cfg, args.path, use_mock=args.mock, realtime=not args.fast)
        )
    if args.command == "push":
        return asyncio.run(_cmd_push(cfg, use_mock=args.mock))
    if args.command == "run":
        return asyncio.run(_cmd_run(cfg, use_mock=args.mock, use_tk=not args.no_tk))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
