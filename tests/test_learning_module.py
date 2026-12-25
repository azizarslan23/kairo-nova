"""Unit tests for J.A.R.V.I.S. YouTube learning, skill library, and background activity tracker."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import Settings
from core.activity_tracker import categorize_activity, is_sensitive_window
from core.memory import MemoryStore
from core.safety import assess_tool_risk
from tools.learning_tools import extract_youtube_video_id, register_learning_tools
from tools.registry import ToolRegistry


def test_youtube_id_extraction() -> None:
    vid = "abc123DEF45"
    assert extract_youtube_video_id(vid) == vid
    assert extract_youtube_video_id("https://www." + "youtube.com/watch?v=" + vid) == vid
    assert extract_youtube_video_id("https://" + "youtu.be/" + vid + "?t=42") == vid
    assert extract_youtube_video_id("https://www." + "youtube.com/shorts/" + vid) == vid
    assert extract_youtube_video_id("not-a-valid-video-id") is None


def test_activity_categorization_and_privacy_filter() -> None:
    assert categorize_activity("Code.exe", "agent.py - jarvis - Visual Studio Code") == "kodlama"
    assert categorize_activity("pwsh.exe", "Windows PowerShell") == "terminal"
    assert categorize_activity("chrome.exe", "YouTube - Python Tutorial") == "arastirma"
    assert categorize_activity("Discord.exe", "#genel - Discord") == "iletisim"
    assert is_sensitive_window("Garanti BBVA İnternet Bankacılığı") is True
    assert is_sensitive_window("Bitwarden - Vault") is True
    assert is_sensitive_window("agent.py - Visual Studio Code") is False


def test_learning_store_and_activity_summary(tmp_path: Path) -> None:
    async def _run() -> None:
        settings = Settings(
            data_dir=tmp_path,
            screenshots_dir=tmp_path / "shots",
            db_path=tmp_path / "learn.db",
            enable_activity_tracker=True,
            activity_poll_seconds=15,
        )
        memory = MemoryStore(settings.db_path)
        registry = ToolRegistry()
        store, tracker = register_learning_tools(registry, settings, memory)

        skill = store.save_skill(
            title="Python Sanal Ortam Kurulumu",
            summary="venv oluşturup paketleri kurma akışı.",
            steps="1. python -m venv .venv\n2. pip install -r requirements.txt",
            commands="python -m venv .venv",
            source_type="youtube",
            source_url="abc123DEF45",
            category="kodlama",
        )
        assert skill["id"] > 0
        assert store.mark_skill_used(skill["id"]) is True
        found = store.list_skills(query="Sanal Ortam")
        assert len(found) == 1
        assert found[0]["times_used"] == 1

        # Privacy-filtered recording
        assert await tracker.record_sample("Code.exe", "main.py - Visual Studio Code", 120) is True
        assert await tracker.record_sample("chrome.exe", "Garanti Banka Şifre Ekranı", 60) is False

        summary = store.summarize_activity(hours=24)
        assert summary["samples"] == 1
        assert summary["total_minutes"] == 2.0
        assert summary["categories"][0]["category"] == "kodlama"
        assert len(summary["suggestions"]) >= 1

        assert assess_tool_risk("delete_learned_skill", {"skill_id": skill["id"]}).requires_approval is True
        assert assess_tool_risk("learn_from_youtube", {"url": "abc123DEF45"}).requires_approval is False
        assert store.delete_skill(skill["id"]) is True

    asyncio.run(_run())
