"""Zero-token verified macro recorder & replayer backed by SQLite."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any

from core.memory import MemoryStore
from tools.registry import ToolRegistry


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MacroEngine:
    """Persist and replay verified CDP/UIA/GUI tool sequences with 0 LLM tokens."""

    def __init__(self, memory: MemoryStore, registry: ToolRegistry) -> None:
        self.memory = memory
        self.registry = registry
        self._init_schema()

    def _init_schema(self) -> None:
        with self.memory._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS kairo_macros (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    description TEXT DEFAULT '',
                    steps_json TEXT NOT NULL,
                    run_count INTEGER DEFAULT 0,
                    last_run_at TEXT,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def save(self, name: str, steps: list[dict[str, Any]], description: str = "") -> dict[str, Any]:
        clean = (name or "").strip()
        if not clean:
            return {"ok": False, "error": "Makro adı boş olamaz."}
        if not isinstance(steps, list) or not steps:
            return {"ok": False, "error": "En az 1 adım (steps) verilmelidir."}
        sanitized: list[dict[str, Any]] = []
        for s in steps[:40]:
            if not isinstance(s, dict) or not str(s.get("tool", "")).strip():
                continue
            args = s.get("args") if isinstance(s.get("args"), dict) else {}
            sanitized.append({"tool": str(s["tool"]).strip(), "args": args})
        if not sanitized:
            return {"ok": False, "error": "Geçerli araç adımı bulunamadı."}

        now = _utc_now()
        payload = json.dumps(sanitized, ensure_ascii=False)
        with self.memory._connect() as conn:
            conn.execute(
                """
                INSERT INTO kairo_macros (name, description, steps_json, run_count, updated_at)
                VALUES (?, ?, ?, 0, ?)
                ON CONFLICT(name) DO UPDATE SET
                    description = excluded.description,
                    steps_json = excluded.steps_json,
                    updated_at = excluded.updated_at
                """,
                (clean, (description or "").strip(), payload, now),
            )
        return {"ok": True, "name": clean, "steps_count": len(sanitized), "updated_at": now}

    def list_macros(self) -> dict[str, Any]:
        with self.memory._connect() as conn:
            rows = conn.execute(
                "SELECT name, description, steps_json, run_count, last_run_at, updated_at "
                "FROM kairo_macros ORDER BY updated_at DESC"
            ).fetchall()
        items = []
        for r in rows:
            try:
                steps = json.loads(r["steps_json"])
            except json.JSONDecodeError:
                steps = []
            items.append(
                {
                    "name": r["name"],
                    "description": r["description"],
                    "steps_count": len(steps),
                    "run_count": int(r["run_count"] or 0),
                    "last_run_at": r["last_run_at"],
                    "updated_at": r["updated_at"],
                }
            )
        return {"ok": True, "count": len(items), "macros": items}

    def delete(self, name: str) -> dict[str, Any]:
        clean = (name or "").strip()
        with self.memory._connect() as conn:
            cur = conn.execute("DELETE FROM kairo_macros WHERE lower(name) = lower(?)", (clean,))
            deleted = cur.rowcount > 0
        return {"ok": deleted, "name": clean}

    async def run(self, name: str) -> dict[str, Any]:
        clean = (name or "").strip()
        with self.memory._connect() as conn:
            row = conn.execute(
                "SELECT name, steps_json FROM kairo_macros WHERE lower(name) = lower(?)",
                (clean,),
            ).fetchone()
        if not row:
            return {"ok": False, "error": f"Makro bulunamadı: {clean}"}

        try:
            steps = json.loads(row["steps_json"])
        except json.JSONDecodeError:
            return {"ok": False, "error": "Makro adımları bozuk JSON içeriyor."}

        t0 = time.perf_counter()
        results: list[dict[str, Any]] = []
        all_ok = True
        for idx, step in enumerate(steps, start=1):
            tool_name = str(step.get("tool", "")).strip()
            args = step.get("args") if isinstance(step.get("args"), dict) else {}
            if tool_name == "macro_run":
                results.append({"step": idx, "tool": tool_name, "ok": False, "error": "Özyinelemeli makro yasak."})
                all_ok = False
                break
            out = await self.registry.execute(tool_name, args)
            ok = bool(out.get("ok", True)) if isinstance(out, dict) else True
            results.append({"step": idx, "tool": tool_name, "ok": ok})
            if not ok:
                all_ok = False
                break

        now = _utc_now()
        with self.memory._connect() as conn:
            conn.execute(
                "UPDATE kairo_macros SET run_count = run_count + 1, last_run_at = ? WHERE lower(name) = lower(?)",
                (now, row["name"]),
            )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": all_ok,
            "name": row["name"],
            "elapsed_ms": elapsed_ms,
            "steps_executed": len(results),
            "results": results,
            "tokens_used": 0,
        }


def register_macro_tools(registry: ToolRegistry, memory: MemoryStore) -> MacroEngine:
    """Register zero-token macro recording and replay tools."""
    engine = MacroEngine(memory, registry)
    registry.register(
        name="macro_save",
        description="Başarıyla çalışan CDP/UIA/GUI araç adımlarını kaydeder; sonraki çalışmalarda 0 token ile tekrarlanır.",
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "description": {"type": "string", "default": ""},
                "steps": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Örn: [{'tool': 'cdp_click_text', 'args': {'text': 'Oyna'}}]",
                },
            },
            "required": ["name", "steps"],
        },
        handler=engine.save,
    )
    registry.register(
        name="macro_run",
        description="Kayıtlı bir makroyu LLM çağırmadan (0 token) doğrudan tekrar oynatır.",
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
        handler=engine.run,
    )
    registry.register(
        name="macro_list",
        description="Kayıtlı tüm zero-token makroları ve çalışma sayılarını listeler.",
        parameters={"type": "object", "properties": {}},
        handler=engine.list_macros,
    )
    registry.register(
        name="macro_delete",
        description="Kayıtlı bir makroyu siler.",
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
        handler=engine.delete,
    )
    return engine
