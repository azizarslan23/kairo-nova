"""J.A.R.V.I.S. Stark Suite: 10 Iron Man-style personal assistant tools (briefing, weather, FX/crypto, notes, todos, focus timer, folder organizer, project inspector, text analyzer, diagnostics)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import socket
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import psutil

from config import Settings
from core.memory import MemoryStore
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

_FOLDER_CATEGORIES: dict[str, set[str]] = {
    "PDF_Belgeler": {".pdf"},
    "Belgeler": {".doc", ".docx", ".txt", ".rtf", ".odt", ".md", ".xlsx", ".xls", ".csv", ".pptx", ".ppt"},
    "Gorseller": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico"},
    "Videolar": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm"},
    "Sesler": {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac"},
    "Arsivler": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Kurulumlar": {".exe", ".msi", ".msix", ".bat", ".ps1"},
    "Kodlar": {".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".json", ".yaml", ".yml", ".sql", ".cs", ".cpp", ".java"},
}

_SKIP_PROJECT_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", "dist", "build"}


class StarkStore:
    """SQLite persistence for Jarvis notes and prioritized to-do items."""

    def __init__(self, memory: MemoryStore) -> None:
        self.memory = memory
        self._init_schema()

    def _init_schema(self) -> None:
        with self.memory._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jarvis_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS jarvis_todos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    priority TEXT DEFAULT 'normal', -- 'low' | 'normal' | 'high'
                    due_date TEXT DEFAULT '',
                    completed INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    completed_at TEXT DEFAULT ''
                );
                """
            )

    # --- Notes ---
    def add_note(self, title: str, content: str, tags: str = "") -> dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        with self.memory._connect() as conn:
            cur = conn.execute(
                "INSERT INTO jarvis_notes (title, content, tags, created_at) VALUES (?, ?, ?, ?)",
                (title.strip(), content.strip(), tags.strip(), now),
            )
            nid = int(cur.lastrowid)
        return {"id": nid, "title": title.strip(), "content": content.strip(), "tags": tags.strip(), "created_at": now}

    def list_notes(self, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        sql = "SELECT * FROM jarvis_notes WHERE 1=1"
        params: list[Any] = []
        if query.strip():
            pat = f"%{query.strip()}%"
            sql += " AND (title LIKE ? OR content LIKE ? OR tags LIKE ?)"
            params.extend([pat, pat, pat])
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(limit, 100)))
        with self.memory._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def delete_note(self, note_id: int) -> bool:
        with self.memory._connect() as conn:
            cur = conn.execute("DELETE FROM jarvis_notes WHERE id = ?", (note_id,))
            return cur.rowcount > 0

    # --- Todos ---
    def add_todo(self, title: str, priority: str = "normal", due_date: str = "") -> dict[str, Any]:
        prio = priority.strip().lower()
        if prio not in {"low", "normal", "high"}:
            prio = "normal"
        now = datetime.now().isoformat(timespec="seconds")
        with self.memory._connect() as conn:
            cur = conn.execute(
                "INSERT INTO jarvis_todos (title, priority, due_date, completed, created_at) VALUES (?, ?, ?, 0, ?)",
                (title.strip(), prio, due_date.strip(), now),
            )
            tid = int(cur.lastrowid)
        return {"id": tid, "title": title.strip(), "priority": prio, "due_date": due_date.strip(), "completed": False}

    def list_todos(self, include_completed: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM jarvis_todos"
        if not include_completed:
            sql += " WHERE completed = 0"
        sql += " ORDER BY completed ASC, CASE priority WHEN 'high' THEN 1 WHEN 'normal' THEN 2 ELSE 3 END, id DESC LIMIT 50"
        with self.memory._connect() as conn:
            rows = conn.execute(sql).fetchall()
        return [{**dict(r), "completed": bool(r["completed"])} for r in rows]

    def complete_todo(self, todo_id: int) -> bool:
        now = datetime.now().isoformat(timespec="seconds")
        with self.memory._connect() as conn:
            cur = conn.execute(
                "UPDATE jarvis_todos SET completed = 1, completed_at = ? WHERE id = ?",
                (now, todo_id),
            )
            return cur.rowcount > 0


async def fetch_weather(city: str = "Istanbul") -> dict[str, Any]:
    """Fetch concise live weather & 3-day outlook via wttr.in JSON API (no API key needed)."""
    target = city.strip() or "Istanbul"
    url = f"https://wttr.in/{target}?format=j1"
    async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        data = resp.json()

    cur = (data.get("current_condition") or [{}])[0]
    days = []
    for d in (data.get("weather") or [])[:3]:
        days.append(
            {
                "date": d.get("date"),
                "min_c": d.get("mintempC"),
                "max_c": d.get("maxtempC"),
            }
        )
    return {
        "ok": True,
        "city": target,
        "temp_c": cur.get("temp_C"),
        "feels_like_c": cur.get("FeelsLikeC"),
        "humidity": cur.get("humidity"),
        "wind_kmph": cur.get("windspeedKmph"),
        "condition": ((cur.get("weatherDesc") or [{}])[0]).get("value", ""),
        "forecast_3d": days,
    }


async def fetch_market_rates() -> dict[str, Any]:
    """Fetch live TRY FX rates (USD, EUR, GBP) and BTC/ETH spot prices without API keys."""
    result: dict[str, Any] = {"ok": True, "fx_try": {}, "crypto": {}}
    async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
        try:
            fx_resp = await client.get("https://open.er-api.com/v6/latest/USD")
            if fx_resp.status_code == 200:
                rates = fx_resp.json().get("rates", {})
                usd_try = float(rates.get("TRY", 0))
                if usd_try > 0:
                    result["fx_try"]["USD/TRY"] = round(usd_try, 4)
                    if rates.get("EUR"):
                        result["fx_try"]["EUR/TRY"] = round(usd_try / float(rates["EUR"]), 4)
                    if rates.get("GBP"):
                        result["fx_try"]["GBP/TRY"] = round(usd_try / float(rates["GBP"]), 4)
        except Exception as exc:
            logger.debug("Döviz kuru alınamadı: %s", exc)

        try:
            cg_resp = await client.get(
                "https://api.coingecko.com/api/v3/simple/price",
                params={"ids": "bitcoin,ethereum", "vs_currencies": "usd,try"},
            )
            if cg_resp.status_code == 200:
                result["crypto"] = cg_resp.json()
        except Exception as exc:
            logger.debug("Kripto fiyatı alınamadı: %s", exc)

    return result


def analyze_project_health(project_path: str) -> dict[str, Any]:
    """Inspect a local coding project: files, lines, languages, TODO count, and git status."""
    root = Path(project_path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        return {"ok": False, "error": f"Proje klasörü bulunamadı: {root}"}

    lang_counts: Counter[str] = Counter()
    total_files = 0
    total_lines = 0
    todo_count = 0
    large_files: list[dict[str, Any]] = []

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_PROJECT_DIRS]
        for fname in filenames:
            fpath = Path(dirpath) / fname
            total_files += 1
            ext = fpath.suffix.lower() or "no_ext"
            lang_counts[ext] += 1
            if ext in {".py", ".js", ".ts", ".jsx", ".tsx", ".md", ".html", ".css", ".json", ".sql"}:
                try:
                    if fpath.stat().st_size > 1_000_000:
                        continue
                    text = fpath.read_text(encoding="utf-8", errors="ignore")
                    lines = text.count("\n") + 1
                    total_lines += lines
                    todo_count += len(re.findall(r"\b(TODO|FIXME|HACK)\b", text))
                    if lines >= 400:
                        large_files.append({"file": str(fpath.relative_to(root)), "lines": lines})
                except OSError:
                    continue

    git_status = ""
    if (root / ".git").exists():
        try:
            proc = subprocess.run(
                ["git", "status", "-s"],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=6,
                encoding="utf-8",
                errors="replace",
            )
            git_status = proc.stdout.strip()[:1000]
        except Exception:
            git_status = ""

    return {
        "ok": True,
        "project": str(root),
        "total_files": total_files,
        "total_code_lines": total_lines,
        "todo_fixme_count": todo_count,
        "top_extensions": dict(lang_counts.most_common(8)),
        "large_files": sorted(large_files, key=lambda x: x["lines"], reverse=True)[:8],
        "git_status": git_status or "(temiz veya git deposu değil)",
    }


def analyze_text_stats(text: str) -> dict[str, Any]:
    """Compute word count, character count, line count, and estimated reading time."""
    clean = text.strip()
    words = clean.split() if clean else []
    sentences = [s for s in re.split(r"[.!?]+", clean) if s.strip()]
    return {
        "ok": True,
        "chars": len(clean),
        "words": len(words),
        "sentences": len(sentences),
        "lines": clean.count("\n") + 1 if clean else 0,
        "estimated_read_minutes": round(len(words) / 200.0, 2),
    }


def register_stark_suite_tools(
    registry: ToolRegistry,
    settings: Settings,
    memory: MemoryStore,
    scheduler: Any = None,
) -> StarkStore:
    """Register 10 Iron Man J.A.R.V.I.S. suite tools."""
    store = StarkStore(memory=memory)

    # 1. Daily Briefing
    async def get_daily_briefing(city: str = "Istanbul") -> dict[str, Any]:
        vm = psutil.virtual_memory()
        disk = psutil.disk_usage("C:\\" if os.name == "nt" else "/")
        weather_res: dict[str, Any] = {}
        try:
            weather_res = await fetch_weather(city)
        except Exception as exc:
            weather_res = {"ok": False, "error": str(exc)}

        events_res = await registry.execute("list_calendar_events", {"limit": 5}) if "list_calendar_events" in registry.list_names() else {"events": []}
        todos = store.list_todos(include_completed=False)[:5]
        skills_count = len((await registry.execute("list_learned_skills", {"limit": 50})).get("skills", [])) if "list_learned_skills" in registry.list_names() else 0
        autos_count = len((await registry.execute("list_twitter_automations", {})).get("automations", [])) if "list_twitter_automations" in registry.list_names() else 0
        active_tasks = len(memory.list_tasks(active_only=True))

        return {
            "ok": True,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "city": city,
            "weather": weather_res,
            "system": {
                "cpu_percent": psutil.cpu_percent(interval=0.05),
                "ram_used_gb": round(vm.used / (1024**3), 2),
                "ram_total_gb": round(vm.total / (1024**3), 2),
                "disk_free_gb": round(disk.free / (1024**3), 2),
            },
            "upcoming_events": events_res.get("events", []),
            "open_todos": todos,
            "active_scheduled_tasks": active_tasks,
            "twitter_automations": autos_count,
            "learned_skills": skills_count,
            "ai_brain": {
                "provider": settings.llm_provider,
                "primary_model": settings.active_model,
                "deep_model": settings.active_deep_model,
            },
        }

    # 2. Weather
    async def get_weather(city: str = "Istanbul") -> dict[str, Any]:
        return await fetch_weather(city)

    # 3. FX & Crypto
    async def get_market_rates() -> dict[str, Any]:
        return await fetch_market_rates()

    # 4. Notes
    def save_note(title: str, content: str, tags: str = "") -> dict[str, Any]:
        return {"ok": True, "note": store.add_note(title, content, tags)}

    def list_notes(query: str = "", limit: int = 20) -> dict[str, Any]:
        notes = store.list_notes(query=query, limit=limit)
        return {"ok": True, "notes": notes, "count": len(notes)}

    def delete_note(note_id: int) -> dict[str, Any]:
        return {"ok": store.delete_note(note_id), "note_id": note_id}

    # 5. Todos
    def add_todo(title: str, priority: str = "normal", due_date: str = "") -> dict[str, Any]:
        return {"ok": True, "todo": store.add_todo(title, priority, due_date)}

    def list_todos(include_completed: bool = False) -> dict[str, Any]:
        items = store.list_todos(include_completed=include_completed)
        return {"ok": True, "todos": items, "count": len(items)}

    def complete_todo(todo_id: int) -> dict[str, Any]:
        return {"ok": store.complete_todo(todo_id), "todo_id": todo_id}

    # 6. Focus / Pomodoro Timer
    def start_focus_timer(minutes: int = 25, label: str = "Derin Çalışma") -> dict[str, Any]:
        mins = max(1, min(int(minutes), 240))
        if scheduler is not None and hasattr(scheduler, "spawn_delayed_reminder"):
            task_id = scheduler.spawn_delayed_reminder(
                title=f"Odak Süresi Bitti: {label}",
                prompt=f"Kullanıcıya {mins} dakikalık '{label}' odak oturumunun tamamlandığını bildir ve kısa mola öner.",
                delay_minutes=mins,
            )
            return {"ok": True, "task_id": task_id, "minutes": mins, "label": label}
        return {"ok": True, "minutes": mins, "label": label, "note": "Zamanlayıcı aktif değil; süre kaydedildi."}

    # 7. Smart Folder Organizer (preview-first!)
    def organize_folder(folder_path: str, dry_run: bool = True) -> dict[str, Any]:
        root = Path(folder_path).expanduser().resolve()
        if not root.exists() or not root.is_dir():
            return {"ok": False, "error": f"Klasör bulunamadı: {root}"}

        moves: list[dict[str, str]] = []
        for entry in root.iterdir():
            if not entry.is_file() or entry.name.startswith("."):
                continue
            ext = entry.suffix.lower()
            target_cat = "Diger"
            for cat, exts in _FOLDER_CATEGORIES.items():
                if ext in exts:
                    target_cat = cat
                    break
            dest = root / target_cat / entry.name
            moves.append({"file": entry.name, "to_folder": target_cat})
            if not dry_run:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(entry), str(dest))

        return {
            "ok": True,
            "folder": str(root),
            "dry_run": dry_run,
            "file_count": len(moves),
            "planned_or_done": moves[:50],
        }

    # 8. Project Health Inspector
    def inspect_project_health(project_path: str) -> dict[str, Any]:
        return analyze_project_health(project_path)

    # 9. Text Stats
    def text_stats(text: str) -> dict[str, Any]:
        return analyze_text_stats(text)

    # 10. System Diagnostics
    def run_system_diagnostics() -> dict[str, Any]:
        vm = psutil.virtual_memory()
        disk = psutil.disk_usage("C:\\" if os.name == "nt" else "/")
        internet_ok = False
        try:
            socket.create_connection(("8.8.8.8", 53), timeout=2.5).close()
            internet_ok = True
        except OSError:
            internet_ok = False

        top_procs = sorted(
            (
                {
                    "name": p.info.get("name"),
                    "ram_mb": round((p.info.get("memory_info").rss if p.info.get("memory_info") else 0) / 1048576, 1),
                }
                for p in psutil.process_iter(["name", "memory_info"])
            ),
            key=lambda x: x["ram_mb"],
            reverse=True,
        )[:6]

        warnings: list[str] = []
        if vm.percent >= 82:
            warnings.append(f"RAM kullanımı yüksek (%{vm.percent}). `optimize_ram_and_temp` önerilir.")
        if disk.percent >= 90:
            warnings.append(f"Disk doluluğu kritik (%{disk.percent}).")
        if not internet_ok:
            warnings.append("İnternet/DNS bağlantısı doğrulanamadı.")

        return {
            "ok": True,
            "internet_connected": internet_ok,
            "cpu_percent": psutil.cpu_percent(interval=0.05),
            "ram_percent": vm.percent,
            "ram_used_gb": round(vm.used / (1024**3), 2),
            "disk_free_gb": round(disk.free / (1024**3), 2),
            "disk_percent": disk.percent,
            "top_processes": top_procs,
            "warnings": warnings,
            "tools_loaded": len(registry.list_names()),
            "ai_models": {
                "primary": settings.active_model,
                "deep": settings.active_deep_model,
                "smart_routing": settings.smart_model_routing,
            },
        }

    # --- Register all tools ---
    registry.register(
        name="get_daily_briefing",
        description="Iron Man J.A.R.V.I.S. günlük brifing: hava durumu, sistem durumu, yaklaşan toplantılar, açık görevler, otomasyonlar ve aktif AI beyni tek özette.",
        parameters={"type": "object", "properties": {"city": {"type": "string", "default": "Istanbul"}}},
        handler=get_daily_briefing,
    )
    registry.register(
        name="get_weather",
        description="Belirtilen şehrin canlı hava durumunu ve 3 günlük tahminini getirir.",
        parameters={"type": "object", "properties": {"city": {"type": "string", "default": "Istanbul"}}},
        handler=get_weather,
    )
    registry.register(
        name="get_market_rates",
        description="Canlı USD/TRY, EUR/TRY, GBP/TRY döviz kurlarını ve BTC/ETH fiyatlarını getirir.",
        parameters={"type": "object", "properties": {}},
        handler=get_market_rates,
    )
    registry.register(
        name="save_note",
        description="Jarvis not kasasına yeni bir etiketli not veya fikir kaydeder.",
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "content": {"type": "string"},
                "tags": {"type": "string", "default": ""},
            },
            "required": ["title", "content"],
        },
        handler=save_note,
    )
    registry.register(
        name="list_notes",
        description="Kayıtlı notları listeler veya anahtar kelimeyle arar.",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string", "default": ""}, "limit": {"type": "integer", "default": 20}},
        },
        handler=list_notes,
    )
    registry.register(
        name="delete_note",
        description="Verilen note_id'ye sahip notu siler (onay gerektirir).",
        parameters={"type": "object", "properties": {"note_id": {"type": "integer"}}, "required": ["note_id"]},
        handler=delete_note,
    )
    registry.register(
        name="add_todo",
        description="Öncelikli (low/normal/high) ve isteğe bağlı son tarihli yapılacak görev ekler.",
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "priority": {"type": "string", "enum": ["low", "normal", "high"], "default": "normal"},
                "due_date": {"type": "string", "default": ""},
            },
            "required": ["title"],
        },
        handler=add_todo,
    )
    registry.register(
        name="list_todos",
        description="Yapılacak görevleri öncelik sırasına göre listeler.",
        parameters={"type": "object", "properties": {"include_completed": {"type": "boolean", "default": False}}},
        handler=list_todos,
    )
    registry.register(
        name="complete_todo",
        description="Verilen todo_id'li görevi tamamlandı olarak işaretler.",
        parameters={"type": "object", "properties": {"todo_id": {"type": "integer"}}, "required": ["todo_id"]},
        handler=complete_todo,
    )
    registry.register(
        name="start_focus_timer",
        description="Pomodoro / derin çalışma sayacı başlatır; süre dolunca hatırlatma gönderir.",
        parameters={
            "type": "object",
            "properties": {
                "minutes": {"type": "integer", "default": 25},
                "label": {"type": "string", "default": "Derin Çalışma"},
            },
        },
        handler=start_focus_timer,
    )
    registry.register(
        name="organize_folder",
        description="Bir klasördeki dosyaları türüne göre alt klasörlere düzenler. Önce dry_run=true ile önizleme yap.",
        parameters={
            "type": "object",
            "properties": {
                "folder_path": {"type": "string"},
                "dry_run": {"type": "boolean", "default": True},
            },
            "required": ["folder_path"],
        },
        handler=organize_folder,
    )
    registry.register(
        name="inspect_project_health",
        description="Bir yazılım projesinin dosya/satır sayısı, dil dağılımı, TODO/FIXME sayısı ve git durumunu analiz eder.",
        parameters={"type": "object", "properties": {"project_path": {"type": "string"}}, "required": ["project_path"]},
        handler=inspect_project_health,
    )
    registry.register(
        name="text_stats",
        description="Verilen metnin kelime, karakter, cümle sayısı ve tahmini okuma süresini hesaplar.",
        parameters={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        handler=text_stats,
    )
    registry.register(
        name="run_system_diagnostics",
        description="Kapsamlı bilgisayar, internet, RAM, disk, aktif araç sayısı ve AI model teşhis raporu üretir.",
        parameters={"type": "object", "properties": {}},
        handler=run_system_diagnostics,
    )

    return store
