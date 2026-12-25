"""Lightweight background active-window tracker with privacy filtering for self-improvement insights."""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import re
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

# Skip recording window titles matching privacy-sensitive keywords
_SENSITIVE_WINDOW_RE = re.compile(
    r"\b(password|parola|şifre|sifre|1password|bitwarden|keepass|incognito|gizli|"
    r"inprivate|private browsing|bank|banka|ziraat|garanti|işbank|isbank|akbank|"
    r"yapı kredi|yapikredi|vakıfbank|vakifbank|halkbank|enpara|papara|iban|kredi kartı)\b",
    re.IGNORECASE,
)

_CATEGORY_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("kodlama", re.compile(r"(visual studio|vscode|cursor|pycharm|intellij|webstorm|antigravity|codex|github|gitlab|stack overflow|python|git\b)", re.I)),
    ("terminal", re.compile(r"(powershell|windows terminal|cmd\.exe|command prompt|bash|wsl|ubuntu)", re.I)),
    ("arastirma", re.compile(r"(youtube|wikipedia|arxiv|medium|google|duckduckgo|chatgpt|gemini|claude|perplexity|docs\.)", re.I)),
    ("ofis", re.compile(r"(word|excel|powerpoint|outlook|notion|obsidian|onenote|pdf|acrobat|google docs|google sheets)", re.I)),
    ("iletisim", re.compile(r"(telegram|discord|whatsapp|slack|teams|zoom|meet|gmail|thunderbird)", re.I)),
    ("tasarim_medya", re.compile(r"(photoshop|illustrator|figma|canva|premiere|davinci|blender|capcut|spotify|vlc|youtube music)", re.I)),
    ("oyun", re.compile(r"(football manager|ea sports|steam|epic games|riot|valorant|league of legends|fifa)", re.I)),
]


def categorize_activity(app_name: str, window_title: str) -> str:
    """Classify an active window into a broad productivity/interest category."""
    combined = f"{app_name} {window_title}"
    for category, pattern in _CATEGORY_RULES:
        if pattern.search(combined):
            return category
    return "diger"


def is_sensitive_window(window_title: str) -> bool:
    """Return True if the window title looks private/sensitive and should not be logged."""
    if not window_title.strip():
        return True
    return bool(_SENSITIVE_WINDOW_RE.search(window_title))


def get_active_window_info() -> tuple[str, str]:
    """Return (app_name, window_title) for the current foreground window on Windows (0 extra deps)."""
    if os.name != "nt":
        return "", ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "", ""

        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()

        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        app_name = ""
        if pid.value:
            try:
                import psutil

                app_name = psutil.Process(pid.value).name()
            except Exception:
                app_name = ""
        return app_name, title
    except Exception as exc:
        logger.debug("Aktif pencere okunamadı: %s", exc)
        return "", ""


class ActivityTracker:
    """Async low-overhead background daemon logging where the user is active."""

    def __init__(self, learning_store: Any, poll_seconds: int = 15, enabled: bool = True) -> None:
        self.store = learning_store
        self.poll_seconds = max(5, min(int(poll_seconds), 300))
        self.enabled = enabled
        self._paused = False
        self._task: asyncio.Task[None] | None = None
        self._last_signature: tuple[str, str] | None = None
        self._last_tick: float | None = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def is_paused(self) -> bool:
        return self._paused

    def start(self) -> None:
        if not self.enabled or self.is_running:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._paused = False
        self._task = loop.create_task(self._run_loop())
        logger.info("ActivityTracker başlatıldı (aralık: %ds).", self.poll_seconds)

    def pause(self) -> None:
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None
        self._last_signature = None

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "running": self.is_running,
            "paused": self._paused,
            "poll_seconds": self.poll_seconds,
            "last_active_app": self._last_signature[0] if self._last_signature else "",
            "last_recorded_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    async def record_sample(self, app_name: str, window_title: str, duration_seconds: int) -> bool:
        """Record a single active-window sample if it passes privacy filtering."""
        if not app_name and not window_title:
            return False
        if is_sensitive_window(window_title):
            logger.debug("Gizli pencere başlığı atlandı.")
            return False
        category = categorize_activity(app_name, window_title)
        safe_title = window_title[:240]
        self.store.record_activity(
            app_name=app_name or "unknown",
            window_title=safe_title,
            category=category,
            duration_seconds=max(1, duration_seconds),
        )
        self._last_signature = (app_name or "unknown", safe_title)
        return True

    async def _run_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self.poll_seconds)
                if self._paused:
                    continue
                app_name, title = await asyncio.to_thread(get_active_window_info)
                if app_name or title:
                    await self.record_sample(app_name, title, self.poll_seconds)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.debug("ActivityTracker döngü uyarısı: %s", exc)
