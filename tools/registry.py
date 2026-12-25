"""Tool registry generating OpenAI function-calling schemas and dispatching calls safely."""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

logger = logging.getLogger(__name__)

TelemetryCallback = Callable[[str, str, int, str], None]
PreHookCallback = Callable[[str, dict[str, Any]], None]


@dataclass
class RegisteredTool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Any]
    accepts_context: bool = False


class ToolRegistry:
    """Central registry for Jarvis tools with telemetry & hook middleware."""

    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}
        self._telemetry_callbacks: list[TelemetryCallback] = []
        self._pre_hooks: list[PreHookCallback] = []

    def add_telemetry_callback(self, cb: TelemetryCallback) -> None:
        if cb not in self._telemetry_callbacks:
            self._telemetry_callbacks.append(cb)

    def add_pre_hook(self, cb: PreHookCallback) -> None:
        if cb not in self._pre_hooks:
            self._pre_hooks.append(cb)

    def _emit_telemetry(self, name: str, status: str, duration_ms: int, note: str = "") -> None:
        for cb in self._telemetry_callbacks:
            try:
                cb(name, status, duration_ms, note)
            except Exception as exc:
                logger.debug("Telemetry callback failed: %s", exc)

    def register(
        self,
        name: str,
        description: str,
        parameters: dict[str, Any],
        handler: Callable[..., Any],
        accepts_context: bool = False,
    ) -> None:
        self._tools[name] = RegisteredTool(
            name=name,
            description=description,
            parameters=parameters,
            handler=handler,
            accepts_context=accepts_context,
        )

    def get_openai_tools(self, names: set[str] | None = None) -> list[dict[str, Any]]:
        if names is None:
            tools_iter = self._tools.values()
        else:
            tools_iter = [t for k, t in self._tools.items() if k in names]
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            }
            for tool in tools_iter
        ]

    def list_names(self) -> list[str]:
        return list(self._tools.keys())

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        context_vars: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        tool = self._tools.get(name)
        if tool is None:
            self._emit_telemetry(name, "error", 0, "unknown_tool")
            return {"ok": False, "error": f"Bilinmeyen araç: {name}"}

        if "_raw" in arguments:
            self._emit_telemetry(name, "error", 0, "invalid_json")
            return {
                "ok": False,
                "error": f"Geçersiz JSON argümanı alındı: {arguments['_raw']}. Lütfen geçerli JSON gönder.",
            }

        for hook in self._pre_hooks:
            try:
                hook(name, arguments)
            except Exception as exc:
                logger.debug("Pre-hook failed for %s: %s", name, exc)

        started = time.perf_counter()
        try:
            kwargs = dict(arguments)
            if tool.accepts_context:
                kwargs["_context"] = context_vars or {}

            if inspect.iscoroutinefunction(tool.handler):
                result = await tool.handler(**kwargs)
            else:
                result = await asyncio.to_thread(tool.handler, **kwargs)

            elapsed_ms = int((time.perf_counter() - started) * 1000)
            if isinstance(result, dict):
                status = "ok" if result.get("ok", True) else "error"
                self._emit_telemetry(name, status, elapsed_ms, str(result.get("error", ""))[:160])
                return result
            self._emit_telemetry(name, "ok", elapsed_ms)
            return {"ok": True, "result": result}
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.exception("Tool execution failed: %s", name)
            self._emit_telemetry(name, "error", elapsed_ms, f"{type(exc).__name__}: {exc}"[:160])
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
