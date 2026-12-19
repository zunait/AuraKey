"""Tests for config loading, validation, and secret safety."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aurakey.config import MAX_CUSTOM_VOCABULARY, AppConfig, ConfigError, load_config


def test_default_config_is_valid() -> None:
    cfg = AppConfig()
    cfg.validate()
    assert cfg.model == "gemini-transcribe-live-1"
    assert cfg.mode == "SMART"
    assert cfg.sample_rate == 16000
    assert cfg.chunk_bytes == 3200


def test_rejects_invalid_sample_rate() -> None:
    cfg = AppConfig(sample_rate=44100)
    with pytest.raises(ConfigError):
        cfg.validate()


def test_rejects_too_many_custom_vocabulary_terms() -> None:
    cfg = AppConfig(custom_vocabulary=[f"term{i}" for i in range(MAX_CUSTOM_VOCABULARY + 1)])
    with pytest.raises(ConfigError):
        cfg.validate()


def test_rejects_api_key_in_json_config(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(json.dumps({"api_key": "should-not-be-here"}), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(cfg_file)


def test_env_overrides(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AURAKEY_MODE", "verbatim")
    monkeypatch.setenv("AURAKEY_LANGUAGE_CODES", "en-US, bn-BD")
    monkeypatch.setenv("AURAKEY_CUSTOM_VOCABULARY", "AuraKey, Kubernetes")
    monkeypatch.setenv("AURAKEY_ENABLE_HISTORY", "false")
    cfg = load_config(tmp_path / "missing.json")
    assert cfg.mode == "VERBATIM"
    assert cfg.language_codes == ["en-US", "bn-BD"]
    assert cfg.custom_vocabulary == ["AuraKey", "Kubernetes"]
    assert cfg.enable_history is False
    assert "api_key" not in cfg.to_safe_dict()
