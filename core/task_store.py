"""K.A.I.R.O. Persistent SQLite Task & Project Memory (`data/kairo_tasks.db`).

Survives app and Windows restarts so ongoing projects, task results, and
specialist routing history remain available across sessions.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "kairo_tasks.db"


class TaskStore:
    """Thread-safe SQLite store for tasks and ongoing projects."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = Path(db_path or DEFAULT_DB_PATH)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS projects (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        goal TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'active',
                        specialist TEXT NOT NULL DEFAULT 'auto',
                        notes TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS tasks (
                        id TEXT PRIMARY KEY,
                        project_id TEXT,
                        timestamp TEXT NOT NULL,
                        prompt TEXT NOT NULL,
                        specialist TEXT NOT NULL DEFAULT 'computer',
                        status TEXT NOT NULL DEFAULT 'running',
                        steps INTEGER NOT NULL DEFAULT 0,
                        elapsed REAL NOT NULL DEFAULT 0.0,
                        reply TEXT NOT NULL DEFAULT '',
                        created_ts REAL NOT NULL
                    )
                    """
                )
                conn.commit()

    def add_task(
        self,
        task_id: str,
        prompt: str,
        specialist: str = "computer",
        project_id: str | None = None,
        status: str = "running",
    ) -> dict[str, Any]:
        ts_str = time.strftime("%Y-%m-%d %H:%M:%S")
        now_f = time.time()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO tasks
                    (id, project_id, timestamp, prompt, specialist, status, steps, elapsed, reply, created_ts)
                    VALUES (?, ?, ?, ?, ?, ?, 0, 0.0, '', ?)
                    """,
                    (task_id, project_id, ts_str, prompt, specialist, status, now_f),
                )
                conn.commit()
        return {
            "id": task_id,
            "project_id": project_id,
            "timestamp": ts_str,
            "prompt": prompt,
            "specialist": specialist,
            "status": status,
            "steps": 0,
            "elapsed": 0.0,
            "reply": "",
        }

    def update_task(
        self,
        task_id: str,
        *,
        status: str | None = None,
        steps: int | None = None,
        elapsed: float | None = None,
        reply: str | None = None,
    ) -> None:
        fields: list[str] = []
        vals: list[Any] = []
        if status is not None:
            fields.append("status = ?")
            vals.append(status)
        if steps is not None:
            fields.append("steps = ?")
            vals.append(int(steps))
        if elapsed is not None:
            fields.append("elapsed = ?")
            vals.append(round(float(elapsed), 2))
        if reply is not None:
            fields.append("reply = ?")
            vals.append(str(reply)[:4000])
        if not fields:
            return
        vals.append(task_id)
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    f"UPDATE tasks SET {', '.join(fields)} WHERE id = ?",
                    tuple(vals),
                )
                conn.commit()

    def list_tasks(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT id, project_id, timestamp, prompt, specialist, status, steps, elapsed, reply
                    FROM tasks
                    ORDER BY created_ts DESC
                    LIMIT ?
                    """,
                    (max(1, min(int(limit), 200)),),
                ).fetchall()
        return [dict(r) for r in rows]

    def upsert_project(
        self,
        name: str,
        goal: str = "",
        specialist: str = "auto",
        status: str = "active",
        notes: str = "",
        project_id: str | None = None,
    ) -> dict[str, Any]:
        pid = project_id or f"proj-{int(time.time() * 1000)}"
        now_s = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            with self._connect() as conn:
                existing = conn.execute(
                    "SELECT created_at FROM projects WHERE id = ?", (pid,)
                ).fetchone()
                created_at = existing["created_at"] if existing else now_s
                conn.execute(
                    """
                    INSERT OR REPLACE INTO projects
                    (id, name, goal, status, specialist, notes, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (pid, name.strip(), goal.strip(), status, specialist, notes.strip(), created_at, now_s),
                )
                conn.commit()
        return {
            "id": pid,
            "name": name.strip(),
            "goal": goal.strip(),
            "status": status,
            "specialist": specialist,
            "notes": notes.strip(),
            "created_at": created_at,
            "updated_at": now_s,
        }

    def list_projects(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT id, name, goal, status, specialist, notes, created_at, updated_at
                    FROM projects
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (max(1, min(int(limit), 100)),),
                ).fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict[str, int]:
        with self._lock:
            with self._connect() as conn:
                t_count = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
                p_count = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        return {"tasks": int(t_count), "projects": int(p_count)}
