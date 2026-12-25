"""Parallel sub-agent orchestration tool for splitting multi-part tasks concurrently."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


def register_subagent_tools(registry: ToolRegistry, agent: Any) -> None:
    """Register parallel read-mostly sub-agent delegation inside Jarvis."""

    async def run_parallel_subagents(tasks: list[str], max_concurrent: int = 3) -> dict[str, Any]:
        """Run up to N independent subtasks concurrently in isolated sessions and aggregate replies."""
        clean_tasks = [t.strip() for t in (tasks or []) if isinstance(t, str) and t.strip()]
        if not clean_tasks:
            return {"ok": False, "error": "Çalıştırılacak en az 1 alt görev metni gerekli."}

        cap = max(1, min(int(max_concurrent), 4))
        sem = asyncio.Semaphore(cap)

        async def _worker(idx: int, prompt: str) -> dict[str, Any]:
            async with sem:
                try:
                    res = await agent.run(
                        user_input=prompt,
                        session_id=f"subagent_{idx + 1}",
                        save_to_history=False,
                    )
                    return {
                        "index": idx + 1,
                        "task": prompt,
                        "ok": True,
                        "reply": res.reply,
                        "steps_used": res.steps_used,
                        "elapsed_seconds": res.elapsed_seconds,
                    }
                except Exception as exc:
                    logger.warning("Sub-agent #%d failed: %s", idx + 1, exc)
                    return {
                        "index": idx + 1,
                        "task": prompt,
                        "ok": False,
                        "error": f"{type(exc).__name__}: {exc}",
                    }

        results = await asyncio.gather(*[_worker(i, t) for i, t in enumerate(clean_tasks[:6])])
        succeeded = sum(1 for r in results if r.get("ok"))
        return {
            "ok": succeeded > 0,
            "total": len(results),
            "succeeded": succeeded,
            "failed": len(results) - succeeded,
            "results": results,
        }

    registry.register(
        name="run_parallel_subagents",
        description=(
            "Birden fazla bağımsız alt görevi (ör. araştırma, karşılaştırma, analiz) paralel alt "
            "ajanlara (izole oturumlarda) dağıtıp sonuçlarını tek yanıtta birleştirir."
        ),
        parameters={
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Paralel çalıştırılacak alt görev açıklamaları (en fazla 6).",
                },
                "max_concurrent": {
                    "type": "integer",
                    "default": 3,
                    "description": "Aynı anda çalışacak maksimum alt ajan sayısı (1-4).",
                },
            },
            "required": ["tasks"],
        },
        handler=run_parallel_subagents,
    )
