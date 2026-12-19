# Roadmap

## Phase 1 — Python Prototype (Done in this repo)

- [x] Core config, secret-safety checks, and `GEMINI_API_KEY` env loading.
- [x] `TranscriptBuffer` handling `SMART` cumulative replacement and `VERBATIM` append.
- [x] Pre-connect `PcmChunkBuffer`, RMS loudness meter, and WAV replay reader.
- [x] `GeminiLiveTranscriber` targeting `gemini-transcribe-live-1` (`v1beta`, `mode="SMART"`).
- [x] `MockTranscriber` for offline tests and headless replay.
- [x] `HotkeyStateTracker` (hold push-to-talk, double-tap hands-free, `Esc` cancel).
- [x] `DesktopTextInserter` (clipboard save -> copy -> paste -> restore) and `StdoutTextInserter`.
- [x] `TerminalOverlay` and optional `TkPillOverlay`.
- [x] Opt-in local JSONL `HistoryStore` (`0600` permissions).
- [x] CLI (`run`, `push`, `transcribe-file`, `history`, `doctor`), tests, and agent docs.

## Phase 2 — Live Validation and Polish

- [ ] Test against live `gemini-transcribe-live-1` with a real microphone on Linux X11, macOS, and Windows.
- [ ] Verify `finalize` signal (`turn_complete` vs `input_transcription.finished`) and tune `finalize_timeout_s`.
- [ ] Add optional selected-text voice editing using `AudioTranscriptionConfig.source_text`.
- [ ] Add OS-specific non-focusable pill flags (`_NET_WM_WINDOW_TYPE_NOTIFICATION` / X11, macOS NSPanel behavior, Windows `WS_EX_NOACTIVATE`).
- [ ] Add Linux Wayland paste option (`ydotool` or portal fallback) and document permissions.
- [ ] Add seamless session rollover before the 10-minute Live API limit for very long dictation.
- [ ] Add simple UI or command to manage `custom_vocabulary` terms.
- [ ] Add audio start/stop chime toggle and microphone device picker (`aurakey devices`).

## Phase 3 — Production Desktop App (In Progress)

- [x] Scaffold Tauri v2 Windows desktop app in `desktop/` (Rust backend + floating Start/Stop pill + Settings UI + system tray + Windows Credential Manager).
- [x] Add `.github/workflows/build-windows.yml` to build `.exe` and `.msi` installers on GitHub Actions.
- [ ] First live Windows build via GitHub Actions and fix any compiler/runtime issues found on Windows.
- [ ] Test live `gemini-transcribe-live-1` mic streaming, `WS_EX_NOACTIVATE` focus retention, and `SendInput` paste on Windows 10/11.
- [ ] Add optional selected-text voice editing (`source_text`) and auto-reconnect near the 10-minute session limit.
