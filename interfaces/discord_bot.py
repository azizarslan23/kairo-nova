"""Discord remote control interface with voice attachments, file uploads, and inline approval buttons."""

from __future__ import annotations

import asyncio
import json
import logging
import tempfile
from pathlib import Path
from typing import Any

import discord

from config import Settings
from core.agent import JarvisAgent
from core.memory import MemoryStore
from core.safety import ApprovalManager
from scheduler.task_scheduler import TaskScheduler

logger = logging.getLogger(__name__)


def _chunk_text(text: str, max_len: int = 1900) -> list[str]:
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= max_len:
            chunks.append(remaining)
            break
        split_at = remaining.rfind("\n", 0, max_len)
        if split_at == -1:
            split_at = max_len
        chunks.append(remaining[:split_at])
        remaining = remaining[split_at:].lstrip("\n")
    return chunks


class _ApprovalView(discord.ui.View):
    def __init__(self, approval_manager: ApprovalManager, approval_id: str, allowed_ids: list[int]) -> None:
        super().__init__(timeout=125)
        self.approval_manager = approval_manager
        self.approval_id = approval_id
        self.allowed_ids = allowed_ids

    async def _resolve(self, interaction: discord.Interaction, approved: bool) -> None:
        if self.allowed_ids and interaction.user.id not in self.allowed_ids:
            await interaction.response.send_message("⛔ Bu işlem için yetkiniz yok.", ephemeral=True)
            return
        resolved = self.approval_manager.resolve(self.approval_id, approved)
        status = "✅ ONAYLANDI" if approved else "❌ REDDEDİLDİ"
        if not resolved:
            status = "⌛ Süresi dolmuş veya zaten yanıtlanmış"
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        await interaction.response.edit_message(
            content=f"{interaction.message.content}\n\n**Sonuç:** {status}",
            view=self,
        )

    @discord.ui.button(label="✅ Onayla", style=discord.ButtonStyle.success)
    async def approve_btn(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
        await self._resolve(interaction, True)

    @discord.ui.button(label="❌ Reddet", style=discord.ButtonStyle.danger)
    async def deny_btn(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
        await self._resolve(interaction, False)


class DiscordInterface:
    """Async Discord bot exposing Jarvis remotely."""

    def __init__(
        self,
        settings: Settings,
        agent: JarvisAgent,
        memory: MemoryStore,
        approval_manager: ApprovalManager,
        scheduler: TaskScheduler,
    ) -> None:
        self.settings = settings
        self.agent = agent
        self.memory = memory
        self.approval_manager = approval_manager
        self.scheduler = scheduler

        intents = discord.Intents.default()
        intents.message_content = True
        self.client = discord.Client(intents=intents)
        self._runner_task: asyncio.Task[None] | None = None
        self._setup_events()

    def _is_authorized(self, user_id: int) -> bool:
        allowed = self.settings.discord_allowed_user_ids
        if not allowed:
            return False
        return user_id in allowed

    def _setup_events(self) -> None:
        @self.client.event
        async def on_ready() -> None:
            logger.info("Discord Bot connected as %s", self.client.user)

        @self.client.event
        async def on_message(message: discord.Message) -> None:
            if message.author.bot:
                return

            is_dm = isinstance(message.channel, discord.DMChannel)
            is_mentioned = self.client.user is not None and self.client.user.mentioned_in(message)
            content = message.content.strip()

            # In servers, respond only when mentioned or prefixed with !
            if not is_dm and not is_mentioned and not content.startswith("!"):
                return

            if not self._is_authorized(message.author.id):
                await message.reply(
                    f"⛔ Yetkisiz erişim.\nDiscord User ID'niz: `{message.author.id}`\n"
                    f"Bu ID'yi `.env` dosyasındaki `DISCORD_ALLOWED_USER_IDS` alanına ekleyin."
                )
                return

            # Clean mention
            if self.client.user:
                content = content.replace(f"<@{self.client.user.id}>", "").replace(f"<@!{self.client.user.id}>", "").strip()

            # Built-in quick commands
            lower = content.lower()
            if lower in {"!help", "!start"}:
                mode = "Otonom" if self.settings.autonomous_mode else "Güvenli (Onaylı)"
                await message.reply(
                    f"👋 Merhaba, ben **J.A.R.V.I.S.** (`{self.settings.active_model}` | Mod: **{mode}**)\n"
                    f"Komutlar: `!status`, `!auto on|off`, `!tasks`, `!screenshot`, `!clear`\n"
                    f"Veya doğrudan mesaj / ses dosyası gönderin."
                )
                return

            if lower == "!status":
                res = await self.agent.registry.execute("get_system_status", {})
                if res.get("ok"):
                    await message.reply(
                        f"💻 **Sistem Durumu**\n"
                        f"• CPU: %{res['cpu_percent']}\n"
                        f"• RAM: {res['ram_used_gb']} / {res['ram_total_gb']} GB (%{res['ram_percent']})\n"
                        f"• Boş Disk (C:): {res['disk_free_gb']} GB"
                    )
                else:
                    await message.reply(f"Durum alınamadı: {res}")
                return

            if lower.startswith("!auto"):
                parts = lower.split()
                arg = parts[1] if len(parts) > 1 else ""
                if arg in {"on", "aç", "ac"}:
                    self.settings.autonomous_mode = True
                    await message.reply("⚡ Otonom onay modu **AÇILDI**.")
                elif arg in {"off", "kapat"}:
                    self.settings.autonomous_mode = False
                    await message.reply("🛡️ Güvenli mod **AÇILDI**.")
                else:
                    await message.reply(f"Kullanım: `!auto on` veya `!auto off`")
                return

            if lower == "!clear":
                removed = self.memory.clear_session(f"dc_{message.channel.id}")
                await message.reply(f"🧹 Sohbet geçmişi temizlendi ({removed} mesaj).")
                return

            if lower == "!tasks":
                tasks = self.memory.list_tasks()
                if not tasks:
                    await message.reply("📋 Kayıtlı otonom/zamanlanmış görev yok.")
                else:
                    lines = ["📋 **Görevler:**"] + [
                        f"• #{t['id']} [{t['status']}] {t['title']} ({t['schedule_type']}: {t['schedule_expr']})"
                        for t in tasks[:15]
                    ]
                    await message.reply("\n".join(lines))
                return

            if lower == "!screenshot":
                res = await self.agent.registry.execute("take_screenshot", {})
                img = res.get("image_path")
                if img and Path(img).exists():
                    await message.reply("📸 Anlık ekran görüntüsü:", file=discord.File(img))
                else:
                    await message.reply(f"Ekran görüntüsü alınamadı: {res}")
                return

            # Handle audio attachment transcription if present
            if not content and message.attachments:
                for att in message.attachments:
                    if att.content_type and att.content_type.startswith("audio"):
                        suffix = Path(att.filename).suffix or ".ogg"
                        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                            tmp_path = Path(tmp.name)
                        try:
                            await att.save(tmp_path)
                            content = await self.agent.llm.transcribe_audio(
                                tmp_path, mime_type=att.content_type.split(";")[0]
                            )
                            await message.reply(f"🎙️ *Algılanan komut:* {content}")
                        finally:
                            tmp_path.unlink(missing_ok=True)
                        break

            if not content:
                return

            await self._run_agent_for_message(message, content)

    async def _run_agent_for_message(self, message: discord.Message, text: str) -> None:
        async def approval_notifier(approval_id: str, tool_name: str, args: dict[str, Any], reason: str) -> None:
            pretty_args = json.dumps(args, ensure_ascii=False)[:400]
            view = _ApprovalView(self.approval_manager, approval_id, self.settings.discord_allowed_user_ids)
            await message.channel.send(
                content=(
                    f"⚠️ **Güvenlik Onayı Gerekli**\n"
                    f"• Araç: `{tool_name}`\n"
                    f"• Sebep: {reason}\n"
                    f"• Parametreler: `{pretty_args}`"
                ),
                view=view,
            )

        async with message.channel.typing():
            try:
                result = await self.agent.run(
                    user_input=text,
                    session_id=f"dc_{message.channel.id}",
                    approval_notifier=approval_notifier,
                    context_vars={"channel": "discord", "discord_channel_id": message.channel.id},
                )
                for chunk in _chunk_text(result.reply):
                    await message.reply(chunk)

                seen: set[Path] = set()
                files: list[discord.File] = []
                for p in result.attachments:
                    if p not in seen and p.exists():
                        seen.add(p)
                        files.append(discord.File(str(p)))
                if files:
                    await message.channel.send(files=files[:10])
            except Exception as exc:
                logger.exception("Discord agent error")
                await message.reply(f"❌ Hata oluştu: {exc}")

    async def send_notification(
        self,
        chat_id: int | None,
        text: str,
        attachments: list[Path],
        context: dict[str, Any] | None = None,
    ) -> None:
        """Proactive notification handler for TaskScheduler."""
        if not self.client.is_ready():
            return
        ctx = context or {}
        # Only route to Discord if target is discord or broadcast (no specific telegram chat_id)
        if ctx.get("channel") == "telegram":
            return

        target_channel_id = ctx.get("discord_channel_id") or self.settings.discord_default_channel_id
        channel: Any = None
        if target_channel_id:
            channel = self.client.get_channel(target_channel_id)
            if channel is None:
                try:
                    channel = await self.client.fetch_channel(target_channel_id)
                except Exception:
                    channel = None

        if channel is None and self.settings.discord_allowed_user_ids:
            try:
                user = await self.client.fetch_user(self.settings.discord_allowed_user_ids[0])
                channel = await user.create_dm()
            except Exception:
                return

        if channel is None:
            return

        for chunk in _chunk_text(text):
            await channel.send(chunk)

        files = [discord.File(str(p)) for p in attachments if p.exists()]
        if files:
            await channel.send(files=files[:10])

    async def start(self) -> None:
        if not self.settings.discord_bot_token:
            raise RuntimeError("DISCORD_BOT_TOKEN `.env` dosyasında tanımlı değil!")
        self.scheduler.add_notifier(self.send_notification)
        self._runner_task = asyncio.create_task(self.client.start(self.settings.discord_bot_token))
        logger.info("Discord Bot task started.")

    async def stop(self) -> None:
        if not self.client.is_closed():
            await self.client.close()
        if self._runner_task:
            self._runner_task.cancel()
