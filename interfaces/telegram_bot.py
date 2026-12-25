"""Telegram remote control interface with voice notes, attachments, and one-tap safety approval."""

from __future__ import annotations

import asyncio
import json
import logging
import tempfile
from pathlib import Path
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from config import Settings
from core.agent import JarvisAgent
from core.memory import MemoryStore
from core.safety import ApprovalManager
from scheduler.task_scheduler import TaskScheduler

logger = logging.getLogger(__name__)

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


def _chunk_text(text: str, max_len: int = 3900) -> list[str]:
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


class TelegramInterface:
    """Async Telegram bot exposing Jarvis remotely."""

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
        self.app: Application | None = None

    def _is_authorized(self, user_id: int | None) -> bool:
        if user_id is None:
            return False
        allowed = self.settings.telegram_allowed_user_ids
        if not allowed:
            return False
        return user_id in allowed

    async def _guard(self, update: Update) -> bool:
        user = update.effective_user
        if self._is_authorized(user.id if user else None):
            return True
        if update.effective_message:
            uid = user.id if user else "bilinmiyor"
            await update.effective_message.reply_text(
                f"⛔ Yetkisiz erişim.\n"
                f"Telegram User ID'niz: `{uid}`\n"
                f"Güvenlik için bu ID'yi `.env` dosyasındaki `TELEGRAM_ALLOWED_USER_IDS` alanına ekleyin.",
                parse_mode="Markdown",
            )
        return False

    async def send_notification(
        self,
        chat_id: int | None,
        text: str,
        attachments: list[Path],
        context: dict[str, Any] | None = None,
    ) -> None:
        """Used by TaskScheduler to proactively message the user."""
        if not self.app:
            return
        ctx = context or {}
        if ctx.get("channel") == "discord":
            return
        target_chat = chat_id or (
            self.settings.telegram_allowed_user_ids[0] if self.settings.telegram_allowed_user_ids else None
        )
        if not target_chat:
            logger.warning("No Telegram chat_id configured for background notification.")
            return

        for chunk in _chunk_text(text):
            await self.app.bot.send_message(chat_id=target_chat, text=chunk)

        for path in attachments:
            if not path.exists():
                continue
            with path.open("rb") as f:
                if path.suffix.lower() in _IMAGE_SUFFIXES:
                    await self.app.bot.send_photo(chat_id=target_chat, photo=f)
                else:
                    await self.app.bot.send_document(chat_id=target_chat, document=f)

    async def _cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        if not self._is_authorized(user.id if user else None):
            await self._guard(update)
            return
        mode = "Otonom (Onaysız)" if self.settings.autonomous_mode else "Güvenli (Kritik İşlemlerde Onaylı)"
        await update.effective_message.reply_text(
            f"👋 Merhaba! Ben **Jarvis**.\n"
            f"• Model: `{self.settings.active_model}` ({self.settings.llm_provider})\n"
            f"• Güvenlik Modu: **{mode}**\n\n"
            f"Bana yazılı veya sesli mesaj gönderebilirsin.\n"
            f"Komutlar: `/status`, `/auto on|off`, `/tasks`, `/screenshot`, `/clear`",
            parse_mode="Markdown",
        )

    async def _cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        res = await self.agent.registry.execute("get_system_status", {})
        if not res.get("ok"):
            await update.effective_message.reply_text(f"Durum alınamadı: {res}")
            return
        msg = (
            f"💻 **Sistem Durumu**\n"
            f"• CPU: %{res['cpu_percent']}\n"
            f"• RAM: {res['ram_used_gb']} / {res['ram_total_gb']} GB (%{res['ram_percent']})\n"
            f"• Boş Disk (C:): {res['disk_free_gb']} GB\n"
            f"• Otonom Mod: {'Açık' if self.settings.autonomous_mode else 'Kapalı'}"
        )
        await update.effective_message.reply_text(msg, parse_mode="Markdown")

    async def _cmd_auto(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        arg = (context.args[0].lower() if context.args else "").strip()
        if arg in {"on", "aç", "ac", "true"}:
            self.settings.autonomous_mode = True
            await update.effective_message.reply_text("⚡ Otonom onay modu **AÇILDI** (onay sorulmayacak).")
        elif arg in {"off", "kapat", "false"}:
            self.settings.autonomous_mode = False
            await update.effective_message.reply_text("🛡️ Güvenli mod **AÇILDI** (kritik işlemlerde onay istenecek).")
        else:
            state = "Açık" if self.settings.autonomous_mode else "Kapalı"
            await update.effective_message.reply_text(f"Kullanım: `/auto on` veya `/auto off` (Şu an: {state})", parse_mode="Markdown")

    async def _cmd_clear(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        chat_id = update.effective_chat.id
        removed = self.memory.clear_session(f"tg_{chat_id}")
        await update.effective_message.reply_text(f"🧹 Sohbet geçmişi temizlendi ({removed} mesaj). Uzun süreli tercihlerin korundu.")

    async def _cmd_tasks(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        tasks = self.memory.list_tasks()
        if not tasks:
            await update.effective_message.reply_text("📋 Kayıtlı otonom veya zamanlanmış görev yok.")
            return
        lines = ["📋 **Görevler:**"]
        for t in tasks[:15]:
            lines.append(f"• #{t['id']} [{t['status']}] {t['title']} ({t['schedule_type']}: {t['schedule_expr']})")
        await update.effective_message.reply_text("\n".join(lines), parse_mode="Markdown")

    async def _cmd_screenshot(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        res = await self.agent.registry.execute("take_screenshot", {})
        img_path = res.get("image_path")
        if img_path and Path(img_path).exists():
            with Path(img_path).open("rb") as f:
                await update.effective_message.reply_photo(photo=f, caption="📸 Anlık ekran görüntüsü")
        else:
            await update.effective_message.reply_text(f"Ekran görüntüsü alınamadı: {res}")

    async def _handle_approval_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not query:
            return
        if not self._is_authorized(query.from_user.id if query.from_user else None):
            await query.answer("Yetkisiz işlem.", show_alert=True)
            return

        await query.answer()
        data = query.data or ""
        if ":" not in data:
            return
        action, approval_id = data.split(":", 1)
        approved = action == "approve"
        resolved = self.approval_manager.resolve(approval_id, approved)
        status_txt = "✅ ONAYLANDI" if approved else "❌ REDDEDİLDİ"
        if not resolved:
            status_txt = "⌛ Süresi dolmuş veya zaten yanıtlanmış"
        try:
            await query.edit_message_text(f"{query.message.text}\n\nSonuç: **{status_txt}**", parse_mode="Markdown")
        except Exception:
            pass

    async def _run_agent_for_chat(self, update: Update, text: str) -> None:
        chat_id = update.effective_chat.id
        message = update.effective_message

        async def approval_notifier(approval_id: str, tool_name: str, args: dict[str, Any], reason: str) -> None:
            pretty_args = json.dumps(args, ensure_ascii=False)[:400]
            keyboard = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("✅ Onayla", callback_data=f"approve:{approval_id}"),
                        InlineKeyboardButton("❌ Reddet", callback_data=f"deny:{approval_id}"),
                    ]
                ]
            )
            await self.app.bot.send_message(  # type: ignore[union-attr]
                chat_id=chat_id,
                text=(
                    f"⚠️ **Güvenlik Onayı Gerekli**\n"
                    f"• Araç: `{tool_name}`\n"
                    f"• Sebep: {reason}\n"
                    f"• Parametreler: `{pretty_args}`"
                ),
                reply_markup=keyboard,
                parse_mode="Markdown",
            )

        await self.app.bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)  # type: ignore[union-attr]
        try:
            result = await self.agent.run(
                user_input=text,
                session_id=f"tg_{chat_id}",
                approval_notifier=approval_notifier,
                context_vars={"chat_id": chat_id},
            )
            for chunk in _chunk_text(result.reply):
                await message.reply_text(chunk)

            seen: set[Path] = set()
            for path in result.attachments:
                if path in seen or not path.exists():
                    continue
                seen.add(path)
                with path.open("rb") as f:
                    if path.suffix.lower() in _IMAGE_SUFFIXES:
                        await message.reply_photo(photo=f)
                    else:
                        await message.reply_document(document=f)
        except Exception as exc:
            logger.exception("Error while processing Telegram message")
            await message.reply_text(f"❌ Bir hata oluştu: {exc}")

    async def _on_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        text = (update.effective_message.text or "").strip()
        if not text:
            return
        await self._run_agent_for_chat(update, text)

    async def _on_voice(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        voice_obj = msg.voice or msg.audio
        if not voice_obj:
            return

        await self.app.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)  # type: ignore[union-attr]
        tg_file = await voice_obj.get_file()
        suffix = ".ogg" if msg.voice else ".mp3"
        mime = "audio/ogg" if msg.voice else "audio/mpeg"

        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp_path = Path(tmp.name)

        try:
            await tg_file.download_to_drive(custom_path=str(tmp_path))
            transcript = await self.agent.llm.transcribe_audio(tmp_path, mime_type=mime)
            if not transcript:
                await msg.reply_text("🎙️ Ses kaydında anlaşılır bir metin algılanamadı.")
                return
            await msg.reply_text(f"🎙️ *Algılanan komut:* {transcript}", parse_mode="Markdown")
            await self._run_agent_for_chat(update, transcript)
        except Exception as exc:
            logger.exception("Voice transcription error")
            await msg.reply_text(f"❌ Ses işlenemedi: {exc}")
        finally:
            tmp_path.unlink(missing_ok=True)

    async def start(self) -> None:
        if not self.settings.telegram_bot_token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN `.env` dosyasında tanımlı değil!")

        self.app = ApplicationBuilder().token(self.settings.telegram_bot_token).build()
        self.app.add_handler(CommandHandler("start", self._cmd_start))
        self.app.add_handler(CommandHandler("help", self._cmd_start))
        self.app.add_handler(CommandHandler("status", self._cmd_status))
        self.app.add_handler(CommandHandler("auto", self._cmd_auto))
        self.app.add_handler(CommandHandler("clear", self._cmd_clear))
        self.app.add_handler(CommandHandler("tasks", self._cmd_tasks))
        self.app.add_handler(CommandHandler("screenshot", self._cmd_screenshot))
        self.app.add_handler(CallbackQueryHandler(self._handle_approval_callback))
        self.app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, self._on_voice))
        self.app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self._on_text))

        self.scheduler.add_notifier(self.send_notification)

        await self.app.initialize()
        await self.app.start()
        await self.app.updater.start_polling(drop_pending_updates=True)
        logger.info("Telegram Bot polling started.")

    async def stop(self) -> None:
        if self.app:
            if self.app.updater and self.app.updater.running:
                await self.app.updater.stop()
            await self.app.stop()
            await self.app.shutdown()
