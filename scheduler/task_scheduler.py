"""APScheduler-based autonomous task & background job runner with multi-channel notifications."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from core.agent import AgentResult, JarvisAgent
from core.memory import MemoryStore
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

ResultNotifier = Callable[[int | None, str, list[Path], dict[str, Any]], Awaitable[None]]


class TaskScheduler:
    """Runs recurring cron, interval, delayed, and background goals autonomously."""

    def __init__(
        self,
        agent: JarvisAgent,
        memory: MemoryStore,
        default_chat_id: int | None = None,
    ) -> None:
        self.agent = agent
        self.memory = memory
        self.default_chat_id = default_chat_id
        self.scheduler = AsyncIOScheduler()
        self._notifiers: list[ResultNotifier] = []
        self._background_tasks: set[asyncio.Task[Any]] = set()

    def set_notifier(self, notifier: ResultNotifier) -> None:
        self._notifiers = [notifier]

    def add_notifier(self, notifier: ResultNotifier) -> None:
        if notifier not in self._notifiers:
            self._notifiers.append(notifier)

    def start(self) -> None:
        if not self.scheduler.running:
            self.scheduler.start()
        self._restore_saved_tasks()

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        for task in list(self._background_tasks):
            task.cancel()

    def _restore_saved_tasks(self) -> None:
        for task in self.memory.list_tasks(active_only=True):
            try:
                stype = task["schedule_type"]
                expr = task["schedule_expr"]
                if stype == "cron" and expr:
                    self._add_cron_job(task["id"], expr)
                elif stype == "interval" and expr.isdigit():
                    self._add_interval_job(task["id"], int(expr))
            except Exception as exc:
                logger.warning("Failed to restore task %s: %s", task["id"], exc)

    def _add_cron_job(self, task_id: int, cron_expr: str) -> None:
        parts = cron_expr.strip().split()
        if len(parts) != 5:
            raise ValueError(f"Cron ifadesi 5 parçalı olmalı (ör. '0 18 * * *'): {cron_expr}")
        trigger = CronTrigger.from_crontab(cron_expr)
        self.scheduler.add_job(
            self._execute_task,
            trigger=trigger,
            args=[task_id],
            id=f"jarvis_task_{task_id}",
            replace_existing=True,
        )

    def _add_interval_job(self, task_id: int, interval_minutes: int) -> None:
        trigger = IntervalTrigger(minutes=max(1, interval_minutes))
        self.scheduler.add_job(
            self._execute_task,
            trigger=trigger,
            args=[task_id],
            id=f"jarvis_task_{task_id}",
            replace_existing=True,
        )

    def _add_delayed_job(self, task_id: int, delay_minutes: int) -> None:
        run_at = datetime.now() + timedelta(minutes=max(1, delay_minutes))
        trigger = DateTrigger(run_date=run_at)
        self.scheduler.add_job(
            self._execute_task,
            trigger=trigger,
            args=[task_id],
            id=f"jarvis_task_{task_id}",
            replace_existing=True,
        )

    async def _broadcast(self, chat_id: int | None, text: str, attachments: list[Path], ctx: dict[str, Any]) -> None:
        for notifier in self._notifiers:
            try:
                await notifier(chat_id, text, attachments, ctx)
            except Exception as exc:
                logger.warning("Task notifier failed: %s", exc)

    async def _execute_task(self, task_id: int) -> None:
        task = self.memory.get_task(task_id)
        if not task:
            return
        chat_id = task.get("chat_id") or self.default_chat_id
        self.memory.update_task_status(task_id, "running")
        logger.info("Executing autonomous task #%d: %s", task_id, task["title"])

        try:
            result: AgentResult = await self.agent.run(
                user_input=(
                    f"[OTONOM GÖREV #{task_id} - {task['title']}]\n"
                    f"Şu görevi baştan sona tamamla ve sonucu net özetle:\n{task['prompt']}"
                ),
                session_id=f"task_{task_id}",
                approval_notifier=None,
                save_to_history=True,
                context_vars={"chat_id": chat_id, "task_id": task_id},
            )
            next_status = "pending" if task["schedule_type"] in {"cron", "interval"} else "completed"
            self.memory.update_task_status(task_id, next_status, result.reply)
            msg = f"🤖 **Otonom Görev Tamamlandı (#{task_id}: {task['title']})**\n\n{result.reply}"
            await self._broadcast(chat_id, msg, result.attachments, {"task_id": task_id})
        except Exception as exc:
            logger.exception("Autonomous task #%d failed", task_id)
            self.memory.update_task_status(task_id, "failed", str(exc))
            await self._broadcast(
                chat_id,
                f"⚠️ **Otonom Görev Hatası (#{task_id}: {task['title']})**\nHata: {exc}",
                [],
                {"task_id": task_id},
            )

    def spawn_background_task(self, title: str, prompt: str, chat_id: int | None) -> int:
        task_id = self.memory.create_task(
            title=title,
            prompt=prompt,
            schedule_type="once",
            schedule_expr="immediate",
            chat_id=chat_id or self.default_chat_id,
            status="pending",
        )
        t = asyncio.create_task(self._execute_task(task_id))
        self._background_tasks.add(t)
        t.add_done_callback(self._background_tasks.discard)
        return task_id

    def spawn_delayed_reminder(
        self, title: str, prompt: str, delay_minutes: int, chat_id: int | None = None
    ) -> int:
        """Schedule a one-shot reminder task (used by calendar meeting alerts)."""
        task_id = self.memory.create_task(
            title=title,
            prompt=prompt,
            schedule_type="once",
            schedule_expr=f"+{max(1, delay_minutes)}m",
            chat_id=chat_id or self.default_chat_id,
            status="pending",
        )
        self._add_delayed_job(task_id, delay_minutes)
        return task_id

    def register_tools(self, registry: ToolRegistry) -> None:
        """Expose scheduling capabilities to the agent via function calling."""

        def schedule_recurring_task(
            title: str,
            prompt: str,
            cron_expr: str,
            _context: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            parts = cron_expr.strip().split()
            if len(parts) != 5:
                return {"ok": False, "error": "cron_expr 5 parçalı olmalıdır (ör. '0 18 * * *' = her gün 18:00)."}
            chat_id = (_context or {}).get("chat_id") or self.default_chat_id
            task_id = self.memory.create_task(
                title=title,
                prompt=prompt,
                schedule_type="cron",
                schedule_expr=cron_expr,
                chat_id=chat_id,
                status="pending",
            )
            self._add_cron_job(task_id, cron_expr)
            return {"ok": True, "task_id": task_id, "title": title, "cron_expr": cron_expr}

        def schedule_delayed_or_interval_task(
            title: str,
            prompt: str,
            delay_minutes: int | None = None,
            interval_minutes: int | None = None,
            _context: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            if not delay_minutes and not interval_minutes:
                return {"ok": False, "error": "delay_minutes veya interval_minutes değerlerinden birini belirt."}
            chat_id = (_context or {}).get("chat_id") or self.default_chat_id
            if interval_minutes:
                task_id = self.memory.create_task(
                    title=title,
                    prompt=prompt,
                    schedule_type="interval",
                    schedule_expr=str(interval_minutes),
                    chat_id=chat_id,
                    status="pending",
                )
                self._add_interval_job(task_id, interval_minutes)
                return {"ok": True, "task_id": task_id, "mode": "interval", "every_minutes": interval_minutes}

            assert delay_minutes is not None
            task_id = self.memory.create_task(
                title=title,
                prompt=prompt,
                schedule_type="once",
                schedule_expr=f"+{delay_minutes}m",
                chat_id=chat_id,
                status="pending",
            )
            self._add_delayed_job(task_id, delay_minutes)
            return {"ok": True, "task_id": task_id, "mode": "delayed", "in_minutes": delay_minutes}

        def schedule_background_task(
            title: str,
            prompt: str,
            _context: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            chat_id = (_context or {}).get("chat_id") or self.default_chat_id
            task_id = self.spawn_background_task(title=title, prompt=prompt, chat_id=chat_id)
            return {
                "ok": True,
                "task_id": task_id,
                "message": "Arka plan görevi başlatıldı. Tamamlandığında kullanıcıya haber verilecek.",
            }

        def list_scheduled_tasks(active_only: bool = False) -> dict[str, Any]:
            tasks = self.memory.list_tasks(active_only=active_only)
            return {"ok": True, "tasks": tasks}

        def cancel_scheduled_task(task_id: int) -> dict[str, Any]:
            job_id = f"jarvis_task_{task_id}"
            if self.scheduler.get_job(job_id):
                self.scheduler.remove_job(job_id)
            deleted = self.memory.delete_task(task_id)
            return {"ok": deleted, "task_id": task_id}

        registry.register(
            name="schedule_recurring_task",
            description="Belirli bir cron takvimine göre tekrarlayan otonom görev zamanlar (ör. her gün 18:00 -> '0 18 * * *').",
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Kısa görev başlığı"},
                    "prompt": {"type": "string", "description": "Zamanı gelince Jarvis'in çalıştıracağı detaylı talimat"},
                    "cron_expr": {"type": "string", "description": "5 parçalı cron ifadesi (ör. '0 18 * * *')"},
                },
                "required": ["title", "prompt", "cron_expr"],
            },
            handler=schedule_recurring_task,
            accepts_context=True,
        )

        registry.register(
            name="schedule_delayed_or_interval_task",
            description="X dakika sonra tek seferlik veya her X dakikada bir tekrarlayan otonom görev zamanlar.",
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Kısa görev başlığı"},
                    "prompt": {"type": "string", "description": "Görev talimatı"},
                    "delay_minutes": {"type": "integer", "description": "Kaç dakika sonra çalışsın (tek seferlik)"},
                    "interval_minutes": {"type": "integer", "description": "Kaç dakikada bir tekrarlansın"},
                },
                "required": ["title", "prompt"],
            },
            handler=schedule_delayed_or_interval_task,
            accepts_context=True,
        )

        registry.register(
            name="schedule_background_task",
            description="Uzun sürecek bir görevi arka planda başlatır; bitince kullanıcıya Telegram/Discord üzerinden haber verir.",
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Kısa görev başlığı"},
                    "prompt": {"type": "string", "description": "Arka planda yürütülecek görev talimatı"},
                },
                "required": ["title", "prompt"],
            },
            handler=schedule_background_task,
            accepts_context=True,
        )

        registry.register(
            name="list_scheduled_tasks",
            description="Zamanlanmış ve arka plandaki tüm otonom görevleri listeler.",
            parameters={
                "type": "object",
                "properties": {
                    "active_only": {"type": "boolean", "default": False},
                },
            },
            handler=list_scheduled_tasks,
        )

        registry.register(
            name="cancel_scheduled_task",
            description="Verilen task_id'ye sahip zamanlanmış görevi iptal eder ve siler.",
            parameters={
                "type": "object",
                "properties": {
                    "task_id": {"type": "integer"},
                },
                "required": ["task_id"],
            },
            handler=cancel_scheduled_task,
        )
