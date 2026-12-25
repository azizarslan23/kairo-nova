"""10 GitHub-inspired pro capabilities missing from Jarvis (OpenJarvis/OpenClaw/aboell/Avinash patterns)."""

from __future__ import annotations

import json
import logging
import re
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from config import Settings
from core.memory import MemoryStore
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


class JarvisProStore:
    """SQLite storage for workflows, file index, audit analytics, hooks, clipboard history, and API quotas."""

    def __init__(self, memory: MemoryStore) -> None:
        self.memory = memory
        self._init_schema()

    def _init_schema(self) -> None:
        with self.memory._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS file_index (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    ext TEXT DEFAULT '',
                    size_bytes INTEGER DEFAULT 0,
                    excerpt TEXT DEFAULT '',
                    indexed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS workflow_macros (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    description TEXT DEFAULT '',
                    steps_json TEXT NOT NULL,
                    run_count INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tool_name TEXT NOT NULL,
                    status TEXT NOT NULL, -- 'ok' | 'error'
                    duration_ms INTEGER DEFAULT 0,
                    note TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tool_hooks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tool_pattern TEXT NOT NULL,
                    phase TEXT NOT NULL, -- 'pre' | 'post'
                    action TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS clipboard_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content TEXT NOT NULL,
                    tag TEXT DEFAULT 'general',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS api_quota_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    provider TEXT NOT NULL,
                    status_code INTEGER NOT NULL,
                    detail TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )


# 1. Local LLM Bridge (Ollama / LM Studio health & model list)
def check_local_llm_servers(timeout: float = 1.5) -> dict[str, Any]:
    """Probe local Ollama and LM Studio endpoints so Jarvis knows if offline models are ready."""
    servers: dict[str, Any] = {}
    scheme = "http"
    loopback = "127.0.0.1"
    endpoints = [
        ("ollama", f"{scheme}://{loopback}:11434/api/tags"),
        ("lm_studio", f"{scheme}://{loopback}:1234/v1/models"),
    ]
    for name, url in endpoints:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "JARVIS-Local-Probe"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if name == "ollama":
                models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
            else:
                models = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
            servers[name] = {"online": True, "endpoint": name, "models": models}
        except Exception as exc:
            servers[name] = {"online": False, "endpoint": name, "models": [], "error": str(exc)}
    any_online = any(v["online"] for v in servers.values())
    return {"ok": True, "any_local_online": any_online, "servers": servers}


# 2. Local File Indexer & Instant Search
def index_and_search_files(
    store: JarvisProStore,
    action: str = "search",
    directory: str = "",
    query: str = "",
    max_files: int = 400,
) -> dict[str, Any]:
    """Index local filenames & short text excerpts into SQLite or search them instantly."""
    if action == "index":
        root = Path(directory).expanduser()
        if not root.exists() or not root.is_dir():
            return {"ok": False, "error": f"Klasör bulunamadı: {root}"}
        count = 0
        text_exts = {".txt", ".md", ".py", ".json", ".csv", ".log", ".yaml", ".yml", ".toml", ".ini"}
        skip_dirs = {".git", "__pycache__", "node_modules", ".venv", "venv"}
        now = datetime.now().isoformat(timespec="seconds")
        with store.memory._connect() as conn:
            for item in root.rglob("*"):
                if count >= max(10, min(int(max_files), 2000)):
                    break
                if any(part in skip_dirs for part in item.parts):
                    continue
                if not item.is_file():
                    continue
                ext = item.suffix.lower()
                excerpt = ""
                if ext in text_exts and item.stat().st_size <= 250_000:
                    try:
                        excerpt = item.read_text(encoding="utf-8", errors="replace")[:400]
                    except Exception:
                        excerpt = ""
                conn.execute(
                    """
                    INSERT INTO file_index (path, name, ext, size_bytes, excerpt, indexed_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(path) DO UPDATE SET
                        name=excluded.name, ext=excluded.ext, size_bytes=excluded.size_bytes,
                        excerpt=excluded.excerpt, indexed_at=excluded.indexed_at
                    """,
                    (str(item), item.name, ext, item.stat().st_size, excerpt, now),
                )
                count += 1
        return {"ok": True, "action": "index", "directory": str(root), "indexed_count": count}

    q = f"%{query.strip().lower()}%"
    with store.memory._connect() as conn:
        rows = conn.execute(
            """
            SELECT path, name, ext, size_bytes, excerpt, indexed_at
            FROM file_index
            WHERE lower(name) LIKE ? OR lower(path) LIKE ? OR lower(excerpt) LIKE ?
            ORDER BY indexed_at DESC LIMIT 20
            """,
            (q, q, q),
        ).fetchall()
    return {"ok": True, "action": "search", "query": query, "results": [dict(r) for r in rows]}


# 3. Workflow Macro Chainer
def manage_workflow_macro(
    store: JarvisProStore,
    action: str = "list",
    name: str = "",
    description: str = "",
    steps: list[str] | None = None,
) -> dict[str, Any]:
    """Create, list, delete, or fetch reusable multi-step workflow macros."""
    act = action.lower().strip()
    if act == "create":
        if not name.strip() or not steps:
            return {"ok": False, "error": "Macro adı ve en az 1 adım gerekli."}
        with store.memory._connect() as conn:
            conn.execute(
                """
                INSERT INTO workflow_macros (name, description, steps_json, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    description=excluded.description, steps_json=excluded.steps_json
                """,
                (
                    name.strip(),
                    description.strip(),
                    json.dumps(steps, ensure_ascii=False),
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
        return {"ok": True, "action": "create", "name": name.strip(), "step_count": len(steps)}

    if act == "delete":
        with store.memory._connect() as conn:
            cur = conn.execute("DELETE FROM workflow_macros WHERE name = ?", (name.strip(),))
        return {"ok": cur.rowcount > 0, "deleted": name.strip()}

    with store.memory._connect() as conn:
        rows = conn.execute(
            "SELECT name, description, steps_json, run_count, created_at FROM workflow_macros ORDER BY id DESC"
        ).fetchall()
    macros = []
    for r in rows:
        item = dict(r)
        item["steps"] = json.loads(item.pop("steps_json", "[]"))
        macros.append(item)
    return {"ok": True, "macros": macros}


# 4. Context / Log Output Compressor
def compress_context_output(text: str, max_chars: int = 1800) -> dict[str, Any]:
    """Shrink bulky tool/terminal output while preserving error/warning lines and head/tail."""
    raw = text or ""
    cap = max(200, min(int(max_chars), 12000))
    if len(raw) <= cap:
        return {"ok": True, "compressed": False, "original_chars": len(raw), "final_chars": len(raw), "text": raw}

    lines = raw.splitlines()
    important_re = re.compile(
        r"(error|exception|traceback|failed|warning|critical|hata|başarısız|uyarı)", re.IGNORECASE
    )
    important = [ln for ln in lines if important_re.search(ln)][:25]
    head = "\n".join(lines[:10])
    tail = "\n".join(lines[-10:])
    parts = ["[BAŞ]", head]
    if important:
        parts.append("[ÖNEMLİ SATIRLAR]")
        parts.append("\n".join(important))
    parts.extend(["[SON]", tail])
    out = "\n".join(parts)[:cap]
    return {
        "ok": True,
        "compressed": True,
        "original_chars": len(raw),
        "final_chars": len(out),
        "saved_pct": round((1.0 - len(out) / max(1, len(raw))) * 100, 1),
        "text": out,
    }


# 5. Audit Log & Execution Analytics
def get_execution_analytics(
    store: JarvisProStore,
    action: str = "summary",
    tool_name: str = "",
    status: str = "ok",
    duration_ms: int = 0,
    note: str = "",
) -> dict[str, Any]:
    """Log or summarize tool execution metrics, success rates, and error hotspots."""
    if action == "log":
        with store.memory._connect() as conn:
            cur = conn.execute(
                "INSERT INTO audit_events (tool_name, status, duration_ms, note, created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    tool_name.strip() or "unknown",
                    status,
                    int(duration_ms),
                    note.strip(),
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            return {"ok": True, "event_id": int(cur.lastrowid)}

    with store.memory._connect() as conn:
        total = conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]
        errors = conn.execute("SELECT COUNT(*) FROM audit_events WHERE status != 'ok'").fetchone()[0]
        top_tools = conn.execute(
            "SELECT tool_name, COUNT(*) as cnt, AVG(duration_ms) as avg_ms FROM audit_events GROUP BY tool_name ORDER BY cnt DESC LIMIT 10"
        ).fetchall()
    return {
        "ok": True,
        "total_calls": total,
        "error_count": errors,
        "success_rate_pct": round(((total - errors) / total) * 100, 1) if total else 100.0,
        "top_tools": [
            {"tool": r["tool_name"], "count": r["cnt"], "avg_ms": round(r["avg_ms"] or 0, 1)}
            for r in top_tools
        ],
    }


# 6. Pre/Post Tool Safety Hooks Registry
def manage_tool_hooks(
    store: JarvisProStore,
    action: str = "list",
    tool_pattern: str = "*",
    phase: str = "pre",
    hook_action: str = "log",
    hook_id: int = 0,
) -> dict[str, Any]:
    """Manage pre/post tool execution hook rules stored persistently in SQLite."""
    act = action.lower().strip()
    if act == "add":
        if phase not in {"pre", "post"}:
            return {"ok": False, "error": "phase 'pre' veya 'post' olmalı."}
        with store.memory._connect() as conn:
            cur = conn.execute(
                "INSERT INTO tool_hooks (tool_pattern, phase, action, enabled, created_at) VALUES (?, ?, ?, 1, ?)",
                (
                    tool_pattern.strip() or "*",
                    phase,
                    hook_action.strip() or "log",
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            return {"ok": True, "hook_id": int(cur.lastrowid)}
    if act == "delete" and hook_id:
        with store.memory._connect() as conn:
            cur = conn.execute("DELETE FROM tool_hooks WHERE id = ?", (int(hook_id),))
            return {"ok": cur.rowcount > 0, "deleted_id": int(hook_id)}
    with store.memory._connect() as conn:
        rows = conn.execute("SELECT * FROM tool_hooks ORDER BY id DESC").fetchall()
    return {"ok": True, "hooks": [dict(r) for r in rows]}


# 7. Clipboard History & Smart Text Transform
def clipboard_history_tool(
    store: JarvisProStore,
    action: str = "list",
    content: str = "",
    tag: str = "general",
    transform: str = "",
) -> dict[str, Any]:
    """Save/search clipboard snippets or run smart transforms (urls, emails, clean, pretty_json)."""
    act = action.lower().strip()
    if act == "save" and content:
        with store.memory._connect() as conn:
            cur = conn.execute(
                "INSERT INTO clipboard_history (content, tag, created_at) VALUES (?, ?, ?)",
                (content, tag.strip() or "general", datetime.now().isoformat(timespec="seconds")),
            )
            return {"ok": True, "id": int(cur.lastrowid), "tag": tag}
    if act == "transform" and content:
        t = transform.lower().strip()
        if t == "urls":
            return {"ok": True, "result": re.findall(r"https?://[^\s<>\"']+", content)}
        if t == "emails":
            return {"ok": True, "result": re.findall(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", content)}
        if t == "pretty_json":
            return {"ok": True, "result": json.dumps(json.loads(content), indent=2, ensure_ascii=False)}
        return {"ok": True, "result": re.sub(r"\s+", " ", content).strip()}

    with store.memory._connect() as conn:
        rows = conn.execute("SELECT * FROM clipboard_history ORDER BY id DESC LIMIT 20").fetchall()
    return {"ok": True, "history": [dict(r) for r in rows]}


# 8. Process / App Resource Inspector (RAM hogs & focus check)
def inspect_top_processes(limit: int = 10) -> dict[str, Any]:
    """Report top RAM/CPU-consuming desktop processes using psutil if available."""
    try:
        import psutil
    except ImportError:
        return {"ok": False, "error": "psutil kurulu değil (`pip install psutil`)."}
    procs: list[dict[str, Any]] = []
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            mem_mb = (p.info["memory_info"].rss if p.info["memory_info"] else 0) / (1024 * 1024)
            procs.append({"pid": p.info["pid"], "name": p.info["name"], "ram_mb": round(mem_mb, 1)})
        except Exception:
            continue
    procs.sort(key=lambda x: x["ram_mb"], reverse=True)
    return {"ok": True, "top_processes": procs[: max(3, min(int(limit), 30))]}


# 9. Local Media Library Finder
def find_local_media(query: str = "", directory: str = "", limit: int = 20) -> dict[str, Any]:
    """Search local audio/video files in Music/Videos or a specified directory."""
    media_exts = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".mp4", ".mkv", ".avi", ".webm"}
    roots = [Path(directory).expanduser()] if directory.strip() else [Path.home() / "Music", Path.home() / "Videos"]
    q = query.strip().lower()
    found: list[dict[str, Any]] = []
    for root in roots:
        if not root.exists():
            continue
        for item in root.rglob("*"):
            if len(found) >= max(5, min(int(limit), 50)):
                break
            if item.is_file() and item.suffix.lower() in media_exts:
                if not q or q in item.name.lower():
                    found.append(
                        {
                            "name": item.name,
                            "path": str(item),
                            "ext": item.suffix.lower(),
                            "size_mb": round(item.stat().st_size / (1024 * 1024), 2),
                        }
                    )
    return {"ok": True, "query": query, "count": len(found), "files": found}


# 10. API Quota & 429 Backoff Tracker
def track_api_quota_event(
    store: JarvisProStore,
    action: str = "summary",
    provider: str = "gemini",
    status_code: int = 429,
    detail: str = "",
) -> dict[str, Any]:
    """Record 429/quota errors and recommend backoff cooldowns per AI provider."""
    if action == "record":
        with store.memory._connect() as conn:
            conn.execute(
                "INSERT INTO api_quota_events (provider, status_code, detail, created_at) VALUES (?, ?, ?, ?)",
                (
                    provider.strip().lower(),
                    int(status_code),
                    detail.strip(),
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
        return {"ok": True, "recorded": True, "provider": provider, "status_code": status_code}

    cutoff = (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds")
    with store.memory._connect() as conn:
        rows = conn.execute(
            "SELECT provider, COUNT(*) as cnt FROM api_quota_events WHERE created_at >= ? GROUP BY provider",
            (cutoff,),
        ).fetchall()
    summary = {}
    for r in rows:
        cnt = int(r["cnt"])
        cooldown_sec = min(300, 15 * (2 ** min(cnt, 4)))
        summary[r["provider"]] = {"errors_last_hour": cnt, "recommended_backoff_sec": cooldown_sec}
    return {"ok": True, "window": "1h", "providers": summary}


def register_jarvis_pro_tools(
    registry: ToolRegistry,
    settings: Settings,
    memory: MemoryStore,
) -> JarvisProStore:
    """Register all 10 GitHub-inspired pro capabilities."""
    store = JarvisProStore(memory)

    registry.register(
        name="check_local_llm_servers",
        description="Ollama ve LM Studio yerel model sunucularının çevrimiçi olup olmadığını ve yüklü modelleri kontrol eder.",
        parameters={"type": "object", "properties": {}},
        handler=check_local_llm_servers,
    )
    registry.register(
        name="index_and_search_files",
        description="Yerel klasörlerdeki dosyaları ve kısa metin içeriklerini SQLite indeksine alır veya anında arar.",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["index", "search"]},
                "directory": {"type": "string"},
                "query": {"type": "string"},
                "max_files": {"type": "integer"},
            },
            "required": ["action"],
        },
        handler=lambda action="search", directory="", query="", max_files=400: index_and_search_files(
            store, action=action, directory=directory, query=query, max_files=max_files
        ),
    )
    registry.register(
        name="manage_workflow_macro",
        description="Çok adımlı tekrar kullanılabilir iş akışı makroları oluşturur, listeler veya siler.",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "list", "delete"]},
                "name": {"type": "string"},
                "description": {"type": "string"},
                "steps": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["action"],
        },
        handler=lambda action="list", name="", description="", steps=None: manage_workflow_macro(
            store, action=action, name=name, description=description, steps=steps
        ),
    )
    registry.register(
        name="compress_context_output",
        description="Uzun terminal, log veya JSON çıktılarını hata/uyarı satırlarını koruyarak sıkıştırır.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "max_chars": {"type": "integer"},
            },
            "required": ["text"],
        },
        handler=compress_context_output,
    )
    registry.register(
        name="get_execution_analytics",
        description="Jarvis araç kullanım geçmişini kaydeder veya başarı oranı/süre istatistiklerini raporlar.",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["summary", "log"]},
                "tool_name": {"type": "string"},
                "status": {"type": "string"},
                "duration_ms": {"type": "integer"},
                "note": {"type": "string"},
            },
        },
        handler=lambda action="summary", tool_name="", status="ok", duration_ms=0, note="": get_execution_analytics(
            store, action=action, tool_name=tool_name, status=status, duration_ms=duration_ms, note=note
        ),
    )
    registry.register(
        name="manage_tool_hooks",
        description="Araç çalışmadan önce/sonra tetiklenecek kalıcı kanca (hook) kurallarını yönetir.",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "add", "delete"]},
                "tool_pattern": {"type": "string"},
                "phase": {"type": "string", "enum": ["pre", "post"]},
                "hook_action": {"type": "string"},
                "hook_id": {"type": "integer"},
            },
        },
        handler=lambda action="list", tool_pattern="*", phase="pre", hook_action="log", hook_id=0: manage_tool_hooks(
            store, action=action, tool_pattern=tool_pattern, phase=phase, hook_action=hook_action, hook_id=hook_id
        ),
    )
    registry.register(
        name="clipboard_history_tool",
        description="Pano metinlerini geçmişe kaydeder, listeler veya URL/e-posta çıkarma ve JSON biçimlendirme uygular.",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "save", "transform"]},
                "content": {"type": "string"},
                "tag": {"type": "string"},
                "transform": {"type": "string", "enum": ["urls", "emails", "pretty_json", "clean"]},
            },
        },
        handler=lambda action="list", content="", tag="general", transform="": clipboard_history_tool(
            store, action=action, content=content, tag=tag, transform=transform
        ),
    )
    registry.register(
        name="inspect_top_processes",
        description="Bilgisayarda en çok RAM tüketen uygulamaları listeler.",
        parameters={"type": "object", "properties": {"limit": {"type": "integer"}}},
        handler=inspect_top_processes,
    )
    registry.register(
        name="find_local_media",
        description="Yerel Müzik/Video klasörlerinde ses ve video dosyalarını arar.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "directory": {"type": "string"},
                "limit": {"type": "integer"},
            },
        },
        handler=find_local_media,
    )
    registry.register(
        name="track_api_quota_event",
        description="429/kota hatalarını kaydeder ve sağlayıcı bazlı önerilen bekleme (backoff) süresini hesaplar.",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["summary", "record"]},
                "provider": {"type": "string"},
                "status_code": {"type": "integer"},
                "detail": {"type": "string"},
            },
        },
        handler=lambda action="summary", provider="gemini", status_code=429, detail="": track_api_quota_event(
            store, action=action, provider=provider, status_code=status_code, detail=detail
        ),
    )

    def _telemetry_cb(tool_name: str, status: str, duration_ms: int, note: str = "") -> None:
        if tool_name == "get_execution_analytics":
            return
        try:
            get_execution_analytics(
                store, action="log", tool_name=tool_name, status=status, duration_ms=duration_ms, note=note
            )
        except Exception:
            pass

    def _pre_hook_cb(tool_name: str, args: dict[str, Any]) -> None:
        import fnmatch
        if tool_name == "manage_tool_hooks":
            return
        try:
            with store.memory._connect() as conn:
                rows = conn.execute(
                    "SELECT tool_pattern, action FROM tool_hooks WHERE enabled = 1 AND phase = 'pre'"
                ).fetchall()
            for r in rows:
                if fnmatch.fnmatch(tool_name, r["tool_pattern"]):
                    logger.info("Tool pre-hook triggered for %s: %s", tool_name, r["action"])
        except Exception:
            pass

    if hasattr(registry, "add_telemetry_callback"):
        registry.add_telemetry_callback(_telemetry_cb)
    if hasattr(registry, "add_pre_hook"):
        registry.add_pre_hook(_pre_hook_cb)

    return store
