"""Tests for Gemini Live config building and response event extraction."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from google.genai import types

from aurakey.config import MAX_SOURCE_TEXT_BYTES, AppConfig, ConfigError
from aurakey.transcriber import build_live_config, extract_events_from_server_response


def test_build_live_config_smart_mode() -> None:
    cfg = AppConfig(
        mode="SMART",
        language_codes=["en-US"],
        custom_vocabulary=["AuraKey", "Gemini"],
    )
    live_cfg = build_live_config(cfg, source_text="Initial text")
    assert isinstance(live_cfg, types.LiveConnectConfig)
    assert live_cfg.response_modalities == [types.Modality.TEXT]
    audio_cfg = live_cfg.input_audio_transcription
    assert audio_cfg is not None
    assert audio_cfg.mode == types.AudioTranscriptionConfigMode.SMART
    assert audio_cfg.language_codes == ["en-US"]
    assert audio_cfg.custom_vocabulary == ["AuraKey", "Gemini"]
    assert audio_cfg.source_text == "Initial text"
    assert audio_cfg.word_timestamp is None
    assert audio_cfg.diarization is None


def test_build_live_config_rejects_oversized_source_text() -> None:
    cfg = AppConfig()
    with pytest.raises(ConfigError):
        build_live_config(cfg, source_text="a" * (MAX_SOURCE_TEXT_BYTES + 1))


def test_extract_events_from_server_response() -> None:
    resp = SimpleNamespace(
        server_content=SimpleNamespace(
            interim_input_transcription=SimpleNamespace(
                text="um hello",
                finished=False,
                language_code="en-US",
            ),
            input_transcription=SimpleNamespace(
                text="Hello.",
                finished=True,
                language_code="en-US",
            ),
            turn_complete=True,
        )
    )
    events = extract_events_from_server_response(resp)
    assert [e.kind for e in events] == ["interim", "final", "turn_complete"]
    assert events[0].text == "um hello"
    assert events[1].text == "Hello."
    assert events[1].finished is True
