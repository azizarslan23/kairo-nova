"""Unit & integration smoke tests for J.A.R.V.I.S. full modular suite."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import Settings
from core.agent import JarvisAgent
from core.llm_client import LLMResponse, ToolCallRequest
from core.memory import MemoryStore
from core.safety import ApprovalManager, assess_tool_risk
from scheduler.task_scheduler import TaskScheduler
from tools.registry import ToolRegistry
from tools.system_tools import register_system_tools


def test_jarvis_robotic_voice_dsp() -> None:
    import numpy as np
    from interfaces.voice_local import apply_jarvis_voice_fx

    sr = 24000
    t = np.linspace(0, 0.25, int(sr * 0.25), endpoint=False)
    fake_voice = (np.sin(2 * np.pi * 220 * t) * 16000).astype(np.int16)
    stereo_in = np.column_stack([fake_voice, fake_voice])

    for preset in ("jarvis", "robot", "natural"):
        out = apply_jarvis_voice_fx(stereo_in, sample_rate=sr, preset=preset)
        assert out.shape == (len(fake_voice), 2)
        assert out.dtype == np.float32
        assert np.isfinite(out).all()
        assert float(np.max(np.abs(out))) <= 1.0


class MockLLM:
    """Deterministic mock LLM verifying tool calling, safety denial handling, and self-correction."""

    def __init__(self, scripted_responses: list[LLMResponse]) -> None:
        self._responses = list(scripted_responses)
        self.recorded_messages: list[list[dict[str, Any]]] = []

    async def chat_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        self.recorded_messages.append(messages)
        if not self._responses:
            return LLMResponse(content="Tamamlandı.", raw_assistant_message={"role": "assistant", "content": "Tamamlandı."})
        return self._responses.pop(0)


def test_memory_store_crud_and_search(tmp_path: Path) -> None:
    db = tmp_path / "test_mem.db"
    mem = MemoryStore(db)

    mem.add_message("s1", "user", "Merhaba Jarvis, proje raporunu hazırla")
    mem.add_message("s1", "assistant", "Hazırlıyorum efendim.")
    history = mem.get_recent_messages("s1")
    assert len(history) == 2
    assert history[0]["content"].startswith("Merhaba Jarvis")

    hits = mem.search_messages("rapor")
    assert len(hits) == 1
    assert hits[0]["session_id"] == "s1"

    mem.set_preference("dil", "Türkçe")
    assert mem.get_preference("dil") == "Türkçe"
    assert mem.delete_preference("dil") is True
    assert mem.get_preference("dil") is None

    tid = mem.create_task("Günlük özet", "Haberleri özetle", "cron", "0 18 * * *", chat_id=12345)
    tasks = mem.list_tasks(active_only=True)
    assert len(tasks) == 1
    assert tasks[0]["id"] == tid

    mem.update_task_status(tid, "completed", "Özet hazır")
    assert mem.get_task(tid)["status"] == "completed"
    assert mem.clear_session("s1") == 2


def test_safety_risk_assessment() -> None:
    assert assess_tool_risk("delete_file", {"path": "C:\\test.txt"}).requires_approval is True
    assert assess_tool_risk("close_application", {"process_name": "notepad.exe"}).requires_approval is True
    assert assess_tool_risk("window_control", {"action": "close", "title_query": "Notepad"}).requires_approval is True
    assert assess_tool_risk("window_control", {"action": "list"}).requires_approval is False
    assert assess_tool_risk("send_email", {"to": "a@b.com", "subject": "Hi", "body": "..."}).requires_approval is True
    assert assess_tool_risk("system_power_action", {"action": "lock"}).requires_approval is True
    assert assess_tool_risk("run_command", {"command": "Remove-Item C:\\foo -Recurse"}).requires_approval is True
    assert assess_tool_risk("run_command", {"command": "Get-Process | Select-Object -First 5"}).requires_approval is False
    assert assess_tool_risk("get_system_status", {}).requires_approval is False


def test_search_files_and_scheduler_registration(tmp_path: Path) -> None:
    async def _run() -> None:
        settings = Settings(
            data_dir=tmp_path,
            screenshots_dir=tmp_path / "shots",
            db_path=tmp_path / "sched.db",
        )
        memory = MemoryStore(settings.db_path)
        registry = ToolRegistry()
        register_system_tools(registry, settings, memory)

        sample = tmp_path / "fatura_2026.pdf"
        sample.write_text("dummy", encoding="utf-8")

        res = await registry.execute("search_files", {"query": "fatura", "root_dir": str(tmp_path)})
        assert res["ok"] is True
        assert len(res["matches"]) == 1
        assert res["matches"][0]["name"] == "fatura_2026.pdf"

        agent = JarvisAgent(settings, MockLLM([]), memory, registry, ApprovalManager())  # type: ignore[arg-type]
        scheduler = TaskScheduler(agent, memory)
        scheduler.register_tools(registry)
        scheduler.start()
        try:
            sched_res = await registry.execute(
                "schedule_delayed_or_interval_task",
                {"title": "RAM Kontrol", "prompt": "RAM kontrol et", "interval_minutes": 15},
            )
            assert sched_res["ok"] is True
            assert sched_res["every_minutes"] == 15
        finally:
            scheduler.shutdown()

    asyncio.run(_run())


def test_fast_router_and_ram_optimizer(tmp_path: Path) -> None:
    async def _run() -> None:
        settings = Settings(
            data_dir=tmp_path,
            screenshots_dir=tmp_path / "shots",
            db_path=tmp_path / "fast.db",
        )
        memory = MemoryStore(settings.db_path)
        registry = ToolRegistry()
        register_system_tools(registry, settings, memory)
        agent = JarvisAgent(settings, MockLLM([]), memory, registry, ApprovalManager())  # type: ignore[arg-type]

        r1 = await agent.run("Otonom modu aç", session_id="fast_s", save_to_history=False)
        assert settings.autonomous_mode is True
        assert r1.steps_used == 1
        assert r1.elapsed_seconds < 0.5

        r2 = await agent.run("Otonom modu kapat", session_id="fast_s", save_to_history=False)
        assert settings.autonomous_mode is False
        assert "Güvenli" in r2.reply

        opt_res = await registry.execute("optimize_ram_and_temp", {})
        assert opt_res["ok"] is True
        assert "ram_used_gb" in opt_res

    asyncio.run(_run())


def test_agent_self_correction_and_safety_gate(tmp_path: Path) -> None:
    async def _run() -> None:
        settings = Settings(
            data_dir=tmp_path,
            screenshots_dir=tmp_path / "shots",
            db_path=tmp_path / "agent.db",
            autonomous_mode=False,
        )
        memory = MemoryStore(settings.db_path)
        registry = ToolRegistry()
        register_system_tools(registry, settings, memory)
        approval_manager = ApprovalManager(timeout_seconds=5)

        target_file = tmp_path / "demo.txt"

        scripted = [
            LLMResponse(
                content="",
                tool_calls=[ToolCallRequest(id="c1", name="read_file", arguments={"path": str(target_file)})],
                raw_assistant_message={
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": f'{{"path": "{target_file.as_posix()}"}}'},
                        }
                    ],
                },
            ),
            LLMResponse(
                content="",
                tool_calls=[
                    ToolCallRequest(id="c2", name="write_file", arguments={"path": str(target_file), "content": "Jarvis test"})
                ],
                raw_assistant_message={
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "write_file", "arguments": "{}"}}],
                },
            ),
            LLMResponse(
                content="",
                tool_calls=[ToolCallRequest(id="c3", name="delete_file", arguments={"path": str(target_file)})],
                raw_assistant_message={
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"id": "c3", "type": "function", "function": {"name": "delete_file", "arguments": "{}"}}],
                },
            ),
            LLMResponse(
                content="Dosya oluşturuldu ancak silme işlemi onaylanmadığı için korundu.",
                raw_assistant_message={
                    "role": "assistant",
                    "content": "Dosya oluşturuldu ancak silme işlemi onaylanmadığı için korundu.",
                },
            ),
        ]

        mock_llm = MockLLM(scripted)
        agent = JarvisAgent(settings, mock_llm, memory, registry, approval_manager)  # type: ignore[arg-type]

        approval_requests: list[str] = []

        async def deny_notifier(approval_id: str, tool_name: str, args: dict[str, Any], reason: str) -> None:
            approval_requests.append(tool_name)
            approval_manager.resolve(approval_id, False)

        result = await agent.run(
            user_input="demo.txt dosyasını kontrol et ve sil",
            session_id="test_sess",
            approval_notifier=deny_notifier,
        )

        assert result.steps_used == 4
        assert "onaylanmadığı" in result.reply
        assert approval_requests == ["delete_file"]
        assert target_file.exists()
        assert target_file.read_text(encoding="utf-8") == "Jarvis test"

    asyncio.run(_run())
