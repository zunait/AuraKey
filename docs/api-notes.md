# API Notes: `gemini-transcribe-live-1`

These notes record the exact behavior verified against `google-genai 3.12.0` and official Gemini Live API docs as of December 2026.

## Connection

- **Model ID:** `gemini-transcribe-live-1`
- **API version:** `v1beta` (`genai.Client(api_key=..., http_options={"api_version": "v1beta"})`)
- **Transport:** Bidirectional Live API WebSocket (`client.aio.live.connect`)
- **Response modality:** `[types.Modality.TEXT]`
- **Audio input format:** Raw 16-bit little-endian mono PCM at `8000` Hz or `16000` Hz (`mime_type="audio/pcm;rate=16000"`).
- **Stream end:** `session.send_realtime_input(audio_stream_end=True)`.
- **Session limit:** Up to 10 minutes per continuous stream. AuraKey defaults `max_session_s = 540` as a safety margin.

## `AudioTranscriptionConfig` Fields (`google-genai 3.12.0`)

Verified fields on `google.genai.types.AudioTranscriptionConfig`:

- `mode`: `AudioTranscriptionConfigMode.SMART` or `VERBATIM` (defaults to `VERBATIM` if omitted).
- `language_codes`: optional list of BCP-47 hints (empty/`None` enables auto-detection across 88 languages).
- `language_auto`, `language_hints`: also present on the SDK model.
- `custom_vocabulary`: optional list of up to 1,000 terms/phrases.
- `adaptation_phrases`: also present on the SDK model.
- `source_text`: optional string (up to 64 KiB). In `SMART` mode, the model evaluates spoken audio against `source_text` and emits the complete replacement text.
- `word_timestamp`, `diarization`: **incompatible with `mode="SMART"`** (leave unset).

## Server Content Fields (`LiveServerContent`)

Verified fields on `google.genai.types.LiveServerContent`:

- `interim_input_transcription` (`Transcription`): low-latency partial transcription updated while the user speaks. In `SMART` mode, contains raw literal words before cleanup.
- `input_transcription` (`Transcription`): finalized turn transcription. In `SMART` mode, contains the **cumulative replacement** for the entire session (not a delta).
- `turn_complete` (`bool`): marks end of turn.

Verified fields on `google.genai.types.Transcription`:

- `text`, `finished`, `language_code`, `speaker_label`, `words`, `start_offset`, `end_offset`.

## Pricing Snapshot (Verify Before Production)

Published rates checked December 2026:

- Audio input: $2.50 per 1M tokens (~25 tokens/sec).
- Text output: $15.00 per 1M tokens.
- Effective blended rate: roughly $0.0064 per minute (~$0.38 per hour).

Verify current pricing on the official Gemini API pricing page before shipping.

## Things to Verify on First Live Test

1. Confirm whether `audio_stream_end=True` always triggers `server_content.turn_complete=True` on `gemini-transcribe-live-1`, or whether `input_transcription.finished=True` should also unblock `FINALIZING` in `src/aurakey/controller.py`.
2. Measure real-world latency between hotkey release and final `SMART` text arrival across short (2 s) and long (60 s) utterances.
3. Confirm `source_text` behavior on multi-turn voice edits in `SMART` mode before exposing it as a user hotkey.
4. Check `custom_vocabulary` accuracy on mixed-language speech (for example English + technical terms).
