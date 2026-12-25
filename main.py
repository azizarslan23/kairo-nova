"""Unified entry point for K.A.I.R.O. Personal Assistant."""

from __future__ import annotations

import argparse
import asyncio
import logging

from config import Settings
from core.agent import JarvisAgent
from core.llm_client import LLMClient
from core.memory import MemoryStore
from core.safety import ApprovalManager
from interfaces.cli import run_cli
from interfaces.discord_bot import DiscordInterface
from interfaces.telegram_bot import TelegramInterface
from interfaces.voice_local import LocalVoiceInterface
from scheduler.task_scheduler import TaskScheduler
from tools.browser_tools import BrowserManager, register_browser_tools
from tools.calendar_tools import register_calendar_tools
from tools.coding_agent_tools import register_coding_agent_tools
from tools.game_agent import register_game_agent_tools
from tools.grok_suite import register_grok_suite_tools
from tools.jarvis_pro_suite import register_jarvis_pro_tools
from tools.learning_tools import register_learning_tools
from tools.mcp_engine import register_mcp_tools
from tools.neural_engine import register_neural_tools
from tools.oauth_bridge import register_oauth_bridge_tools
from tools.registry import ToolRegistry
from tools.research_pdf_tools import register_research_pdf_tools
from tools.self_evolution import register_self_evolution_tools
from tools.skydive_engine import register_skydive_tools
from tools.stark_suite import register_stark_suite_tools
from tools.subagent_tools import register_subagent_tools
from tools.system_tools import register_system_tools
from tools.trading_tools import register_trading_tools
from tools.twitter_tools import register_twitter_tools
from tools.vision_gui_tools import register_vision_gui_tools

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger("jarvis")


def build_jarvis(settings: Settings) -> tuple[JarvisAgent, MemoryStore, ApprovalManager, BrowserManager, TaskScheduler]:
    memory = MemoryStore(settings.db_path)
    llm = LLMClient(settings)
    registry = ToolRegistry()
    approval_manager = ApprovalManager(timeout_seconds=120)
    browser_manager = BrowserManager(settings)

    register_system_tools(registry, settings, memory)
    register_browser_tools(registry, browser_manager)
    register_vision_gui_tools(registry, settings)
    register_research_pdf_tools(registry, settings)
    _, activity_tracker = register_learning_tools(registry, settings, memory)

    agent = JarvisAgent(
        settings=settings,
        llm=llm,
        memory=memory,
        registry=registry,
        approval_manager=approval_manager,
    )
    agent.activity_tracker = activity_tracker  # type: ignore[attr-defined]

    default_chat_id = settings.telegram_allowed_user_ids[0] if settings.telegram_allowed_user_ids else None
    scheduler = TaskScheduler(agent=agent, memory=memory, default_chat_id=default_chat_id)
    scheduler.register_tools(registry)
    register_calendar_tools(registry, settings, memory, scheduler=scheduler)
    register_twitter_tools(registry, settings, memory, scheduler=scheduler)
    register_stark_suite_tools(registry, settings, memory, scheduler=scheduler)
    register_trading_tools(registry, settings, memory)
    register_coding_agent_tools(registry, settings)
    register_grok_suite_tools(registry, settings)
    register_self_evolution_tools(registry, settings, memory, scheduler=scheduler)
    neural_store = register_neural_tools(registry, settings, memory)
    agent.neural_store = neural_store  # type: ignore[attr-defined]
    register_jarvis_pro_tools(registry, settings, memory)
    register_mcp_tools(registry, settings)
    register_subagent_tools(registry, agent)
    register_oauth_bridge_tools(registry, settings)
    from tools.chrome_cdp_tools import register_chrome_cdp_tools
    from tools.ecosystem_upgrades import register_ecosystem_tools
    from tools.live_vision_engine import register_live_vision_tools
    from tools.macro_engine import register_macro_tools
    from tools.uia_tools import register_uia_tools

    register_chrome_cdp_tools(registry)
    register_uia_tools(registry)
    macro_engine = register_macro_tools(registry, memory)
    agent.macro_engine = macro_engine  # type: ignore[attr-defined]
    observability = register_ecosystem_tools(registry, settings, memory)
    agent.observability = observability  # type: ignore[attr-defined]
    live_vision = register_live_vision_tools(registry, settings)
    agent.live_vision = live_vision  # type: ignore[attr-defined]
    vega_live = register_skydive_tools(registry, settings)
    agent.vega_live = vega_live  # type: ignore[attr-defined]
    register_game_agent_tools(registry, settings, memory, live_controller=vega_live)

    try:
        memory.backup_database(keep_last=10)
    except Exception as exc:
        logger.warning("Startup DB backup skipped: %s", exc)

    return agent, memory, approval_manager, browser_manager, scheduler


