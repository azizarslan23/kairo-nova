"""Unit tests for J.A.R.V.I.S. Stark Suite (10 Iron Man features + smart model routing)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import Settings
from core.memory import MemoryStore
from core.safety import assess_tool_risk
from tools.registry import ToolRegistry
from tools.stark_suite import analyze_project_health, analyze_text_stats, register_stark_suite_tools


def test_stark_store_notes_todos_and_organizer(tmp_path: Path) -> None:
    async def _run() -> None:
        settings = Settings(
            data_dir=tmp_path,
            screenshots_dir=tmp_path / "shots",
            db_path=tmp_path / "stark.db",
        )
        memory = MemoryStore(settings.db_path)
        registry = ToolRegistry()
        register_stark_suite_tools(registry, settings, memory, scheduler=None)

        # Notes
        n = await registry.execute("save_note", {"title": "Fikir", "content": "Jarvis HUD", "tags": "ai"})
        assert n["ok"] is True
        notes = await registry.execute("list_notes", {"query": "HUD"})
        assert notes["count"] == 1
        assert assess_tool_risk("delete_note", {"note_id": n["note"]["id"]}).requires_approval is True
        deleted = await registry.execute("delete_note", {"note_id": n["note"]["id"]})
        assert deleted["ok"] is True

        # Todos
        t = await registry.execute("add_todo", {"title": "Testleri çalıştır", "priority": "high"})
        assert t["ok"] is True
        todos = await registry.execute("list_todos", {})
        assert todos["count"] == 1
        done = await registry.execute("complete_todo", {"todo_id": t["todo"]["id"]})
        assert done["ok"] is True
        todos_after = await registry.execute("list_todos", {})
        assert todos_after["count"] == 0

        # Folder organizer (preview then real)
        messy = tmp_path / "messy"
        messy.mkdir()
        (messy / "a.pdf").write_text("x", encoding="utf-8")
        (messy / "b.png").write_text("x", encoding="utf-8")
        (messy / "c.py").write_text("print(1)\n", encoding="utf-8")

        preview = await registry.execute("organize_folder", {"folder_path": str(messy), "dry_run": True})
        assert preview["ok"] is True
        assert preview["file_count"] == 3
        assert (messy / "a.pdf").exists()
        assert assess_tool_risk("organize_folder", {"folder_path": str(messy), "dry_run": False}).requires_approval is True
        assert assess_tool_risk("organize_folder", {"folder_path": str(messy), "dry_run": True}).requires_approval is False

        applied = await registry.execute("organize_folder", {"folder_path": str(messy), "dry_run": False})
        assert applied["ok"] is True
        assert (messy / "PDF_Belgeler" / "a.pdf").exists()
        assert (messy / "Gorseller" / "b.png").exists()
        assert (messy / "Kodlar" / "c.py").exists()

    asyncio.run(_run())


def test_project_health_and_text_stats(tmp_path: Path) -> None:
    proj = tmp_path / "sample_proj"
    proj.mkdir()
    (proj / "app.py").write_text("# TODO: optimize\nprint('hello')\n", encoding="utf-8")
    health = analyze_project_health(str(proj))
    assert health["ok"] is True
    assert health["total_files"] == 1
    assert health["todo_fixme_count"] == 1

    stats = analyze_text_stats("Merhaba Jarvis. Bugün neler yapıyoruz?")
    assert stats["ok"] is True
    assert stats["words"] == 5
    assert stats["sentences"] == 2
