"""Unit tests for tools/self_evolution.py (offline-safe)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from config import Settings
from core.memory import MemoryStore
from tools.registry import ToolRegistry
from tools.self_evolution import (
    EvolutionStore,
    _assess_gap,
    register_self_evolution_tools,
    run_self_audit,
    scan_ai_ecosystem_radar,
)


def test_register_and_schedule_dedup(tmp_path: Path) -> None:
    memory = MemoryStore(tmp_path / "test.db")
    settings = Settings()
    registry = ToolRegistry()
    register_self_evolution_tools(registry, settings, memory, scheduler=None)

    names = set(registry.list_names())
    assert {
        "run_self_audit",
        "scan_ai_ecosystem_radar",
        "list_evolution_proposals",
        "update_evolution_proposal",
        "enable_auto_evolution_radar",
    }.issubset(names)

    first = registry._tools["enable_auto_evolution_radar"].handler(interval_hours=6)
    second = registry._tools["enable_auto_evolution_radar"].handler(interval_hours=6)
    assert first["ok"] is True and first["already_scheduled"] is False
    assert second["ok"] is True and second["already_scheduled"] is True


def test_assess_gap_and_radar_mocked(tmp_path: Path) -> None:
    settings = Settings()
    settings.data_dir = tmp_path / "data"
    memory = MemoryStore(tmp_path / "radar.db")
    store = EvolutionStore(memory)

    status_miss, _ = _assess_gap("Claude Code adds hooks and MCP", "")
    assert status_miss == "missing"

    status_has, _ = _assess_gap("Grok DeepSearch update", "")
    assert status_has == "has"

    fake_news = [
        {
            "title": "Claude Code introduces new MCP hook automation",
            "url": "urn:test:claude-mcp-hooks",
            "published_at": "Fri, 18 Dec 2026 15:00:00 GMT",
            "snippet": "Developers can run hooks automatically before tool calls.",
        },
        {
            "title": "Grok DeepSearch gets faster",
            "url": "urn:test:grok-deepsearch",
            "published_at": "Fri, 18 Dec 2026 14:00:00 GMT",
            "snippet": "Improved multi-step research synthesis.",
        },
    ]

    with patch("tools.self_evolution._search_google_news_rss", return_value=fake_news):
        res1 = scan_ai_ecosystem_radar(settings=settings, store=store, max_per_source=2)
        res2 = scan_ai_ecosystem_radar(settings=settings, store=store, max_per_source=2)

    assert res1["ok"] is True
    assert res1["new_count"] == 2
    assert res1["actionable_count"] == 1
    assert res2["new_count"] == 0  # Deduplicated

    proposals = store.list_proposals(status="pending")
    assert len(proposals) == 2
    mcp_item = [p for p in proposals if p["gap_status"] == "missing"][0]
    assert mcp_item["draft_path"] and Path(mcp_item["draft_path"]).exists()

    assert store.update_proposal_status(mcp_item["id"], "approved", "İyi fikir") is True
    assert len(store.list_proposals(status="approved")) == 1


def test_self_audit_fast(tmp_path: Path) -> None:
    settings = Settings()
    memory = MemoryStore(tmp_path / "audit.db")
    store = EvolutionStore(memory)
    registry = ToolRegistry()
    register_self_evolution_tools(registry, settings, memory, scheduler=None)

    res = run_self_audit(settings=settings, store=store, registry=registry, check_outdated=False)
    assert res["ok"] is True
    assert res["checked_files"] >= 10
    assert res["registered_tools_count"] == 6
    assert res["syntax_errors"] == []
