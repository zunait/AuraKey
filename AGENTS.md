# AGENTS.md

This file gives coding agents the context, invariants, and commands needed to work safely on AuraKey.

## Project Goal

AuraKey is a Wispr Flow-style voice typing app built on **`gemini-transcribe-live-1`** with **`mode="SMART"`**.

- **Hard product constraint:** Do **not** add a second LLM or external rewrite model. Use `gemini-transcribe-live-1` features (`SMART` mode, `custom_vocabulary`, `language_codes`, and later `source_text`) only.
- **Current stage:** Two targets in one repo:
  1. `desktop/`: Tauri v2 (Rust + static HTML/CSS/JS) Windows desktop app with floating Start/Stop pill, system tray, Windows Credential Manager key storage, and `.github/workflows/build-windows.yml` installer build.
  2. `src/aurakey/`: Phase 1 Python prototype (headless/CLI + unit tests).
  Keep both implementations aligned on the same `SMART` cumulative-replacement invariant and pre-connect audio buffer rule.

## Repository Map

| Path | Responsibility |
| --- | --- |
| `src/aurakey/config.py` | `AppConfig`, validation, `.env` loader, JSON/env overrides, `get_api_key()`. |
| `src/aurakey/state.py` | `DictationState` enum, `TranscriptSnapshot`, `TranscriptBuffer`. |
| `src/aurakey/audio.py` | `AudioCapture` protocol, `SoundDeviceCapture`, `PcmChunkBuffer`, RMS meter, WAV chunk reader. |
| `src/aurakey/transcriber.py` | `LiveSessionProtocol`, `build_live_config()`, `extract_events_from_server_response()`, `GeminiLiveTranscriber`, `MockTranscriber`. |
| `src/aurakey/hotkeys.py` | Pure `HotkeyStateTracker` (hold PTT, double-tap hands-free, `Esc` cancel) + `PynputHotkeyListener`. |
| `src/aurakey/inserter.py` | `TextInserter` protocol, `DesktopTextInserter` (save -> copy -> paste -> restore), `StdoutTextInserter`. |
| `src/aurakey/overlay.py` | `StatusOverlay` protocol, `NullOverlay`, `TerminalOverlay`, `TkPillOverlay`. |
| `src/aurakey/history.py` | Opt-in local JSONL `HistoryStore` with `0600` permissions. |
| `src/aurakey/controller.py` | `AuraKeyController` async orchestration for one dictation session. |
| `src/aurakey/cli.py` | `aurakey` CLI (`run`, `push`, `transcribe-file`, `history`, `doctor`). |
| `tests/` | Unit and end-to-end offline tests using `MockTranscriber` and fakes. |
| `docs/` | `architecture.md`, `api-notes.md`, `roadmap.md`. |
| `desktop/src-tauri/src/` | Tauri v2 Rust backend (`lib.rs`, `config.rs`, `audio.rs`, `gemini.rs`, `paste.rs`). |
| `desktop/src/` | Static floating pill (`index.html`, `pill.css`, `pill.js`) and Settings UI (`settings.html`, `settings.css`, `settings.js`). |
| `.github/workflows/build-windows.yml` | Builds Windows NSIS `.exe` and `.msi` installers on `windows-latest`. |

## Critical Invariants (Do Not Break)

1. **`SMART` mode is cumulative, not delta-based.**
   `server_content.input_transcription.text` returns the full cleaned session transcript so far. `TranscriptBuffer.apply_final()` **replaces** `_final_text` in `SMART` mode and appends only in `VERBATIM` mode. Never append in `SMART` mode or text will duplicate.
2. **Keep `interim_input_transcription` transient.**
   In `SMART` mode, interim text is literal raw speech. Show it only in the overlay preview. Clear it whenever a finalized `input_transcription` arrives.
3. **Never enable `word_timestamp` or `diarization` with `mode="SMART"`.**
   The `google-genai` SDK documents them as incompatible with `SMART` mode.
4. **Buffer audio before WebSocket connect completes.**
   `AuraKeyController.run_session()` starts `audio_capture` and pushes into `PcmChunkBuffer` before opening the Live API session so the first spoken word is never dropped.
5. **Do not type directly into the active app mid-stream.**
   Preview in the floating pill and paste once at the end of the session (clipboard save -> copy -> paste -> restore).
6. **Keep desktop imports lazy.**
   `sounddevice`, `pynput`, `pyperclip`, and `tkinter` must stay imported lazily inside functions/classes so headless CI and tests run cleanly without audio or X11.
7. **Secrets safety.**
   - Never print, log, echo, or commit `GEMINI_API_KEY`.
   - Never allow `api_key` or `gemini_api_key` in JSON config files (`config.py` enforces this).
   - Never persist raw audio bytes in history.

## API Details

Read [docs/api-notes.md](docs/api-notes.md) before modifying `src/aurakey/transcriber.py`. Key facts verified against `google-genai 3.12.0`:

- Use `http_options={"api_version": "v1beta"}`.
- Model ID: `gemini-transcribe-live-1`.
- Audio format: raw 16-bit little-endian mono PCM at `8000` or `16000` Hz (`audio/pcm;rate=16000`).
- Stream close signal: `session.send_realtime_input(audio_stream_end=True)`.
- Optional `source_text` (<= 64 KiB) enables voice editing in `SMART` mode.

## Commands

```bash
# Run tests
.venv/bin/pytest

# Lint
.venv/bin/ruff check src tests

# Environment check
.venv/bin/aurakey doctor
```

Always run `pytest` and `ruff check src tests` after changes.

## Known Gaps / Good Next Tasks

- Live end-to-end verification against the real `GEMINI_API_KEY` and microphone on a desktop host (this repo was scaffolded on a headless host with `--mock` tests only).
- Verify whether `audio_stream_end=True` always triggers `turn_complete=True` or only `input_transcription.finished=True` on live `gemini-transcribe-live-1` sessions; update `_receive_loop()` in `src/aurakey/controller.py` if needed.
- Add Phase 2 selected-text voice editing (`source_text`) wired to a dedicated hotkey or active selection capture.
- Add Linux Wayland global hotkey / `ydotool` paste support.
- Add optional auto-reconnect when a single hands-free session approaches the 10-minute Live API limit (`max_session_s = 540`).
- Make `TkPillOverlay` explicitly non-focusable on Windows/macOS/X11 (platform window flags) or replace it with a native/Tauri overlay.
