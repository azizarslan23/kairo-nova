"""MCP (Model Context Protocol) server registry, health probe, and plugin management tools."""

from __future__ import annotations

import json
import logging
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from config import Settings
from tools.registry import ToolRegistry

logger = logging.getLogger("JarvisMCPEngine")


class JarvisMCPEngine:
    """Manages external MCP server definitions and probes HTTP/SSE endpoints safely."""

    def __init__(self, registry_path: str | Path = "mcp_registry.json") -> None:
        self.registry_path = Path(registry_path)
        self.plugins: dict[str, dict[str, Any]] = {}
        self.load_registry()

    def load_registry(self) -> None:
        if self.registry_path.exists():
            try:
                data = json.loads(self.registry_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self.plugins = data
            except Exception as exc:
                logger.warning("MCP registry yükleme hatası: %s", exc)
                self.plugins = {}

    def save_registry(self) -> None:
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        self.registry_path.write_text(
            json.dumps(self.plugins, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def register_plugin(
        self,
        name: str,
        endpoint_or_command: str,
        transport: str = "http",
        capabilities: list[str] | None = None,
    ) -> dict[str, Any]:
        clean = name.strip()
        if not clean:
            return {"ok": False, "error": "Sunucu adı boş olamaz."}
        self.plugins[clean] = {
            "endpoint": endpoint_or_command.strip(),
            "transport": transport.strip().lower() or "http",
            "capabilities": capabilities or [],
            "status": "registered",
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        self.save_registry()
        return {"ok": True, "name": clean, "entry": self.plugins[clean]}

    def remove_plugin(self, name: str) -> dict[str, Any]:
        clean = name.strip()
        if clean not in self.plugins:
            return {"ok": False, "error": f"Kayıt bulunamadı: {clean}"}
        del self.plugins[clean]
        self.save_registry()
        return {"ok": True, "removed": clean}

    def list_plugins(self) -> dict[str, dict[str, Any]]:
        return dict(self.plugins)

    def probe_plugin(self, name: str, timeout: float = 2.0) -> dict[str, Any]:
        entry = self.plugins.get(name.strip())
        if not entry:
            return {"ok": False, "error": f"Kayıt bulunamadı: {name}"}
        if entry.get("transport") != "http":
            return {
                "ok": True,
                "name": name,
                "transport": entry.get("transport"),
                "note": "stdio sunucuları çağrı anında çalıştırılır; HTTP sağlık kontrolü atlandı.",
            }
        url = entry.get("endpoint", "")
        if not url.startswith(("http://", "https://")):
            return {"ok": False, "error": "Geçersiz HTTP endpoint."}
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "JARVIS-MCP-Probe"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return {"ok": True, "name": name, "reachable": True, "status_code": resp.status}
        except Exception as exc:
            return {"ok": True, "name": name, "reachable": False, "error": str(exc)}


def register_mcp_tools(registry: ToolRegistry, settings: Settings) -> JarvisMCPEngine:
    """Register MCP server management tools into Jarvis ToolRegistry."""
    engine = JarvisMCPEngine(registry_path=settings.data_dir.parent / "mcp_registry.json")

    registry.register(
        name="mcp_list_servers",
        description="Kayıtlı harici MCP (Model Context Protocol) sunucularını listeler.",
        parameters={"type": "object", "properties": {}},
        handler=lambda: {"ok": True, "servers": engine.list_plugins()},
    )
    registry.register(
        name="mcp_register_server",
        description="Yeni bir MCP sunucusunu (HTTP veya stdio) mcp_registry.json içine kaydeder.",
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "endpoint_or_command": {"type": "string"},
                "transport": {"type": "string", "enum": ["http", "stdio"], "default": "http"},
                "capabilities": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["name", "endpoint_or_command"],
        },
        handler=lambda name, endpoint_or_command, transport="http", capabilities=None: engine.register_plugin(
            name=name,
            endpoint_or_command=endpoint_or_command,
            transport=transport,
            capabilities=capabilities,
        ),
    )
    registry.register(
        name="mcp_remove_server",
        description="Kayıtlı bir MCP sunucusunu listeden kaldırır.",
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
        handler=engine.remove_plugin,
    )
    registry.register(
        name="mcp_probe_server",
        description="Kayıtlı bir HTTP MCP sunucusunun erişilebilirliğini kontrol eder.",
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
        handler=engine.probe_plugin,
    )
    return engine
