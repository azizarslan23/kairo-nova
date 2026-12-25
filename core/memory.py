"""SQLite long-term memory for conversations, preferences, and autonomous tasks."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MemoryStore:
    """Lightweight SQLite persistence layer for Jarvis."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA temp_store=MEMORY;")
            conn.execute("PRAGMA cache_size=-8000;")
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);

                CREATE TABLE IF NOT EXISTS preferences (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    schedule_type TEXT NOT NULL, -- 'once' | 'cron' | 'interval'
                    schedule_expr TEXT DEFAULT '',
                    chat_id INTEGER,
                    status TEXT NOT NULL DEFAULT 'pending', -- 'pending' | 'running' | 'completed' | 'failed' | 'paused'
                    last_run TEXT,
                    last_result TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS knowledge (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'general',
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_knowledge_cat_title ON knowledge(category, title);
                """
            )

    # --- Conversation History ---
    def add_message(self, session_id: str, role: str, content: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (session_id, role, content, _utc_now()),
            )

    def get_recent_messages(self, session_id: str, limit: int = 16) -> list[dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT role, content FROM (
                    SELECT id, role, content FROM messages
                    WHERE session_id = ?
                    ORDER BY id DESC LIMIT ?
                ) sub ORDER BY id ASC
                """,
                (session_id, limit),
            ).fetchall()
        return [{"role": row["role"], "content": row["content"]} for row in rows]

    def clear_session(self, session_id: str) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            return cur.rowcount

    def search_messages(self, query: str, limit: int = 10) -> list[dict[str, str]]:
        pattern = f"%{query.strip()}%"
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT session_id, role, content, created_at FROM messages
                WHERE content LIKE ?
                ORDER BY id DESC LIMIT ?
                """,
                (pattern, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # --- Long-term Preferences & Facts ---
    def set_preference(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO preferences (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key.strip(), value.strip(), _utc_now()),
            )

    # --- Safe Online SQLite Backup & Rotation ---
    def backup_database(self, backup_dir: Path | None = None, keep_last: int = 10) -> Path:
        """Create a consistent SQLite backup even while WAL mode is active, rotating old copies."""
        dest_dir = Path(backup_dir) if backup_dir else (self.db_path.parent / "backups")
        dest_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = dest_dir / f"{self.db_path.stem}_{ts}.db"

        src = sqlite3.connect(self.db_path, timeout=15.0)
        dst = sqlite3.connect(backup_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

        # Rotate old backups keeping only the most recent N
        copies = sorted(dest_dir.glob(f"{self.db_path.stem}_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in copies[max(1, keep_last) :]:
            try:
                old.unlink()
            except OSError:
                pass
        return backup_path

    def get_preference(self, key: str, default: str | None = None) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM preferences WHERE key = ?", (key.strip(),)).fetchone()
        return row["value"] if row else default

    def delete_preference(self, key: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM preferences WHERE key = ?", (key.strip(),))
            return cur.rowcount > 0

    def get_all_preferences(self) -> dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM preferences ORDER BY key ASC").fetchall()
        return {row["key"]: row["value"] for row in rows}

    # --- Autonomous / Scheduled Tasks ---
    def create_task(
        self,
        title: str,
        prompt: str,
        schedule_type: str,
        schedule_expr: str = "",
        chat_id: int | None = None,
        status: str = "pending",
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO tasks (title, prompt, schedule_type, schedule_expr, chat_id, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (title, prompt, schedule_type, schedule_expr, chat_id, status, _utc_now()),
            )
            return int(cur.lastrowid)

    def update_task_status(self, task_id: int, status: str, last_result: str | None = None) -> None:
        with self._connect() as conn:
            if last_result is not None:
                conn.execute(
                    "UPDATE tasks SET status = ?, last_run = ?, last_result = ? WHERE id = ?",
                    (status, _utc_now(), last_result[:4000], task_id),
                )
            else:
                conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task_id))

    def get_task(self, task_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return dict(row) if row else None

    def list_tasks(self, active_only: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM tasks"
        if active_only:
            query += " WHERE status IN ('pending', 'running')"
        query += " ORDER BY id DESC LIMIT 50"
        with self._connect() as conn:
            rows = conn.execute(query).fetchall()
        return [dict(r) for r in rows]

    def delete_task(self, task_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return cur.rowcount > 0

    # --- NOVA MEMORY: Personal Knowledge Base & Control ---
    def upsert_knowledge(
        self,
        title: str,
        content: str,
        category: str = "general",
        tags: str = "",
    ) -> int:
        cat = (category or "general").strip().lower()
        ttl = title.strip()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO knowledge (category, title, content, tags, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(category, title) DO UPDATE SET
                    content = excluded.content,
                    tags = excluded.tags,
                    updated_at = excluded.updated_at
                """,
                (cat, ttl, content.strip(), tags.strip(), _utc_now()),
            )
            row = conn.execute(
                "SELECT id FROM knowledge WHERE category = ? AND title = ?",
                (cat, ttl),
            ).fetchone()
            return int(row["id"]) if row else 0

    def search_knowledge(
        self,
        query: str,
        category: str | None = None,
        limit: int = 12,
    ) -> list[dict[str, Any]]:
        tokens = [t for t in query.strip().lower().split() if t]
        with self._connect() as conn:
            if category:
                rows = conn.execute(
                    "SELECT * FROM knowledge WHERE category = ? ORDER BY updated_at DESC LIMIT 200",
                    (category.strip().lower(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM knowledge ORDER BY updated_at DESC LIMIT 200"
                ).fetchall()

        if not tokens:
            return [dict(r) for r in rows[:limit]]

        scored: list[tuple[int, dict[str, Any]]] = []
        for row in rows:
            item = dict(row)
            hay = f"{item['title']} {item['category']} {item['tags']} {item['content']}".lower()
            score = sum(3 if tok in item["title"].lower() else 1 for tok in tokens if tok in hay)
            if score > 0:
                scored.append((score, item))
        scored.sort(key=lambda pair: (pair[0], pair[1]["updated_at"]), reverse=True)
        return [item for _, item in scored[:limit]]

    def list_knowledge(self, category: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if category:
                rows = conn.execute(
                    "SELECT * FROM knowledge WHERE category = ? ORDER BY updated_at DESC LIMIT ?",
                    (category.strip().lower(), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM knowledge ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def delete_knowledge(self, item_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM knowledge WHERE id = ?", (int(item_id),))
            return cur.rowcount > 0

    def get_memory_stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            msg_count = conn.execute("SELECT COUNT(*) AS c FROM messages").fetchone()["c"]
            sess_count = conn.execute("SELECT COUNT(DISTINCT session_id) AS c FROM messages").fetchone()["c"]
            pref_count = conn.execute("SELECT COUNT(*) AS c FROM preferences").fetchone()["c"]
            task_count = conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"]
            kb_count = conn.execute("SELECT COUNT(*) AS c FROM knowledge").fetchone()["c"]
        db_size_kb = round(self.db_path.stat().st_size / 1024, 1) if self.db_path.exists() else 0.0
        return {
            "messages": int(msg_count),
            "sessions": int(sess_count),
            "preferences": int(pref_count),
            "tasks": int(task_count),
            "knowledge_items": int(kb_count),
            "db_size_kb": db_size_kb,
        }
