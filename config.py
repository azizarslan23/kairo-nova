"""Centralized configuration loader for Jarvis."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent
try:
    load_dotenv(BASE_DIR / ".env")
except PermissionError:
    pass


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on", "evet"}


def _parse_int_list(value: str | None) -> list[int]:
    if not value:
        return []
    result: list[int] = []
    for part in value.split(","):
        part = part.strip()
        if part.isdigit() or (part.startswith("-") and part[1:].isdigit()):
            result.append(int(part))
    return result


def _parse_optional_int(value: str | None) -> int | None:
    if not value:
        return None
    v = value.strip()
    if v.isdigit() or (v.startswith("-") and v[1:].isdigit()):
        return int(v)
    return None


@dataclass
class Settings:
    """Application settings loaded from environment variables."""

    assistant_name: str = field(default_factory=lambda: os.getenv("ASSISTANT_NAME", "K.A.I.R.O.").strip())
    assistant_tagline: str = field(default_factory=lambda: os.getenv("ASSISTANT_TAGLINE", "Kişisel Akıllı İşlem & Rehber Operatörü").strip())
    base_dir: Path = BASE_DIR
    data_dir: Path = field(default_factory=lambda: BASE_DIR / "data")
    screenshots_dir: Path = field(default_factory=lambda: BASE_DIR / "data" / "screenshots")
    db_path: Path = field(default_factory=lambda: BASE_DIR / "data" / "jarvis_memory.db")

    # LLM — Upgraded Multi-Tier Brain (Fast + Deep Reasoning)
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "gemini").strip().lower())
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", "").strip())
    gemini_model: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip())
    gemini_deep_model: str = field(default_factory=lambda: os.getenv("GEMINI_DEEP_MODEL", "gemini-2.5-pro").strip())
    openrouter_api_key: str = field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY", "").strip())
    openrouter_model: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_MODEL", "google/gemini-2.5-flash").strip()
    )
    openrouter_deep_model: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_DEEP_MODEL", "anthropic/claude-sonnet-4").strip()
    )
    smart_model_routing: bool = field(
        default_factory=lambda: _parse_bool(os.getenv("SMART_MODEL_ROUTING"), True)
    )

    # Telegram
    telegram_bot_token: str = field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", "").strip())
    telegram_allowed_user_ids: list[int] = field(
        default_factory=lambda: _parse_int_list(os.getenv("TELEGRAM_ALLOWED_USER_IDS"))
    )

    # Discord
    discord_bot_token: str = field(default_factory=lambda: os.getenv("DISCORD_BOT_TOKEN", "").strip())
    discord_allowed_user_ids: list[int] = field(
        default_factory=lambda: _parse_int_list(os.getenv("DISCORD_ALLOWED_USER_IDS"))
    )
    discord_default_channel_id: int | None = field(
        default_factory=lambda: _parse_optional_int(os.getenv("DISCORD_DEFAULT_CHANNEL_ID"))
    )

    # SMTP Email
    smtp_host: str = field(default_factory=lambda: os.getenv("SMTP_HOST", "smtp.gmail.com").strip())
    smtp_port: int = field(default_factory=lambda: int(os.getenv("SMTP_PORT", "587")))
    smtp_user: str = field(default_factory=lambda: os.getenv("SMTP_USER", "").strip())
    smtp_password: str = field(default_factory=lambda: os.getenv("SMTP_PASSWORD", "").strip())

    # Safety & Agent
    autonomous_mode: bool = field(default_factory=lambda: _parse_bool(os.getenv("AUTONOMOUS_MODE"), False))
    max_agent_steps: int = field(default_factory=lambda: int(os.getenv("MAX_AGENT_STEPS", "0")))
    run_until_stopped: bool = field(
        default_factory=lambda: os.getenv("KAIRO_RUN_UNTIL_STOPPED", "true").lower() in ("1", "true", "yes")
    )
    command_timeout_seconds: int = field(default_factory=lambda: int(os.getenv("COMMAND_TIMEOUT_SECONDS", "30")))
    reasoning_effort: str = field(default_factory=lambda: os.getenv("REASONING_EFFORT", "minimal").strip().lower())

    # Browser
    headless_browser: bool = field(default_factory=lambda: _parse_bool(os.getenv("HEADLESS_BROWSER"), True))
    browser_idle_timeout_seconds: int = field(
        default_factory=lambda: int(os.getenv("BROWSER_IDLE_TIMEOUT_SECONDS", "300"))
    )

    # Local Voice
    enable_voice_local: bool = field(default_factory=lambda: _parse_bool(os.getenv("ENABLE_VOICE_LOCAL"), False))
    voice_trigger_mode: str = field(default_factory=lambda: os.getenv("VOICE_TRIGGER_MODE", "wakeword").strip().lower())
    voice_hotkey: str = field(default_factory=lambda: os.getenv("VOICE_HOTKEY", "ctrl+shift+k").strip())
    voice_wakeword: str = field(default_factory=lambda: os.getenv("VOICE_WAKEWORD", "kairo").strip().lower())
    voice_language: str = field(default_factory=lambda: os.getenv("VOICE_LANGUAGE", "tr-TR").strip())
    tts_voice: str = field(default_factory=lambda: os.getenv("TTS_VOICE", "tr-TR-AhmetNeural").strip())
    voice_fx_preset: str = field(default_factory=lambda: os.getenv("VOICE_FX_PRESET", "kairo").strip().lower())

    # K.A.I.R.O. Live Operator (Skydive-style)
    auto_live_vision: bool = field(default_factory=lambda: _parse_bool(os.getenv("AUTO_LIVE_VISION"), True))
    live_input_toggle_hotkey: str = field(default_factory=lambda: os.getenv("LIVE_INPUT_TOGGLE_HOTKEY", "ctrl+shift+d").strip())
    live_speed_mode: str = field(default_factory=lambda: os.getenv("LIVE_SPEED_MODE", "default").strip().lower())
    live_mouse_speed: float = field(default_factory=lambda: float(os.getenv("LIVE_MOUSE_SPEED", "1.0")))
    live_review_pause_seconds: float = field(default_factory=lambda: float(os.getenv("LIVE_REVIEW_PAUSE_SECONDS", "2.0")))

    # X (Twitter) Automation API (optional — draft queue works without keys)
    twitter_api_key: str = field(default_factory=lambda: os.getenv("TWITTER_API_KEY", "").strip())
    twitter_api_secret: str = field(default_factory=lambda: os.getenv("TWITTER_API_SECRET", "").strip())
    twitter_access_token: str = field(default_factory=lambda: os.getenv("TWITTER_ACCESS_TOKEN", "").strip())
    twitter_access_token_secret: str = field(
        default_factory=lambda: os.getenv("TWITTER_ACCESS_TOKEN_SECRET", "").strip()
    )

    # Calendar / Meetings
    calendar_reminder_minutes: int = field(
        default_factory=lambda: int(os.getenv("CALENDAR_REMINDER_MINUTES", "15"))
    )

    # Background Activity Tracker & Self-Learning
    enable_activity_tracker: bool = field(
        default_factory=lambda: _parse_bool(os.getenv("ENABLE_ACTIVITY_TRACKER"), True)
    )
    activity_poll_seconds: int = field(
        default_factory=lambda: int(os.getenv("ACTIVITY_POLL_SECONDS", "15"))
    )

    def __post_init__(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.screenshots_dir.mkdir(parents=True, exist_ok=True)

    @property
    def active_model(self) -> str:
        return self.openrouter_model if self.llm_provider == "openrouter" else self.gemini_model

    @property
    def active_deep_model(self) -> str:
        return self.openrouter_deep_model if self.llm_provider == "openrouter" else self.gemini_deep_model

    @property
    def active_api_key(self) -> str:
        return self.openrouter_api_key if self.llm_provider == "openrouter" else self.gemini_api_key

    @property
    def active_base_url(self) -> str:
        if self.llm_provider == "openrouter":
            return "https://openrouter.ai/api/v1"
        return "https://generativelanguage.googleapis.com/v1beta/openai/"
