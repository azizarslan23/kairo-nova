"""Unit tests for J.A.R.V.I.S. research PDF, calendar/meetings, and Twitter/X automation modules."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import Settings
from core.agent import JarvisAgent
from core.memory import MemoryStore
from core.safety import ApprovalManager, assess_tool_risk
from scheduler.task_scheduler import TaskScheduler
from tools.calendar_tools import register_calendar_tools
from tools.registry import ToolRegistry
from tools.research_pdf_tools import create_pdf_report, register_research_pdf_tools
from tools.twitter_tools import register_twitter_tools


def test_pdf_report_creation(tmp_path: Path) -> None:
    out_file = tmp_path / "yapay_zeka_raporu.pdf"
    res = create_pdf_report(
        title="Yapay Zeka Gelişmeleri 2026",
        content=(
            "## Yönetici Özeti\n"
            "Türkçe karakter testi: ç, ğ, ı, İ, ö, ş, ü.\n\n"
            "- Madde 1: Otomatik araştırma\n"
            "- Madde 2: PDF çıktı üretimi\n"
        ),
        output_path=str(out_file),
        sources=[{"title": "Örnek Kaynak", "url": "https://example.com"}],
        default_dir=tmp_path,
    )
    assert res["ok"] is True
    assert Path(res["pdf_path"]).exists()
    assert res["size_bytes"] > 100
    assert Path(res["pdf_path"]).read_bytes()[:4] == b"%PDF"


def test_calendar_crud_and_ics_export(tmp_path: Path) -> None:
    async def _run() -> None:
        settings = Settings(
            data_dir=tmp_path,
            screenshots_dir=tmp_path / "shots",
            db_path=tmp_path / "cal.db",
        )
        memory = MemoryStore(settings.db_path)
        registry = ToolRegistry()
        register_calendar_tools(registry, settings, memory, scheduler=None)

        created = await registry.execute(
            "create_calendar_event",
            {
                "title": "Haftalık Ekip Toplantısı",
                "start_at": "2026-12-25 14:30",
                "duration_minutes": 45,
                "location": "Google Meet",
                "attendees": "ekip@ornek.com",
                "notes": "Q1 planlama",
            },
        )
        assert created["ok"] is True
        event = created["event"]
        assert event["title"] == "Haftalık Ekip Toplantısı"
        assert event["end_at"] == "2026-12-25 15:15"
        ics_path = Path(event["ics_path"])
        assert ics_path.exists()
        ics_text = ics_path.read_text(encoding="utf-8")
        assert "BEGIN:VEVENT" in ics_text
        assert "SUMMARY:Haftalık Ekip Toplantısı" in ics_text

        listed = await registry.execute("list_calendar_events", {"date_from": "2026-12-20"})
        assert listed["ok"] is True
        assert listed["count"] == 1

        updated = await registry.execute(
            "update_calendar_event",
            {"event_id": event["id"], "location": "Ofis Toplantı Odası"},
        )
        assert updated["ok"] is True
        assert updated["event"]["location"] == "Ofis Toplantı Odası"

        deleted = await registry.execute("delete_calendar_event", {"event_id": event["id"]})
        assert deleted["ok"] is True

        listed_after = await registry.execute("list_calendar_events", {"date_from": "2026-12-20"})
        assert listed_after["count"] == 0

    asyncio.run(_run())


def test_twitter_automation_and_draft_queue(tmp_path: Path) -> None:
    async def _run() -> None:
        settings = Settings(
            data_dir=tmp_path,
            screenshots_dir=tmp_path / "shots",
            db_path=tmp_path / "tw.db",
            twitter_api_key="",
            twitter_api_secret="",
            twitter_access_token="",
            twitter_access_token_secret="",
        )
        memory = MemoryStore(settings.db_path)
        registry = ToolRegistry()
        agent = JarvisAgent(settings, None, memory, registry, ApprovalManager())  # type: ignore[arg-type]
        scheduler = TaskScheduler(agent=agent, memory=memory)
        scheduler.register_tools(registry)
        register_twitter_tools(registry, settings, memory, scheduler=scheduler)
        scheduler.start()
        try:
            auto_res = await registry.execute(
                "create_twitter_automation",
                {
                    "name": "Günlük Teknoloji",
                    "topic": "Yapay zeka ve yazılım geliştirme",
                    "tweets_per_day": 3,
                    "hashtags": "#AI #Yazılım",
                    "auto_post": False,
                },
            )
            assert auto_res["ok"] is True
            auto = auto_res["automation"]
            assert auto["tweets_per_day"] == 3
            assert len(auto["posting_times"]) == 3
            assert len(auto["task_ids"]) == 3

            tweet_res = await registry.execute(
                "post_tweet",
                {"text": "Merhaba X! Jarvis otomasyon testi. #AI", "automation_id": auto["id"]},
            )
            assert tweet_res["ok"] is True
            assert tweet_res["mode"] == "draft"

            queue = await registry.execute("get_tweet_queue", {"status": "draft"})
            assert queue["ok"] is True
            assert queue["count"] == 1

            autos = await registry.execute("list_twitter_automations", {})
            assert autos["ok"] is True
            assert autos["count"] == 1

            deleted = await registry.execute("delete_twitter_automation", {"automation_id": auto["id"]})
            assert deleted["ok"] is True
            assert len(deleted["removed_tasks"]) == 3
        finally:
            scheduler.shutdown()

    asyncio.run(_run())


def test_new_modules_safety_rules() -> None:
    assert assess_tool_risk("post_tweet", {"text": "Test tweet"}).requires_approval is True
    assert assess_tool_risk("delete_calendar_event", {"event_id": 1}).requires_approval is True
    assert assess_tool_risk("delete_twitter_automation", {"automation_id": 1}).requires_approval is True
    assert assess_tool_risk("list_calendar_events", {}).requires_approval is False
    assert assess_tool_risk("research_and_save_pdf", {"topic": "Python"}).requires_approval is False


def test_research_pdf_tool_registration(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path,
        screenshots_dir=tmp_path / "shots",
        db_path=tmp_path / "pdf.db",
    )
    registry = ToolRegistry()
    register_research_pdf_tools(registry, settings)
    names = registry.list_names()
    assert "create_pdf_report" in names
    assert "research_and_save_pdf" in names
