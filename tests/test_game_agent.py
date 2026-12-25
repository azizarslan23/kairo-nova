"""Unit tests for tools/game_agent.py (launcher discovery, playbook memory, registration)."""

from __future__ import annotations

from pathlib import Path

from config import Settings
from core.memory import MemoryStore
from tools.game_agent import (
    GamePlaybookStore,
    discover_installed_apps,
    register_game_agent_tools,
)
from tools.registry import ToolRegistry


def test_register_game_agent_tools(tmp_path: Path) -> None:
    registry = ToolRegistry()
    settings = Settings()
    settings.data_dir = tmp_path / "data"
    memory = MemoryStore(tmp_path / "game.db")

    register_game_agent_tools(registry, settings, memory)
    names = set(registry.list_names())
    assert {
        "discover_installed_apps",
        "launch_any_app",
        "gui_hold_key",
        "gui_drag",
        "gui_move_mouse",
        "gui_act_and_observe",
        "save_game_playbook",
        "get_game_playbook",
        "list_game_playbooks",
    }.issubset(names)


def test_game_playbook_persistence_and_merge(tmp_path: Path) -> None:
    memory = MemoryStore(tmp_path / "playbook.db")
    store = GamePlaybookStore(memory)

    r1 = store.save_playbook(
        app_name="Football Manager 27",
        controls="Space: Devam et",
        strategy="4-2-3-1 gegenpress",
        lessons="İlk maçta kondisyon düştü",
    )
    assert r1["ok"] is True and r1["sessions_count"] == 1

    r2 = store.save_playbook(
        app_name="Football Manager 27",
        lessons="Rotasyon yapmak maç sonu golleri azalttı",
    )
    assert r2["ok"] is True and r2["sessions_count"] == 2

    loaded = store.get_playbook("Football Manager")
    assert loaded["ok"] is True and loaded["found"] is True
    pb = loaded["playbook"]
    assert "Space: Devam et" in pb["controls"]
    assert "4-2-3-1 gegenpress" in pb["strategy"]
    assert "Rotasyon" in pb["lessons"]

    listed = store.list_playbooks()
    assert listed["ok"] is True and listed["count"] == 1


def test_discover_installed_apps_returns_desktop_games() -> None:
    res = discover_installed_apps(query="Football", limit=10)
    assert res["ok"] is True
    assert isinstance(res["apps"], list)
