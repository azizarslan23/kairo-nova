"""Lightweight proactive file watcher (zero extra dependencies, low RAM polling)."""

from __future__ import annotations

import collections
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_DEFAULT_EXTS = {".pdf", ".zip", ".rar", ".log", ".txt", ".csv", ".xlsx", ".docx", ".png", ".jpg"}


class ProactiveFileWatcher:
    """Watches folders in a tiny daemon thread and records newly added files without LLM calls."""

    def __init__(
        self,
        folders: list[Path] | None = None,
        interval_seconds: float = 5.0,
        max_events: int = 50,
    ) -> None:
        self.interval_seconds = max(2.0, float(interval_seconds))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._running = False
        self._events: collections.deque[dict[str, Any]] = collections.deque(maxlen=max_events)
        self._seen: dict[str, set[str]] = {}
        self.folders: list[Path] = []
        default_folders = folders if folders is not None else [Path.home() / "Downloads"]
        for f in default_folders:
            self.add_folder(f)

    def add_folder(self, folder: Path | str) -> bool:
        p = Path(folder).expanduser()
        if not p.exists() or not p.is_dir():
            return False
        key = str(p.resolve())
        with self._lock:
            if key not in self._seen:
                self.folders.append(p.resolve())
                self._seen[key] = self._snapshot(p.resolve())
        return True

    def _snapshot(self, folder: Path) -> set[str]:
        found: set[str] = set()
        try:
            for item in folder.iterdir():
                if item.is_file() and item.suffix.lower() in _DEFAULT_EXTS:
                    found.add(item.name)
        except Exception:
            pass
        return found

    def _poll_once(self) -> list[dict[str, Any]]:
        new_items: list[dict[str, Any]] = []
        with self._lock:
            targets = list(self.folders)
        for folder in targets:
            key = str(folder)
            curr = self._snapshot(folder)
            with self._lock:
                prev = self._seen.get(key, set())
                added = sorted(curr - prev)
                self._seen[key] = curr
            for fname in added:
                fpath = folder / fname
                try:
                    size_kb = round(fpath.stat().st_size / 1024.0, 1)
                except OSError:
                    size_kb = 0.0
                evt = {
                    "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "folder": str(folder),
                    "name": fname,
                    "path": str(fpath),
                    "ext": fpath.suffix.lower(),
                    "size_kb": size_kb,
                }
                with self._lock:
                    self._events.appendleft(evt)
                new_items.append(evt)
        return new_items

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._poll_once()
            except Exception:
                pass
            self._stop_event.wait(self.interval_seconds)
        self._running = False

    def start(self) -> None:
        if self._running and self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="kairo-file-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "running": self._running,
                "interval_seconds": self.interval_seconds,
                "folders": [str(f) for f in self.folders],
                "events_count": len(self._events),
                "recent_events": list(self._events)[:20],
            }
