# AuraKey

AuraKey is a real-time voice typing prototype powered by **`gemini-transcribe-live-1`** in **`SMART` mode**. It uses one streaming model only (no second LLM rewrite step).

You press a hotkey, speak naturally, see live words in a small floating status pill, and AuraKey pastes the clean, formatted transcript into your active window when you stop.

> **Status:** Includes both a **Windows Tauri desktop app** (`desktop/`) with floating Start/Stop pill + GitHub Actions `.exe` builder, and a **Phase 1 Python prototype** (`src/aurakey/`).

## Windows Desktop App (`desktop/`)

A lightweight Tauri v2 (Rust + HTML/CSS/JS) app built for Windows:

- Always-on-top, non-focusable floating **Record / Stop** pill (`WS_EX_NOACTIVATE` + `WS_EX_TOOLWINDOW`) so clicking it never steals focus from your active app.
- Live `interim_input_transcription` preview and RMS audio bar while speaking.
- Final `SMART` mode cleanup pasted into the previous app via clipboard save -> `Ctrl+V` -> restore.
- System tray icon, configurable global hotkey (default `Ctrl+Shift+Space`), and Settings window.
- Stores `GEMINI_API_KEY` in Windows Credential Manager via `keyring` (never plain JSON).
- GitHub Actions workflow ([.github/workflows/build-windows.yml](.github/workflows/build-windows.yml)) builds NSIS `.exe` and `.msi` installers automatically on push to `main`/`master` touching `desktop/`.

## Python Prototype Features

- Uses `gemini-transcribe-live-1` over the Gemini Live API (`v1beta`).
- Enables `mode="SMART"` for filler-word removal, punctuation, formatting, and inline self-corrections.
- Shows live `interim_input_transcription` words while you speak, then replaces with clean `input_transcription` text when turns finalize.
- Buffers microphone audio immediately on hotkey press so first words are not cut off during WebSocket connect.
- Supports hold-to-talk (push-to-talk), double-tap hands-free mode, and `Esc` to cancel.
- Pastes via clipboard save -> copy -> paste -> restore so existing clipboard text is preserved.
- Saves local opt-in text history (`0600` file permissions). Never logs audio or API keys.
- Ships with `--mock` offline mode, WAV file replay, `doctor` diagnostics, and automated tests.

## Quickstart

### 1. Create a virtual environment and install

```bash
python3 -m venv .venv
source .venv/bin/activate

# Core + dev tools (works on headless servers)
pip install -e ".[dev]"

# Add desktop extras for live mic, global hotkeys, and clipboard fallback
pip install -e ".[desktop,dev]"
```

### 2. Set your API key

```bash
cp .env.example .env
# Edit .env and set GEMINI_API_KEY
```

Alternatively, export it in your shell:

```bash
export GEMINI_API_KEY="your-real-key"
```

Never commit `.env` or hardcode API keys in config JSON or source files.

### 3. Check your setup

```bash
aurakey doctor
```

### 4. Run

```bash
# Desktop global hotkey mode (hold Right Ctrl, double-tap for hands-free, Esc to cancel)
aurakey run

# Desktop mode with offline mock transcriber (no API key needed)
aurakey run --mock

# Terminal push-to-talk mode (Enter to start, Enter to stop)
aurakey push

# Stream a 16-bit mono WAV file (8 kHz or 16 kHz)
aurakey transcribe-file sample.wav
aurakey transcribe-file sample.wav --mock --fast

# View or clear dictation history
aurakey history list
aurakey history clear
```

## Configuration

AuraKey loads defaults, then an optional JSON file (`~/.config/aurakey/config.json` or `--config <path>`), then `AURAKEY_*` environment variables.

| Environment variable | Default | Notes |
| --- | --- | --- |
| `GEMINI_API_KEY` | *(required for live API)* | Secret key. Read from env or `.env` only. |
| `AURAKEY_MODEL` | `gemini-transcribe-live-1` | Live transcription model ID. |
| `AURAKEY_MODE` | `SMART` | `SMART` or `VERBATIM`. |
| `AURAKEY_LANGUAGE_CODES` | *(auto-detect)* | Comma-separated BCP-47 hints, e.g. `en-US,bn-BD`. |
| `AURAKEY_CUSTOM_VOCABULARY` | *(empty)* | Comma-separated terms (up to 1,000). |
| `AURAKEY_SAMPLE_RATE` | `16000` | `8000` or `16000` Hz (16-bit LE mono PCM). |
| `AURAKEY_HOTKEY` | `ctrl_r` | Global hotkey name for `pynput`. |
| `AURAKEY_PASTE_SHORTCUT` | `ctrl+v` | `ctrl+v`, `ctrl+shift+v`, or `cmd+v`. |
| `AURAKEY_ENABLE_HISTORY` | `true` | Set `false` to disable local JSONL history. |
| `AURAKEY_HISTORY_PATH` | `~/.local/share/aurakey/history.jsonl` | Local history file path. |

Putting `api_key` or `gemini_api_key` inside the JSON config file raises a `ConfigError` on purpose.

## OS Notes

- **Linux X11:** Works with `xclip` and `xdotool` (or `pyperclip` / `pynput` fallback).
- **Linux Wayland:** Global hotkeys and automatic paste have OS restrictions. In this prototype, text is copied to clipboard via `wl-copy` when available; press `Ctrl+V` manually or add `ydotool` / portal support in Phase 2.
- **macOS:** Grant Microphone and Accessibility permissions to your terminal or Python binary. Uses `pbcopy` / `pbpaste` and `osascript`.
- **Windows:** Uses `pyperclip` and `pynput`.
- **Headless Linux:** Use `aurakey doctor`, `aurakey transcribe-file --mock`, and `pytest`.

## Development

```bash
pytest
ruff check src tests
```

## Documentation

- [AGENTS.md](AGENTS.md) — guide for AI coding agents working in this repo.
- [docs/architecture.md](docs/architecture.md) — system design, state machine, and module map.
- [docs/api-notes.md](docs/api-notes.md) — verified `gemini-transcribe-live-1` and `google-genai` SDK details.
- [docs/roadmap.md](docs/roadmap.md) — Phase 1 to Phase 3 plan (including selected-text voice editing and optional Tauri/Rust rewrite).

## License

MIT
