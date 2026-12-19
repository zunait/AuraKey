# Architecture

AuraKey separates pure logic (config, state machine, transcript buffer, hotkey tracker, controller) from OS adapters (microphone, global hotkeys, clipboard/paste, overlay UI) and the network adapter (`gemini-transcribe-live-1`).

## Data Flow

```mermaid
flowchart LR
    HK["Global Hotkey (pynput)"] --> TRK["HotkeyStateTracker"]
    MIC["Mic / WAV Capture (16-bit mono PCM)"] --> BUF["PcmChunkBuffer (pre-connect FIFO)"]
    TRK --> CTRL["AuraKeyController (asyncio)"]
    BUF --> CTRL
    CTRL <--> GEM["GeminiLiveTranscriber (v1beta WebSocket)"]
    GEM --> TBUF["TranscriptBuffer (SMART replace / VERBATIM append)"]
    TBUF --> OVL["StatusOverlay (Tk pill / Terminal)"]
    TBUF --> INS["TextInserter (Clipboard save/paste/restore)"]
    INS --> HIST["HistoryStore (opt-in JSONL, 0600)"]
```

## Dictation State Machine

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> CONNECTING: Hotkey pressed / double-tap
    CONNECTING --> RECORDING: Live session opened
    CONNECTING --> CANCELLED: Esc pressed
    CONNECTING --> ERROR: Mic or connect failure
    RECORDING --> FINALIZING: Hotkey released / second tap / max_session_s
    RECORDING --> CANCELLED: Esc pressed
    RECORDING --> DONE: Audio shorter than min_audio_ms
    FINALIZING --> PASTING: Final or interim text ready
    FINALIZING --> CANCELLED: Esc pressed
    FINALIZING --> DONE: No speech
    FINALIZING --> ERROR: Stream error with no text
    PASTING --> DONE: Pasted and saved
    PASTING --> ERROR: Paste failed (text still saved)
    DONE --> IDLE: Reset
    CANCELLED --> IDLE: Reset
    ERROR --> IDLE: Reset
```

## Key Design Decisions

### 1. Floating pill preview + paste on release

In `SMART` mode, `gemini-transcribe-live-1` emits raw literal text as `interim_input_transcription`, then replaces the entire session text with a cleaned `input_transcription` when turns complete. Typing directly into the target app would require heavy `Backspace` edits and cause flicker. Previewing live text in an overlay and pasting once on stop avoids corrupted text across chat apps, editors, and terminals.

### 2. Pre-connect audio buffering

Opening a WebSocket takes tens to hundreds of milliseconds. `AuraKeyController` starts microphone capture first and stores chunks in `PcmChunkBuffer` (default 5 seconds cap) while connecting. Once connected, the controller flushes buffered chunks in order before reading live audio, so the first spoken word is preserved.

### 3. Single-model architecture

AuraKey uses `gemini-transcribe-live-1` only. Disfluency removal, punctuation, formatting, inline self-corrections, custom vocabulary biasing, and optional voice editing (`source_text`) all live inside `mode="SMART"`.

### 4. Protocol boundaries for future Tauri/Rust port

Every platform or IO dependency uses a small `Protocol` class:

- `AudioCapture` (`src/aurakey/audio.py`)
- `TranscriberProtocol` / `LiveSessionProtocol` (`src/aurakey/transcriber.py`)
- `TextInserter` (`src/aurakey/inserter.py`)
- `StatusOverlay` (`src/aurakey/overlay.py`)

When porting to Tauri (Rust + TypeScript):

- Move `config`, `state`, `audio` (`cpal`), `transcriber` (direct WebSocket JSON), `hotkeys`, `inserter`, and `history` to Rust.
- Move `overlay` and settings window to TypeScript/HTML/CSS inside a lightweight Tauri webview.
