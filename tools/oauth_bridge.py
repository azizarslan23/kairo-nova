"""External service & OAuth readiness inspector (never exposes secret values)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from config import Settings
from tools.registry import ToolRegistry


def check_external_integrations_status(settings: Settings) -> dict[str, Any]:
    """Report which external APIs/OAuth bridges are configured (boolean only, zero secrets leaked)."""
    project_root = Path(__file__).resolve().parent.parent

    def _has_env(*keys: str) -> bool:
        return all(bool(os.getenv(k, "").strip()) for k in keys)

    google_creds = (
        (project_root / "credentials.json").exists()
        or (settings.data_dir / "google_credentials.json").exists()
        or _has_env("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET")
    )

    integrations = {
        "gemini": {
            "configured": bool(getattr(settings, "gemini_api_key", "")),
            "model": getattr(settings, "gemini_model", ""),
        },
        "openrouter": {
            "configured": bool(getattr(settings, "openrouter_api_key", "")),
        },
        "twitter_oauth1": {
            "configured": _has_env(
                "TWITTER_API_KEY",
                "TWITTER_API_SECRET",
                "TWITTER_ACCESS_TOKEN",
                "TWITTER_ACCESS_TOKEN_SECRET",
            ),
            "note": "Canlı tweet için OAuth 1.0a 'Read and write' yetkisi gerekir.",
        },
        "twitter_oauth2": {
            "configured": _has_env("TWITTER_CLIENT_ID", "TWITTER_CLIENT_SECRET"),
            "note": "İsteğe bağlı OAuth 2.0 kullanıcı bağlamı anahtarları.",
        },
        "google_workspace_oauth": {
            "configured": google_creds,
            "note": "Google Takvim/Gmail canlı senkronizasyonu için credentials.json veya GOOGLE_OAUTH_* anahtarları gerekir.",
        },
        "telegram": {
            "configured": bool(getattr(settings, "telegram_bot_token", "")),
        },
        "discord": {
            "configured": bool(getattr(settings, "discord_bot_token", "")),
        },
    }

    ready_count = sum(1 for v in integrations.values() if v.get("configured"))
    return {
        "ok": True,
        "ready_count": ready_count,
        "total_integrations": len(integrations),
        "integrations": integrations,
    }


def register_oauth_bridge_tools(registry: ToolRegistry, settings: Settings) -> None:
    """Register external integration & OAuth readiness inspection tool."""
    registry.register(
        name="check_external_integrations_status",
        description=(
            "Gemini, OpenRouter, X (OAuth 1.0a / 2.0), Google Takvim/Gmail OAuth, Telegram ve Discord "
            "bağlantılarının yapılandırma durumunu gizli anahtarları göstermeden kontrol eder."
        ),
        parameters={"type": "object", "properties": {}},
        handler=lambda: check_external_integrations_status(settings),
    )