def _has_valid_token(val: str, placeholder: str) -> bool:
    return bool(val) and val != placeholder


async def run_app(mode: str) -> None:
    settings = Settings()
    agent, memory, approval_manager, browser_manager, scheduler = build_jarvis(settings)
    scheduler.start()
    activity_tracker = getattr(agent, "activity_tracker", None)
    if activity_tracker is not None:
        activity_tracker.start()

    telegram_bot: TelegramInterface | None = None
    discord_bot: DiscordInterface | None = None
    voice_task: asyncio.Task[None] | None = None
    voice_iface: LocalVoiceInterface | None = None

    try:
        if mode == "cli":
            await run_cli(settings, agent, approval_manager, memory=memory)
            return

        if mode == "voice":
            voice_iface = LocalVoiceInterface(settings, agent)
            await voice_iface.run()
            return

        has_tg = _has_valid_token(settings.telegram_bot_token, "your_telegram_bot_token_here")
        has_dc = bool(settings.discord_bot_token)

        if mode in {"all", "telegram"} and has_tg:
            telegram_bot = TelegramInterface(
                settings=settings,
                agent=agent,
                memory=memory,
                approval_manager=approval_manager,
                scheduler=scheduler,
            )
            await telegram_bot.start()
        elif mode == "telegram" and not has_tg:
            raise RuntimeError("TELEGRAM_BOT_TOKEN `.env` dosyasında tanımlı değil!")

        if mode in {"all", "discord"} and has_dc:
            discord_bot = DiscordInterface(
                settings=settings,
                agent=agent,
                memory=memory,
                approval_manager=approval_manager,
                scheduler=scheduler,
            )
            await discord_bot.start()
        elif mode == "discord" and not has_dc:
            raise RuntimeError("DISCORD_BOT_TOKEN `.env` dosyasında tanımlı değil!")

        if settings.enable_voice_local:
            voice_iface = LocalVoiceInterface(settings, agent)
            voice_task = asyncio.create_task(voice_iface.run())

        if not telegram_bot and not discord_bot and not voice_task:
            logger.warning("Telegram/Discord tokenı veya yerel ses modu ayarlı değil; CLI moduna geçiliyor.")
            await run_cli(settings, agent, approval_manager, memory=memory)
            return

        logger.info("K.A.I.R.O. aktif! Durdurmak için Ctrl+C basın.")
        while True:
            await asyncio.sleep(1)
    except (asyncio.CancelledError, KeyboardInterrupt):
        logger.info("K.A.I.R.O. kapatılıyor...")
    finally:
        if voice_iface:
            voice_iface.stop()
        if voice_task:
            voice_task.cancel()
        if telegram_bot:
            await telegram_bot.stop()
        if discord_bot:
            await discord_bot.stop()
        if activity_tracker is not None:
            activity_tracker.stop()
        scheduler.shutdown()
        await browser_manager.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="K.A.I.R.O. - Kişisel Akıllı İşlem & Rehber Operatörü")
    parser.add_argument(
        "--mode",
        choices=["app", "all", "telegram", "discord", "cli", "voice"],
        default="app",
        help="Çalıştırma modu (varsayılan: app -> Masaüstü Uygulaması + Sistem Tepsisi)",
    )
    args = parser.parse_args()
    if args.mode == "app":
        from interfaces.desktop_app import launch_desktop_app

        launch_desktop_app()
        return
    try:
        asyncio.run(run_app(args.mode))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
