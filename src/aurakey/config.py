"""Configuration loading and validation for AuraKey.

API keys are read only from the GEMINI_API_KEY environment variable (or an
optional ignored .env file). They are never written to config JSON or logs.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

TranscriptionMode = Literal["SMART", "VERBATIM"]

DEFAULT_MODEL = "gemini-transcribe-live-1"
DEFAULT_API_VERSION = "v1beta"
DEFAULT_CONFIG_PATH = Path.home() / ".config" / "aurakey" / "config.json"
DEFAULT_HISTORY_PATH = Path.home() / ".local" / "share" / "aurakey" / "history.jsonl"

MAX_CUSTOM_VOCABULARY = 1000
MAX_SOURCE_TEXT_BYTES = 64 * 1024
ALLOWED_SAMPLE_RATES = (8000, 16000)


class ConfigError(ValueError):
    """Raised when configuration values are invalid."""


def load_dotenv(path: Path = Path(".env")) -> None:
    """Load simple KEY=VALUE lines from a local .env file without overriding env."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass
class AppConfig:
    """Runtime settings for AuraKey (excludes secrets)."""

    model: str = DEFAULT_MODEL
    api_version: str = DEFAULT_API_VERSION
    mode: TranscriptionMode = "SMART"
    language_codes: list[str] = field(default_factory=list)
    custom_vocabulary: list[str] = field(default_factory=list)
    sample_rate: int = 16000
    chunk_ms: int = 100
    pre_connect_buffer_s: float = 5.0
    hotkey: str = "ctrl_r"
    double_tap_ms: int = 350
    hold_threshold_ms: int = 250
    paste_shortcut: str = "ctrl+v"
    paste_restore_delay_ms: int = 180
    finalize_timeout_s: float = 6.0
    max_session_s: int = 540
    min_audio_ms: int = 200
    enable_history: bool = True
    history_path: Path = field(default_factory=lambda: DEFAULT_HISTORY_PATH)
    input_device: int | str | None = None

    def validate(self) -> None:
        """Validate settings against API and audio constraints."""
        if self.mode not in ("SMART", "VERBATIM"):
            raise ConfigError(f"Unsupported mode: {self.mode!r}. Use SMART or VERBATIM.")
        if self.sample_rate not in ALLOWED_SAMPLE_RATES:
            raise ConfigError(
                f"Unsupported sample_rate: {self.sample_rate}. "
                f"Allowed values: {ALLOWED_SAMPLE_RATES}."
            )
        if not (20 <= self.chunk_ms <= 500):
            raise ConfigError("chunk_ms must be between 20 and 500.")
        if self.pre_connect_buffer_s <= 0:
            raise ConfigError("pre_connect_buffer_s must be positive.")
        if len(self.custom_vocabulary) > MAX_CUSTOM_VOCABULARY:
            raise ConfigError(
                f"custom_vocabulary supports at most {MAX_CUSTOM_VOCABULARY} terms."
            )
        if not (10 <= self.max_session_s <= 600):
            raise ConfigError("max_session_s must be between 10 and 600.")
        if self.finalize_timeout_s <= 0:
            raise ConfigError("finalize_timeout_s must be positive.")
        if self.paste_restore_delay_ms < 0:
            raise ConfigError("paste_restore_delay_ms cannot be negative.")

    @property
    def chunk_frames(self) -> int:
        """Number of mono PCM samples per audio chunk."""
        return (self.sample_rate * self.chunk_ms) // 1000

    @property
    def chunk_bytes(self) -> int:
        """Number of bytes per 16-bit mono PCM chunk."""
        return self.chunk_frames * 2

    def to_safe_dict(self) -> dict[str, object]:
        """Serialize config without secrets."""
        data = asdict(self)
        data["history_path"] = str(self.history_path)
        return data


def _parse_bool(value: str) -> bool:
    return value.strip().lower() in ("1", "true", "yes", "on")


def _parse_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def load_config(config_path: Path | None = None) -> AppConfig:
    """Load config from defaults, optional JSON file, and AURAKEY_* env vars."""
    load_dotenv()
    cfg = AppConfig()

    target = config_path if config_path is not None else DEFAULT_CONFIG_PATH
    if target.is_file():
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ConfigError(f"Config file must contain a JSON object: {target}")
        if "api_key" in raw or "gemini_api_key" in raw:
            raise ConfigError(
                "Do not put API keys in config JSON. Set GEMINI_API_KEY in the environment."
            )
        for key, val in raw.items():
            if not hasattr(cfg, key):
                raise ConfigError(f"Unknown config key: {key!r}")
            if key == "history_path":
                setattr(cfg, key, Path(str(val)).expanduser())
            else:
                setattr(cfg, key, val)

    if env_model := os.environ.get("AURAKEY_MODEL"):
        cfg.model = env_model.strip()
    if env_mode := os.environ.get("AURAKEY_MODE"):
        cfg.mode = env_mode.strip().upper()  # type: ignore[assignment]
    if env_langs := os.environ.get("AURAKEY_LANGUAGE_CODES"):
        cfg.language_codes = _parse_csv(env_langs)
    if env_vocab := os.environ.get("AURAKEY_CUSTOM_VOCABULARY"):
        cfg.custom_vocabulary = _parse_csv(env_vocab)
    if env_hotkey := os.environ.get("AURAKEY_HOTKEY"):
        cfg.hotkey = env_hotkey.strip().lower()
    if env_paste := os.environ.get("AURAKEY_PASTE_SHORTCUT"):
        cfg.paste_shortcut = env_paste.strip().lower()
    if env_history := os.environ.get("AURAKEY_ENABLE_HISTORY"):
        cfg.enable_history = _parse_bool(env_history)
    if env_history_path := os.environ.get("AURAKEY_HISTORY_PATH"):
        cfg.history_path = Path(env_history_path).expanduser()
    if env_sample_rate := os.environ.get("AURAKEY_SAMPLE_RATE"):
        cfg.sample_rate = int(env_sample_rate)

    cfg.validate()
    return cfg


def get_api_key() -> str:
    """Return GEMINI_API_KEY from environment, or raise ConfigError."""
    load_dotenv()
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key or key == "your_gemini_api_key_here":
        raise ConfigError(
            "GEMINI_API_KEY is not set. Export it in your shell or add it to a local .env file."
        )
    return key
