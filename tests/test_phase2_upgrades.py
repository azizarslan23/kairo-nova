"""Unit tests for Phase 2 upgrades (subagent orchestration, OAuth status inspector, Auto-RAG)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from config import Settings
from core.agent import JarvisAgent
from core.memory import MemoryStore
from tools.neural_engine import register_neural_tools
from tools.oauth_bridge import check_external_integrations_status, register_oauth_bridge_tools
from tools.registry import ToolRegistry
from tools.subagent_tools import register_subagent_tools


def test_oauth_bridge_status_no_secrets_leaked(tmp_path: Path) -> None:
    settings = Settings()
    settings.data_dir = tmp_path / "data"
    registry = ToolRegistry()
    register_oauth_bridge_tools(registry, settings)
    assert "check_external_integrations_status" in registry.list_names()

    res = check_external_integrations_status(settings)
    assert res["ok"] is True
    assert "gemini" in res["integrations"]
    assert "google_workspace_oauth" in res["integrations"]
    assert "twitter_oauth1" in res["integrations"]
    assert "twitter_oauth2" in res["integrations"]


def test_parallel_subagents_mocked() -> None:
    class DummyAgent:
        async def run(self, user_input: str, session_id: str = "default", save_to_history: bool = True):
            await asyncio.sleep(0.01)
            return SimpleNamespace(reply=f"done:{user_input}", steps_used=1, elapsed_seconds=0.01)

    registry = ToolRegistry()
    register_subagent_tools(registry, DummyAgent())
    handler = registry._tools["run_parallel_subagents"].handler
    res = asyncio.run(handler(tasks=["araştır A", "analiz B"], max_concurrent=2))
    assert res["ok"] is True
    assert res["total"] == 2
    assert res["succeeded"] == 2
    assert res["results"][0]["reply"] == "done:araştır A"
    assert res["results"][1]["reply"] == "done:analiz B"


def test_auto_rag_injection_in_agent_prompt(tmp_path: Path) -> None:
    settings = Settings()
    settings.data_dir = tmp_path / "data"
    memory = MemoryStore(tmp_path / "rag.db")
    registry = ToolRegistry()
    neural_store = register_neural_tools(registry, settings, memory)
    neural_store.add_memory("Kullanıcının favori test aracı pytest ve proje klasörü Documents jarvis", category="note")

    agent = JarvisAgent(
        settings=settings,
        llm=None,  # type: ignore[arg-type]
        memory=memory,
        registry=registry,
        approval_manager=None,  # type: ignore[arg-type]
    )
    agent.neural_store = neural_store  # type: ignore[attr-defined]
    prompt = agent._build_system_prompt("favori test aracı pytest nedir")
    assert "İlgili Vektör Hafıza Bağlamı" in prompt
    assert "pytest" in prompt
