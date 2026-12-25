"""Interactive local CLI mode for testing and operating Jarvis from the terminal."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from config import Settings
from core.agent import JarvisAgent
from core.memory import MemoryStore
from core.safety import ApprovalManager


async def run_cli(
    settings: Settings,
    agent: JarvisAgent,
    approval_manager: ApprovalManager,
    memory: MemoryStore | None = None,
) -> None:
    """Run an interactive terminal REPL with interactive approval prompts and slash commands."""
    print("=" * 60)
    print(f"  J.A.R.V.I.S. CLI | Model: {settings.active_model} ({settings.llm_provider})")
    print("  Komutlar: /status, /auto on|off, /tasks, /clear, exit")
    print("=" * 60)

    async def cli_approval_notifier(approval_id: str, tool_name: str, args: dict[str, Any], reason: str) -> None:
        print(f"\n⚠️  [GÜVENLİK ONAYI] Araç: {tool_name}")
        print(f"   Sebep: {reason}")
        print(f"   Parametreler: {json.dumps(args, ensure_ascii=False)}")
        ans = await asyncio.to_thread(input, "   Onaylıyor musunuz? [e/H]: ")
        approved = ans.strip().lower() in {"e", "evet", "y", "yes"}
        approval_manager.resolve(approval_id, approved)

    while True:
        try:
            user_text = await asyncio.to_thread(input, "\nSen > ")
        except (EOFError, KeyboardInterrupt):
            break

        user_text = user_text.strip()
        if not user_text:
            continue
        lower = user_text.lower()
        if lower in {"exit", "quit", "çık", "cik"}:
            break

        if lower == "/status":
            res = await agent.registry.execute("get_system_status", {})
            print(f"\n💻 {json.dumps(res, ensure_ascii=False, indent=2)}")
            continue

        if lower.startswith("/auto"):
            arg = lower.split()[1] if len(lower.split()) > 1 else ""
            if arg in {"on", "aç", "ac"}:
                settings.autonomous_mode = True
                print("⚡ Otonom mod AÇILDI.")
            elif arg in {"off", "kapat"}:
                settings.autonomous_mode = False
                print("🛡️ Güvenli mod AÇILDI.")
            else:
                print(f"Mevcut mod: {'Otonom' if settings.autonomous_mode else 'Güvenli'}")
            continue

        if lower == "/clear" and memory:
            removed = memory.clear_session("cli_local")
            print(f"🧹 Sohbet geçmişi temizlendi ({removed} mesaj).")
            continue

        if lower == "/tasks" and memory:
            tasks = memory.list_tasks()
            print(f"\n📋 Görevler ({len(tasks)}):", json.dumps(tasks[:10], ensure_ascii=False, indent=2))
            continue

        try:
            result = await agent.run(
                user_input=user_text,
                session_id="cli_local",
                approval_notifier=cli_approval_notifier,
            )
            print(f"\nJarvis > {result.reply}")
            if result.attachments:
                print(f"[Ekler]: {', '.join(str(p) for p in result.attachments)}")
        except Exception as exc:
            print(f"\n❌ Hata oluştu: {exc}")
