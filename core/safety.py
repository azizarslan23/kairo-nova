"""Safety classification and async user-confirmation gate for destructive actions."""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable


ApprovalNotifier = Callable[[str, str, dict[str, Any], str], Awaitable[None]]

# Commands/patterns considered destructive or system-altering
_DANGEROUS_COMMAND_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(del|erase|rmdir|rd|remove-item)\b", re.IGNORECASE), "Dosya veya klasör silme komutu"),
    (re.compile(r"\b(format|diskpart|bcdedit|cipher\s+/w)\b", re.IGNORECASE), "Disk / önyükleme kritik komutu"),
    (re.compile(r"\b(reg\s+(delete|add)|set-itemproperty.*hklm)\b", re.IGNORECASE), "Windows Kayıt Defteri değişikliği"),
    (re.compile(r"\b(shutdown|restart-computer|stop-computer)\b", re.IGNORECASE), "Bilgisayarı kapatma / yeniden başlatma"),
    (re.compile(r"\b(taskkill|stop-process|sc\s+delete|net\s+user)\b", re.IGNORECASE), "Süreç sonlandırma veya kullanıcı/servis değişikliği"),
    (re.compile(r"\bset-executionpolicy\b", re.IGNORECASE), "PowerShell yürütme ilkesi değişikliği"),
    (re.compile(r"rm\s+-rf", re.IGNORECASE), "Özyinelemeli silme komutu"),
]


@dataclass
class RiskDecision:
    requires_approval: bool
    reason: str = ""


def assess_tool_risk(tool_name: str, args: dict[str, Any]) -> RiskDecision:
    """Evaluate whether a tool invocation is irreversible or system-critical."""
    if tool_name == "delete_file":
        target = args.get("path", "")
        return RiskDecision(True, f"Dosya/klasör silinecek: {target}")

    if tool_name == "close_application":
        proc = args.get("process_name", "")
        return RiskDecision(True, f"Uygulama/süreç sonlandırılacak: {proc}")

    if tool_name == "window_control" and str(args.get("action", "")).lower() == "close":
        title = args.get("title_query", "")
        return RiskDecision(True, f"Pencere kapatılacak: {title}")

    if tool_name == "send_email":
        to = args.get("to", "")
        subject = args.get("subject", "")
        return RiskDecision(True, f"E-posta gönderilecek -> Alıcı: {to} | Konu: {subject}")

    if tool_name == "post_tweet":
        preview = str(args.get("text", ""))[:80]
        return RiskDecision(True, f"X (Twitter) gönderisi oluşturulacak: '{preview}'")

    if tool_name == "delete_calendar_event":
        return RiskDecision(True, f"Takvim toplantısı silinecek: #{args.get('event_id', '')}")

    if tool_name == "delete_twitter_automation":
        return RiskDecision(True, f"Twitter otomasyonu ve zamanlanmış görevleri silinecek: #{args.get('automation_id', '')}")

    if tool_name == "delete_learned_skill":
        return RiskDecision(True, f"Öğrenilmiş yetenek silinecek: #{args.get('skill_id', '')}")

    if tool_name == "delete_note":
        return RiskDecision(True, f"Not kalıcı olarak silinecek: #{args.get('note_id', '')}")

    if tool_name == "organize_folder" and not args.get("dry_run", True):
        return RiskDecision(True, f"Klasördeki dosyalar alt klasörlere taşınacak: {args.get('folder_path', '')}")

    if tool_name == "reset_paper_portfolio":
        return RiskDecision(True, f"Sanal portföy sıfırlanacak (Yeni bakiye: {args.get('initial_balance', 10000)} {args.get('currency', 'USD')})")

    if tool_name == "edit_file_block":
        target = args.get("path", "")
        old_preview = str(args.get("old_text", ""))[:80].replace("\n", "\\n")
        return RiskDecision(True, f"Dosya bloğu cerrahi olarak düzenlenecek: {target} ('{old_preview}')")

    if tool_name == "create_git_checkpoint":
        return RiskDecision(True, f"Git commit checkpoint oluşturulacak: {args.get('message', 'jarvis: checkpoint')}")

    if tool_name == "system_power_action":
        action = args.get("action", "")
        return RiskDecision(True, f"Sistem güç işlemi uygulanacak: {action}")

    if tool_name == "move_or_rename":
        src = str(args.get("src", ""))
        dst = str(args.get("dst", ""))
        # Flag moves touching Windows or Program Files directories
        critical_roots = ("c:\\windows", "c:\\program files")
        if any(p.lower().startswith(critical_roots) for p in (src, dst)):
            return RiskDecision(True, f"Sistem dizininde taşıma/yeniden adlandırma: {src} -> {dst}")

    if tool_name == "run_command":
        cmd = str(args.get("command", ""))
        for pattern, desc in _DANGEROUS_COMMAND_PATTERNS:
            if pattern.search(cmd):
                return RiskDecision(True, f"{desc}: `{cmd[:120]}`")

    return RiskDecision(False, "")


class ApprovalManager:
    """Manages pending interactive approvals (Telegram inline buttons or CLI prompt)."""

    def __init__(self, timeout_seconds: int = 120) -> None:
        self.timeout_seconds = timeout_seconds
        self._pending: dict[str, asyncio.Future[bool]] = {}

    async def request_approval(
        self,
        tool_name: str,
        args: dict[str, Any],
        reason: str,
        notifier: ApprovalNotifier | None,
    ) -> bool:
        """Ask the user for approval and wait until resolved or timed out."""
        if notifier is None:
            # Fail closed when no interactive channel is attached
            return False

        approval_id = uuid.uuid4().hex[:10]
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        self._pending[approval_id] = future

        try:
            await notifier(approval_id, tool_name, args, reason)
            return await asyncio.wait_for(future, timeout=self.timeout_seconds)
        except asyncio.TimeoutError:
            return False
        finally:
            self._pending.pop(approval_id, None)

    def resolve(self, approval_id: str, approved: bool) -> bool:
        """Resolve a pending approval request from Telegram callback or CLI."""
        future = self._pending.get(approval_id)
        if future is None or future.done():
            return False
        future.set_result(approved)
        return True
