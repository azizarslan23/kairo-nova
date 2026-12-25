"""System, terminal (PowerShell/CMD), file, window, clipboard, email, and memory tools for Windows 11."""

from __future__ import annotations

import os
import shutil
import smtplib
import subprocess
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import psutil

from config import Settings
from core.memory import MemoryStore
from tools.registry import ToolRegistry

_SKIP_SEARCH_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "appdata",
    "$recycle.bin",
    "windows",
}


def _truncate(text: str, limit: int = 8000) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [kısaltıldı, toplam {len(text)} karakter]"


def register_system_tools(registry: ToolRegistry, settings: Settings, memory: MemoryStore) -> None:
    """Register Windows system control, file, window, email, and memory tools."""

    def run_command(command: str, shell: str = "powershell", timeout: int | None = None) -> dict[str, Any]:
        effective_timeout = timeout or settings.command_timeout_seconds
        if shell.lower() == "cmd":
            args = ["cmd.exe", "/c", command]
        else:
            args = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command]

        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=effective_timeout,
            encoding="utf-8",
            errors="replace",
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": _truncate(proc.stdout.strip()),
            "stderr": _truncate(proc.stderr.strip()),
        }

    def search_files(query: str, root_dir: str = "~", max_results: int = 25) -> dict[str, Any]:
        root = Path(root_dir).expanduser()
        if not root.exists() or not root.is_dir():
            return {"ok": False, "error": f"Arama klasörü bulunamadı: {root}"}
        needle = query.strip().lower()
        matches: list[dict[str, Any]] = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_SEARCH_DIRS]
            for fname in filenames:
                if needle in fname.lower():
                    fpath = Path(dirpath) / fname
                    try:
                        size_kb = round(fpath.stat().st_size / 1024, 1)
                    except OSError:
                        size_kb = None
                    matches.append({"name": fname, "path": str(fpath), "size_kb": size_kb})
                    if len(matches) >= max_results:
                        return {"ok": True, "root": str(root), "matches": matches, "truncated": True}
        return {"ok": True, "root": str(root), "matches": matches, "truncated": False}

    def read_file(path: str, max_chars: int = 12000) -> dict[str, Any]:
        p = Path(path).expanduser()
        if not p.exists():
            return {"ok": False, "error": f"Dosya bulunamadı: {p}"}
        if p.is_dir():
            return {"ok": False, "error": f"Bu bir klasör, dosya değil: {p}"}
        content = p.read_text(encoding="utf-8", errors="replace")
        return {
            "ok": True,
            "path": str(p.resolve()),
            "content": _truncate(content, max_chars),
        }

    def write_file(path: str, content: str, append: bool = False) -> dict[str, Any]:
        p = Path(path).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        mode = "a" if append else "w"
        with p.open(mode, encoding="utf-8") as f:
            f.write(content)
        return {"ok": True, "path": str(p.resolve()), "bytes_written": len(content.encode("utf-8"))}

    def move_or_rename(src: str, dst: str) -> dict[str, Any]:
        src_p = Path(src).expanduser()
        dst_p = Path(dst).expanduser()
        if not src_p.exists():
            return {"ok": False, "error": f"Kaynak bulunamadı: {src_p}"}
        dst_p.parent.mkdir(parents=True, exist_ok=True)
        moved = shutil.move(str(src_p), str(dst_p))
        return {"ok": True, "moved_to": str(moved)}

    def delete_file(path: str) -> dict[str, Any]:
        p = Path(path).expanduser()
        if not p.exists():
            return {"ok": False, "error": f"Silinecek yol bulunamadı: {p}"}
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink()
        return {"ok": True, "deleted": str(p)}

    def list_directory(path: str = ".", pattern: str = "*", max_items: int = 100) -> dict[str, Any]:
        p = Path(path).expanduser()
        if not p.exists() or not p.is_dir():
            return {"ok": False, "error": f"Geçerli bir klasör değil: {p}"}
        items = []
        for entry in list(p.glob(pattern))[:max_items]:
            items.append(
                {
                    "name": entry.name,
                    "type": "dir" if entry.is_dir() else "file",
                    "size_bytes": entry.stat().st_size if entry.is_file() else None,
                }
            )
        return {"ok": True, "path": str(p.resolve()), "items": items, "count": len(items)}

    def open_application(target: str) -> dict[str, Any]:
        if os.name == "nt":
            os.startfile(target)  # type: ignore[attr-defined]
        else:
            subprocess.Popen([target], start_new_session=True)
        return {"ok": True, "opened": target}

    def close_application(process_name: str) -> dict[str, Any]:
        target = process_name.lower()
        target_exe = target + ".exe" if (not target.endswith(".exe") and os.name == "nt") else target
        killed = []
        for proc in psutil.process_iter(["pid", "name"]):
            pname = (proc.info.get("name") or "").lower()
            if pname in {target, target_exe}:
                proc.terminate()
                killed.append(proc.info["pid"])
        if not killed:
            return {"ok": False, "error": f"Çalışan süreç bulunamadı: {process_name}"}
        return {"ok": True, "terminated_pids": killed, "process_name": process_name}

    def window_control(action: str, title_query: str = "") -> dict[str, Any]:
        import pygetwindow as gw

        act = action.strip().lower()
        if act == "list":
            titles = [w.title for w in gw.getAllWindows() if w.title and w.title.strip()]
            return {"ok": True, "windows": titles[:40]}

        if not title_query.strip():
            return {"ok": False, "error": f"'{act}' işlemi için title_query belirtmelisin."}

        matches = [w for w in gw.getAllWindows() if title_query.lower() in (w.title or "").lower()]
        if not matches:
            return {"ok": False, "error": f"Eşleşen açık pencere bulunamadı: {title_query}"}

        win = matches[0]
        if act == "focus":
            if win.isMinimized:
                win.restore()
            try:
                win.activate()
            except Exception as exc:
                # Windows often raises PyGetWindowException: Error code 0 even on success.
                err_txt = str(exc)
                if "Error code from Windows: 0" not in err_txt and hasattr(win, "_hWnd"):
                    try:
                        import ctypes

                        hwnd = int(win._hWnd)
                        ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                        ctypes.windll.user32.SetForegroundWindow(hwnd)
                    except Exception:
                        return {"ok": False, "error": f"Pencere öne getirilemedi: {err_txt}"}
        elif act == "minimize":
            win.minimize()
        elif act == "maximize":
            win.maximize()
        elif act == "restore":
            win.restore()
        elif act == "close":
            win.close()
        else:
            return {"ok": False, "error": f"Bilinmeyen pencere eylemi: {action}"}

        return {"ok": True, "action": act, "window_title": win.title}

    def clipboard_get() -> dict[str, Any]:
        import pyperclip

        text = pyperclip.paste()
        return {"ok": True, "clipboard_text": _truncate(text or "", 6000)}

    def clipboard_set(text: str) -> dict[str, Any]:
        import pyperclip

        pyperclip.copy(text)
        return {"ok": True, "copied_chars": len(text)}

    def media_and_volume(action: str, steps: int = 2) -> dict[str, Any]:
        import pyautogui

        act = action.strip().lower()
        key_map = {
            "mute": "volumemute",
            "volume_up": "volumeup",
            "volume_down": "volumedown",
            "play_pause": "playpause",
            "next_track": "nexttrack",
            "prev_track": "prevtrack",
        }
        key = key_map.get(act)
        if not key:
            return {"ok": False, "error": f"Desteklenmeyen medya/ses eylemi: {action}"}

        repeat = max(1, min(steps, 25)) if act in {"volume_up", "volume_down"} else 1
        for _ in range(repeat):
            pyautogui.press(key)
        return {"ok": True, "action": act, "steps": repeat}

    def system_power_action(action: str) -> dict[str, Any]:
        act = action.strip().lower()
        if os.name != "nt":
            return {"ok": False, "error": "Güç kontrolü yalnızca Windows üzerinde desteklenir."}
        if act == "lock":
            subprocess.Popen(["rundll32.exe", "user32.dll,LockWorkStation"])
        elif act == "sleep":
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
        elif act == "restart":
            subprocess.Popen(["shutdown", "/r", "/t", "5"])
        elif act == "shutdown":
            subprocess.Popen(["shutdown", "/s", "/t", "5"])
        else:
            return {"ok": False, "error": f"Geçersiz güç eylemi: {action}"}
        return {"ok": True, "power_action": act}

    def send_email(to: str, subject: str, body: str, attachment_path: str = "") -> dict[str, Any]:
        if not settings.smtp_user or not settings.smtp_password:
            return {
                "ok": False,
                "error": "E-posta göndermek için `.env` dosyasında SMTP_USER ve SMTP_PASSWORD tanımlanmalıdır.",
            }

        msg = EmailMessage()
        msg["From"] = settings.smtp_user
        msg["To"] = to.strip()
        msg["Subject"] = subject.strip()
        msg.set_content(body)

        attached = None
        if attachment_path.strip():
            ap = Path(attachment_path).expanduser()
            if not ap.exists() or not ap.is_file():
                return {"ok": False, "error": f"Ek dosya bulunamadı: {ap}"}
            msg.add_attachment(
                ap.read_bytes(),
                maintype="application",
                subtype="octet-stream",
                filename=ap.name,
            )
            attached = str(ap)

        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as server:
            server.starttls()
            server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)

        return {"ok": True, "to": to, "subject": subject, "attachment": attached}

    def get_system_status() -> dict[str, Any]:
        cpu = psutil.cpu_percent(interval=0.05)
        vm = psutil.virtual_memory()
        disk = psutil.disk_usage("C:\\" if os.name == "nt" else "/")
        battery = psutil.sensors_battery()
        top_procs = sorted(
            (
                {
                    "name": p.info.get("name"),
                    "pid": p.info.get("pid"),
                    "ram_mb": round((p.info.get("memory_info").rss if p.info.get("memory_info") else 0) / 1048576, 1),
                }
                for p in psutil.process_iter(["pid", "name", "memory_info"])
            ),
            key=lambda x: x["ram_mb"],
            reverse=True,
        )[:8]

        return {
            "ok": True,
            "cpu_percent": cpu,
            "ram_total_gb": round(vm.total / (1024**3), 2),
            "ram_used_gb": round(vm.used / (1024**3), 2),
            "ram_percent": vm.percent,
            "disk_free_gb": round(disk.free / (1024**3), 2),
            "disk_percent": disk.percent,
            "battery_percent": battery.percent if battery else None,
            "power_plugged": battery.power_plugged if battery else None,
            "top_memory_processes": top_procs,
        }

    def save_memory_preference(key: str, value: str) -> dict[str, Any]:
        memory.set_preference(key, value)
        return {"ok": True, "saved": {key: value}}

    def delete_memory_preference(key: str) -> dict[str, Any]:
        deleted = memory.delete_preference(key)
        return {"ok": deleted, "deleted_key": key}

    def recall_past_conversations(query: str, limit: int = 10) -> dict[str, Any]:
        matches = memory.search_messages(query=query, limit=limit)
        return {"ok": True, "matches": matches}

    def set_autonomous_mode(enabled: bool) -> dict[str, Any]:
        settings.autonomous_mode = bool(enabled)
        return {
            "ok": True,
            "autonomous_mode": settings.autonomous_mode,
            "message": "Otonom onay modu açıldı." if enabled else "Güvenli onay modu açıldı.",
        }

    def send_file_to_user(path: str) -> dict[str, Any]:
        p = Path(path).expanduser()
        if not p.exists() or not p.is_file():
            return {"ok": False, "error": f"Gönderilecek dosya bulunamadı: {p}"}
        return {"ok": True, "send_file": str(p.resolve())}

    def optimize_ram_and_temp() -> dict[str, Any]:
        """Safely clear user temp files older than 24h and report RAM state."""
        import tempfile
        import time

        temp_dir = Path(tempfile.gettempdir())
        cutoff = time.time() - 86400
        deleted_count = 0
        freed_bytes = 0
        for item in temp_dir.iterdir():
            try:
                if item.stat().st_mtime < cutoff:
                    if item.is_file():
                        sz = item.stat().st_size
                        item.unlink()
                        freed_bytes += sz
                        deleted_count += 1
                    elif item.is_dir() and item.name.startswith(("tmp", "jarvis_")):
                        shutil.rmtree(item, ignore_errors=True)
                        deleted_count += 1
            except OSError:
                continue
        vm = psutil.virtual_memory()
        return {
            "ok": True,
            "temp_items_cleaned": deleted_count,
            "freed_mb": round(freed_bytes / 1048576, 2),
            "ram_used_gb": round(vm.used / (1024**3), 2),
            "ram_percent": vm.percent,
        }

    registry.register(
        name="run_command",
        description="Windows PowerShell veya CMD komutu çalıştırır. Script çalıştırma, sistem sorguları vb. için kullan.",
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Çalıştırılacak PowerShell veya CMD komutu"},
                "shell": {"type": "string", "enum": ["powershell", "cmd"], "default": "powershell"},
                "timeout": {"type": "integer", "description": "Zaman aşımı (saniye)", "default": 30},
            },
            "required": ["command"],
        },
        handler=run_command,
    )

    registry.register(
        name="search_files",
        description="Bilgisayarda dosya adına göre hızlı arama yapar (ör. Desktop, Documents veya tüm kullanıcı klasöründe).",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Aranacak dosya adı parçası (ör. 'fatura', '.pdf')"},
                "root_dir": {"type": "string", "default": "~", "description": "Başlangıç klasörü (ör. '~/Desktop', '~/Documents')"},
                "max_results": {"type": "integer", "default": 25},
            },
            "required": ["query"],
        },
        handler=search_files,
    )

    registry.register(
        name="read_file",
        description="Belirtilen metin dosyasının içeriğini okur.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Dosya yolu"},
                "max_chars": {"type": "integer", "default": 12000},
            },
            "required": ["path"],
        },
        handler=read_file,
    )

    registry.register(
        name="write_file",
        description="Bir dosyaya metin yazar veya sonuna ekler.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Hedef dosya yolu"},
                "content": {"type": "string", "description": "Yazılacak metin"},
                "append": {"type": "boolean", "default": False},
            },
            "required": ["path", "content"],
        },
        handler=write_file,
    )

    registry.register(
        name="move_or_rename",
        description="Dosya veya klasörü taşır ya da yeniden adlandırır.",
        parameters={
            "type": "object",
            "properties": {
                "src": {"type": "string", "description": "Kaynak yol"},
                "dst": {"type": "string", "description": "Hedef yol"},
            },
            "required": ["src", "dst"],
        },
        handler=move_or_rename,
    )

    registry.register(
        name="delete_file",
        description="Belirtilen dosya veya klasörü kalıcı olarak siler (onay gerektirir).",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Silinecek dosya veya klasör yolu"},
            },
            "required": ["path"],
        },
        handler=delete_file,
    )

    registry.register(
        name="list_directory",
        description="Klasördeki dosya ve alt klasörleri listeler.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "default": "."},
                "pattern": {"type": "string", "default": "*"},
                "max_items": {"type": "integer", "default": 100},
            },
        },
        handler=list_directory,
    )

    registry.register(
        name="open_application",
        description="Windows'ta bir uygulama, dosya veya URL açar (ör. 'notepad.exe', 'calc.exe', 'https://google.com').",
        parameters={
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Uygulama adı, dosya yolu veya URL"},
            },
            "required": ["target"],
        },
        handler=open_application,
    )

    registry.register(
        name="close_application",
        description="Çalışan bir uygulamayı/süreci sonlandırır (onay gerektirir).",
        parameters={
            "type": "object",
            "properties": {
                "process_name": {"type": "string", "description": "Süreç adı (ör. 'notepad.exe')"},
            },
            "required": ["process_name"],
        },
        handler=close_application,
    )

    registry.register(
        name="window_control",
        description="Açık Windows pencerelerini listeler, öne getirir, küçültür, büyütür veya kapatır.",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "focus", "minimize", "maximize", "restore", "close"]},
                "title_query": {"type": "string", "default": "", "description": "Pencere başlığında aranacak kelime"},
            },
            "required": ["action"],
        },
        handler=window_control,
    )

    registry.register(
        name="clipboard_get",
        description="Windows panosundaki (kopyalanmış) metni okur.",
        parameters={"type": "object", "properties": {}},
        handler=clipboard_get,
    )

    registry.register(
        name="clipboard_set",
        description="Verilen metni Windows panosuna (clipboard) kopyalar.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string"},
            },
            "required": ["text"],
        },
        handler=clipboard_set,
    )

    registry.register(
        name="media_and_volume",
        description="Sistem sesini veya medya oynatmayı kontrol eder.",
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["mute", "volume_up", "volume_down", "play_pause", "next_track", "prev_track"],
                },
                "steps": {"type": "integer", "default": 2, "description": "Ses aç/kıs adım sayısı"},
            },
            "required": ["action"],
        },
        handler=media_and_volume,
    )

    registry.register(
        name="system_power_action",
        description="Bilgisayarı kilitler, uyku moduna alır, yeniden başlatır veya kapatır (onay gerektirir).",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["lock", "sleep", "restart", "shutdown"]},
            },
            "required": ["action"],
        },
        handler=system_power_action,
    )

    registry.register(
        name="send_email",
        description="SMTP üzerinden e-posta (isteğe bağlı dosya ekli) gönderir (onay gerektirir).",
        parameters={
            "type": "object",
            "properties": {
                "to": {"type": "string", "description": "Alıcı e-posta adresi"},
                "subject": {"type": "string", "description": "E-posta konusu"},
                "body": {"type": "string", "description": "E-posta içeriği"},
                "attachment_path": {"type": "string", "default": "", "description": "Varsa eklenecek dosya yolu"},
            },
            "required": ["to", "subject", "body"],
        },
        handler=send_email,
    )

    registry.register(
        name="get_system_status",
        description="CPU, RAM, disk, pil durumu ve en çok RAM kullanan süreçleri döndürür.",
        parameters={"type": "object", "properties": {}},
        handler=get_system_status,
    )

    registry.register(
        name="save_memory_preference",
        description="Kullanıcı tercihini veya önemli bir bilgiyi uzun süreli SQLite hafızasına kaydeder.",
        parameters={
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "Tercih/bilgi anahtarı"},
                "value": {"type": "string", "description": "Kaydedilecek değer"},
            },
            "required": ["key", "value"],
        },
        handler=save_memory_preference,
    )

    registry.register(
        name="delete_memory_preference",
        description="Uzun süreli hafızadan bir tercih anahtarını siler.",
        parameters={
            "type": "object",
            "properties": {
                "key": {"type": "string"},
            },
            "required": ["key"],
        },
        handler=delete_memory_preference,
    )

    registry.register(
        name="recall_past_conversations",
        description="Geçmiş konuşma kayıtlarında anahtar kelime ile arama yapar.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 10},
            },
            "required": ["query"],
        },
        handler=recall_past_conversations,
    )

    registry.register(
        name="set_autonomous_mode",
        description="Otonom onay modunu açar (true) veya güvenli moda döner (false).",
        parameters={
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean"},
            },
            "required": ["enabled"],
        },
        handler=set_autonomous_mode,
    )

    registry.register(
        name="send_file_to_user",
        description="Bilgisayardaki bir dosyayı Telegram/Discord üzerinden kullanıcıya ek olarak gönderir.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Gönderilecek dosyanın tam yolu"},
            },
            "required": ["path"],
        },
        handler=send_file_to_user,
    )

    registry.register(
        name="optimize_ram_and_temp",
        description="Kullanıcı geçici (%TEMP%) dosyalarını güvenli şekilde temizler ve güncel RAM durumunu raporlar.",
        parameters={"type": "object", "properties": {}},
        handler=optimize_ram_and_temp,
    )
