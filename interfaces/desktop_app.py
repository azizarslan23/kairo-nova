"""Futuristic K.A.I.R.O. Control Center Desktop App & System Tray UI (Windows 11)."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from typing import Any

import customtkinter as ctk
import psutil
from PIL import Image

from config import Settings
from core.agent import AgentResult
from interfaces.discord_bot import DiscordInterface
from interfaces.studio_tab import CodeStudioTab
from interfaces.telegram_bot import TelegramInterface
from interfaces.voice_local import LocalVoiceInterface, play_hud_sfx, speak_text, stop_speaking
from main import _has_valid_token, build_jarvis

logger = logging.getLogger("jarvis.desktop")

# Modern Obsidian / Slate Theme (Linear / Cursor / Claude Desktop aesthetic)
BG_DARK = "#0b0d12"
BG_PANEL = "#10131a"
BG_CARD = "#161b25"
BG_INPUT = "#1c2330"
BG_USER_BUBBLE = "#1d2c46"
BORDER_SUBTLE = "#232b3a"
ACCENT = "#38bdf8"
ACCENT_SOFT = "#0ea5e9"
ACCENT_HOVER = "#0284c7"
TEXT_MAIN = "#edf2f7"
TEXT_MUTED = "#8b98ae"
SUCCESS = "#22c55e"
DANGER = "#ef4444"
WARNING = "#f59e0b"

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


def _update_env_file(env_path: Path, updates: dict[str, str]) -> None:
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    remaining = dict(updates)
    new_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key, _ = line.split("=", 1)
        k = key.strip()
        if k in remaining:
            new_lines.append(f"{k}={remaining.pop(k)}")
        else:
            new_lines.append(line)

    for k, v in remaining.items():
        new_lines.append(f"{k}={v}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def _startup_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Jarvis.lnk"


class ArcReactorWidget(tk.Canvas):
    """Minimalist glowing core indicator showing Jarvis live state."""

    STATE_COLORS = {
        "idle": ("#38bdf8", "#1e3a5f", "HAZIR"),
        "thinking": ("#818cf8", "#312e81", "DÜŞÜNÜYOR"),
        "listening": ("#34d399", "#065f46", "DİNLİYOR"),
        "speaking": ("#38bdf8", "#0ea5e9", "KONUŞUYOR"),
        "alert": ("#fbbf24", "#78350f", "ONAY BEKLİYOR"),
    }

    def __init__(self, master: Any, size: int = 88) -> None:
        super().__init__(master, width=size, height=size + 22, bg=BG_PANEL, highlightthickness=0)
        self.size = size
        self.state = "idle"
        self._angle = 0.0
        self._phase = 0.0
        self._running = True
        self._animate()

    def set_state(self, state: str) -> None:
        if state in self.STATE_COLORS:
            self.state = state

    def stop(self) -> None:
        self._running = False

    def _animate(self) -> None:
        if not self._running:
            return
        self.delete("all")
        primary, secondary, label = self.STATE_COLORS.get(self.state, self.STATE_COLORS["idle"])

        speed = {"idle": 1.6, "thinking": 7.5, "listening": 4.5, "speaking": 6.0, "alert": 5.0}.get(self.state, 2.0)
        self._angle = (self._angle + speed) % 360
        self._phase += 0.16

        cx = self.size / 2
        cy = self.size / 2
        r_out = self.size * 0.41
        r_mid = self.size * 0.30
        pulse = 1.0 + 0.06 * math.sin(self._phase * (1.8 if self.state != "idle" else 0.7))
        r_core = self.size * 0.13 * pulse

        self.create_oval(cx - r_out, cy - r_out, cx + r_out, cy + r_out, outline=secondary, width=1)
        for i in range(2):
            start = self._angle + i * 180
            self.create_arc(
                cx - r_out, cy - r_out, cx + r_out, cy + r_out,
                start=start, extent=75, style="arc", outline=primary, width=2,
            )
        self.create_oval(cx - r_mid, cy - r_mid, cx + r_mid, cy + r_mid, outline=secondary, width=1)

        if self.state == "speaking":
            bar_count, bar_w, gap = 5, 3, 3
            total_w = bar_count * bar_w + (bar_count - 1) * gap
            x0 = cx - total_w / 2
            for b in range(bar_count):
                h = 4 + 10 * abs(math.sin(self._phase * 1.5 + b * 0.85))
                bx = x0 + b * (bar_w + gap)
                self.create_rectangle(bx, cy - h, bx + bar_w, cy + h, fill=primary, outline="")
        else:
            self.create_oval(
                cx - r_core, cy - r_core, cx + r_core, cy + r_core,
                fill=primary if self.state != "idle" else "#102840",
                outline=primary,
                width=1.5,
            )

        self.create_text(
            cx, self.size + 11,
            text=label,
            fill=TEXT_MUTED if self.state == "idle" else primary,
            font=("Segoe UI", 8, "bold"),
        )
        self.after(55, self._animate)


class JarvisDesktopApp:
    """Futuristic CustomTkinter + System Tray Desktop Application for K.A.I.R.O."""

    def __init__(self) -> None:
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.settings = Settings()
        self.root = ctk.CTk()
        self.root.title("K.A.I.R.O. — Kişisel Yapay Zeka Kontrol Merkezi")
        self.root.geometry("1160x740")
        self.root.minsize(940, 620)
        self.root.configure(fg_color=BG_DARK)

        icon_ico = self.settings.base_dir / "assets" / "jarvis.ico"
        if icon_ico.exists():
            try:
                self.root.iconbitmap(str(icon_ico))
            except Exception:
                pass

        # Backend state
        self._loop: asyncio.AbstractEventLoop | None = None
        self._backend_thread: threading.Thread | None = None
        self._agent: Any = None
        self._memory: Any = None
        self._approval_manager: Any = None
        self._browser_manager: Any = None
        self._scheduler: Any = None
        self._telegram_bot: TelegramInterface | None = None
        self._discord_bot: DiscordInterface | None = None
        self._voice_iface: LocalVoiceInterface | None = None
        self._voice_task: asyncio.Task[None] | None = None

        self._tray_icon: Any = None
        self._is_quitting = False
        self._pending_approval_id: str | None = None
        self._active_agent_future: Any = None
        self._cmd_history: list[str] = []
        self._cmd_history_idx: int = -1
        self._speak_replies_var = ctk.BooleanVar(value=False)
        self._active_tab = "chat"
        self._image_refs: list[Any] = []

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._minimize_to_tray)

        self._start_backend()
        self._start_tray()
        self._schedule_stats_refresh()

    # =========================================================================
    # Main HUD Layout
    # =========================================================================
    def _build_ui(self) -> None:
        self.root.grid_columnconfigure(1, weight=1)
        self.root.grid_rowconfigure(1, weight=1)

        # --- Top Bar (Clean, airy, zero clipping) ---
        topbar = ctk.CTkFrame(
            self.root, fg_color=BG_PANEL, corner_radius=0, height=54,
            border_width=0,
        )
        topbar.grid(row=0, column=0, columnspan=2, sticky="ew")
        topbar.grid_columnconfigure(1, weight=1)

        # Hairline bottom divider under topbar
        ctk.CTkFrame(self.root, fg_color=BORDER_SUBTLE, height=1, corner_radius=0).grid(
            row=0, column=0, columnspan=2, sticky="sew"
        )

        title_frame = ctk.CTkFrame(topbar, fg_color="transparent")
        title_frame.grid(row=0, column=0, padx=18, pady=10, sticky="w")

        ctk.CTkLabel(
            title_frame,
            text="K.A.I.R.O.",
            font=ctk.CTkFont(family="Segoe UI", size=17, weight="bold"),
            text_color=TEXT_MAIN,
        ).pack(side="left")

        model_pill = ctk.CTkFrame(title_frame, fg_color=BG_INPUT, corner_radius=10, border_width=1, border_color=BORDER_SUBTLE)
        model_pill.pack(side="left", padx=(12, 0))
        self.model_badge = ctk.CTkLabel(
            model_pill,
            text=f"{self.settings.active_model}",
            font=ctk.CTkFont(size=11),
            text_color=TEXT_MUTED,
        )
        self.model_badge.pack(padx=10, pady=2)

        status_frame = ctk.CTkFrame(topbar, fg_color="transparent")
        status_frame.grid(row=0, column=1, padx=18, pady=10, sticky="e")

        stats_pill = ctk.CTkFrame(status_frame, fg_color=BG_INPUT, corner_radius=10, border_width=1, border_color=BORDER_SUBTLE)
        stats_pill.pack(side="left", padx=(0, 12))
        self.stats_label = ctk.CTkLabel(
            stats_pill,
            text="CPU --%  ·  RAM -- / -- GB",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=TEXT_MAIN,
        )
        self.stats_label.pack(padx=10, pady=3)

        self.speed_menu = ctk.CTkOptionMenu(
            status_frame,
            values=["⚡ Ultra Hızlı", "⚖️ Dengeli", "🧠 Derin"],
            width=124,
            height=28,
            corner_radius=8,
            fg_color=BG_INPUT,
            button_color=BG_CARD,
            button_hover_color=BORDER_SUBTLE,
            font=ctk.CTkFont(size=11),
            command=self._on_speed_change,
        )
        _speed_rev = {"minimal": "⚡ Ultra Hızlı", "low": "⚖️ Dengeli", "medium": "🧠 Derin", "high": "🧠 Derin"}
        self.speed_menu.set(_speed_rev.get(self.settings.reasoning_effort, "⚡ Ultra Hızlı"))
        self.speed_menu.pack(side="left", padx=(0, 12))

        self.auto_switch = ctk.CTkSwitch(
            status_frame,
            text="Otonom",
            width=96,
            switch_width=38,
            switch_height=20,
            progress_color=ACCENT,
            fg_color=BG_INPUT,
            font=ctk.CTkFont(size=12),
            text_color=TEXT_MAIN,
            command=self._on_toggle_auto,
        )
        if self.settings.autonomous_mode:
            self.auto_switch.select()
        self.auto_switch.pack(side="left")

        # --- Left Navigation Sidebar (Sleek Obsidian) ---
        sidebar = ctk.CTkFrame(self.root, fg_color=BG_PANEL, width=212, corner_radius=0)
        sidebar.grid(row=1, column=0, sticky="ns")
        sidebar.grid_rowconfigure(8, weight=1)

        self.reactor = ArcReactorWidget(sidebar, size=88)
        self.reactor.grid(row=0, column=0, padx=20, pady=(16, 12))

        self._nav_buttons: dict[str, ctk.CTkButton] = {}
        nav_items = [
            ("chat", "Sohbet"),
            ("studio", "Kod Stüdyosu"),
            ("hub", "Komuta Merkezi"),
            ("system", "Sistem & Kontrol"),
            ("tasks", "Görev & Otomasyon"),
            ("memory", "Hafıza"),
            ("settings", "Ayarlar"),
        ]
        for idx, (key, label) in enumerate(nav_items, start=1):
            btn = ctk.CTkButton(
                sidebar,
                text=f"  {label}",
                anchor="w",
                height=36,
                corner_radius=8,
                fg_color="transparent",
                hover_color=BG_INPUT,
                text_color=TEXT_MUTED,
                font=ctk.CTkFont(family="Segoe UI", size=13),
                command=lambda k=key: self._show_tab(k),
            )
            btn.grid(row=idx, column=0, padx=12, pady=2, sticky="ew")
            self._nav_buttons[key] = btn

        # Live service status footer card (keeps topbar completely unclipped!)
        svc_card = ctk.CTkFrame(sidebar, fg_color=BG_CARD, corner_radius=10, border_width=1, border_color=BORDER_SUBTLE)
        svc_card.grid(row=9, column=0, padx=12, pady=(8, 6), sticky="ew")
        self.channels_label = ctk.CTkLabel(
            svc_card,
            text="Sistemler başlatılıyor...",
            font=ctk.CTkFont(size=10),
            text_color=TEXT_MUTED,
            wraplength=176,
            justify="left",
            anchor="w",
        )
        self.channels_label.pack(fill="x", padx=10, pady=8)

        # Compact K.A.I.R.O. Live (Skydive-style) control bar
        live_card = ctk.CTkFrame(sidebar, fg_color=BG_CARD, corner_radius=10, border_width=1, border_color=BORDER_SUBTLE)
        live_card.grid(row=10, column=0, padx=12, pady=(2, 6), sticky="ew")
        self.live_speed_btn = ctk.CTkButton(
            live_card,
            text="⚡ Hız: Default (2 FPS)",
            height=26,
            corner_radius=6,
            fg_color=BG_INPUT,
            hover_color=BORDER_SUBTLE,
            text_color=TEXT_MAIN,
            font=ctk.CTkFont(size=11),
            command=self._toggle_live_speed,
        )
        self.live_speed_btn.pack(fill="x", padx=8, pady=(7, 3))
        self._buddy_enabled = False
        self._buddy_win: Any = None
        self._buddy_canvas: Any = None
        self._buddy_after_id: Any = None
        self._buddy_phase: float = 0.0
        self._buddy_x: float = 0.0
        self._buddy_y: float = 0.0
        self.buddy_btn = ctk.CTkButton(
            live_card,
            text="✨ İkon: Kapalı",
            height=24,
            corner_radius=6,
            fg_color=BG_INPUT,
            hover_color=BORDER_SUBTLE,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont(size=11),
            command=self._toggle_cursor_buddy,
        )
        self.buddy_btn.pack(fill="x", padx=8, pady=(0, 3))
        live_row = ctk.CTkFrame(live_card, fg_color="transparent")
        live_row.pack(fill="x", padx=8, pady=(0, 7))
        live_row.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkButton(
            live_row,
            text="Çizim Sil",
            height=24,
            corner_radius=6,
            fg_color=BG_INPUT,
            hover_color=BORDER_SUBTLE,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont(size=10),
            command=self._clear_live_overlay,
        ).grid(row=0, column=0, padx=(0, 2), sticky="ew")
        ctk.CTkButton(
            live_row,
            text="Durdur",
            height=24,
            corner_radius=6,
            fg_color="#3b1820",
            hover_color="#5c1f2d",
            text_color="#fca5a5",
            font=ctk.CTkFont(size=10),
            command=self._emergency_stop_live,
        ).grid(row=0, column=1, padx=(2, 0), sticky="ew")

        ctk.CTkCheckBox(
            sidebar,
            text="Sesli Yanıt",
            variable=self._speak_replies_var,
            fg_color=ACCENT,
            checkbox_width=18,
            checkbox_height=18,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont(size=12),
        ).grid(row=11, column=0, padx=14, pady=(2, 6), sticky="w")

        ctk.CTkButton(
            sidebar,
            text="K.A.I.R.O.'yu Kapat",
            height=32,
            corner_radius=8,
            fg_color="#2a1820",
            hover_color="#4a1d2b",
            text_color="#fca5a5",
            command=self.quit_app,
        ).grid(row=12, column=0, padx=12, pady=(0, 12), sticky="ew")

        # --- Main Content Area ---
        self.content_area = ctk.CTkFrame(self.root, fg_color=BG_DARK, corner_radius=0)
        self.content_area.grid(row=1, column=1, sticky="nsew", padx=14, pady=12)
        self.content_area.grid_rowconfigure(0, weight=1)
        self.content_area.grid_columnconfigure(0, weight=1)

        self._tabs: dict[str, ctk.CTkFrame] = {}
        self._build_chat_tab()
        self.studio = CodeStudioTab(
            self.content_area,
            initial_workspace=self.settings.base_dir,
            on_ask_jarvis=self._studio_ask_jarvis,
        )
        self._tabs["studio"] = self.studio.frame
        self._build_hub_tab()
        self._build_system_tab()
        self._build_tasks_tab()
        self._build_memory_tab()
        self._build_settings_tab()
        self._show_tab("chat")

    def _studio_ask_jarvis(self, prompt: str) -> None:
        self._show_tab("chat")
        self._submit_prompt(prompt)

    def _show_tab(self, name: str) -> None:
        self._active_tab = name
        for k, frame in self._tabs.items():
            if k == name:
                frame.grid(row=0, column=0, sticky="nsew")
                self._nav_buttons[k].configure(fg_color=BG_INPUT, text_color=TEXT_MAIN)
            else:
                frame.grid_forget()
                self._nav_buttons[k].configure(fg_color="transparent", text_color=TEXT_MUTED)

        if name == "studio" and hasattr(self, "studio"):
            self.studio.refresh_diff()
        elif name == "hub":
            self._refresh_hub()
        elif name == "tasks":
            self._refresh_tasks()
        elif name == "memory":
            self._refresh_memory()
        elif name == "system":
            self._refresh_system_dashboard()

    # =========================================================================
    # Tab 1: Chat HUD + Tool Activity + Quick Chips
    # =========================================================================
    def _build_chat_tab(self) -> None:
        tab = ctk.CTkFrame(self.content_area, fg_color="transparent")
        tab.grid_rowconfigure(1, weight=1)
        tab.grid_columnconfigure(0, weight=1)
        self._tabs["chat"] = tab

        # Live Tool Activity Strip
        activity_bar = ctk.CTkFrame(
            tab,
            fg_color=BG_CARD,
            border_width=1,
            border_color=BORDER_SUBTLE,
            corner_radius=10,
            height=36,
        )
        activity_bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        activity_bar.grid_columnconfigure(0, weight=1)
        self.activity_label = ctk.CTkLabel(
            activity_bar,
            text="Hazır — Tüm sistemler beklemede.",
            anchor="w",
            font=ctk.CTkFont(size=12),
            text_color=TEXT_MUTED,
        )
        self.activity_label.grid(row=0, column=0, padx=14, pady=6, sticky="ew")
        ctk.CTkButton(
            activity_bar,
            text="Dışa Aktar",
            width=80,
            height=24,
            corner_radius=6,
            fg_color="transparent",
            hover_color=BG_INPUT,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont(size=11),
            command=self._export_chat_markdown,
        ).grid(row=0, column=1, padx=(4, 2), pady=5)
        ctk.CTkButton(
            activity_bar,
            text="Sohbeti Temizle",
            width=104,
            height=24,
            corner_radius=6,
            fg_color="transparent",
            hover_color=BG_INPUT,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont(size=11),
            command=self._clear_chat_ui,
        ).grid(row=0, column=2, padx=(2, 8), pady=5)

        # Styled Chat Feed
        self.chat_scroll = ctk.CTkScrollableFrame(
            tab,
            fg_color=BG_PANEL,
            border_width=1,
            border_color=BORDER_SUBTLE,
            corner_radius=12,
        )
        self.chat_scroll.grid(row=1, column=0, sticky="nsew", pady=(0, 8))
        self.chat_scroll.grid_columnconfigure(0, weight=1)

        # Dynamic Approval Banner (Row 2, hidden until needed)
        self.approval_banner = ctk.CTkFrame(tab, fg_color="#2c1d11", border_color=WARNING, border_width=1, corner_radius=10)
        self.approval_banner.grid_columnconfigure(0, weight=1)
        self.approval_text = ctk.CTkLabel(
            self.approval_banner,
            text="",
            justify="left",
            wraplength=560,
            text_color="#fde68a",
            font=ctk.CTkFont(size=13),
        )
        self.approval_text.grid(row=0, column=0, padx=12, pady=10, sticky="w")
        btn_row = ctk.CTkFrame(self.approval_banner, fg_color="transparent")
        btn_row.grid(row=0, column=1, padx=10, pady=8)
        ctk.CTkButton(
            btn_row, text="✅ Onayla", width=95, fg_color=SUCCESS, hover_color="#16a34a",
            command=lambda: self._resolve_ui_approval(True),
        ).pack(side="left", padx=4)
        ctk.CTkButton(
            btn_row, text="❌ Reddet", width=95, fg_color=DANGER, hover_color="#dc2626",
            command=lambda: self._resolve_ui_approval(False),
        ).pack(side="left", padx=4)

        # Quick Action Chips (Row 3) — Sleek single-row bar
        chips_bar = ctk.CTkFrame(tab, fg_color="transparent")
        chips_bar.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        quick_items = [
            ("Brifing", "günlük brifing"),
            ("Hava", "hava durumu"),
            ("Piyasalar", "döviz kurları"),
            ("Toplantılar", "toplantılarım"),
            ("Otomasyonlar", "twitter otomasyonları"),
            ("Portföy", "Sanal portföyümü göster."),
            ("Teşhis", "sistem teşhisi"),
        ]
        for label, prompt in quick_items:
            ctk.CTkButton(
                chips_bar,
                text=label,
                height=26,
                width=0,
                corner_radius=13,
                fg_color=BG_CARD,
                hover_color=BG_INPUT,
                border_width=1,
                border_color=BORDER_SUBTLE,
                text_color=TEXT_MUTED,
                font=ctk.CTkFont(size=11),
                command=lambda p=prompt: self._submit_prompt(p),
            ).pack(side="left", padx=(0, 6))

        # Input Row (Row 4) — Refined Composer
        input_bar = ctk.CTkFrame(
            tab,
            fg_color=BG_PANEL,
            border_width=1,
            border_color=BORDER_SUBTLE,
            corner_radius=12,
        )
        input_bar.grid(row=4, column=0, sticky="ew")
        input_bar.grid_columnconfigure(0, weight=1)

        self.msg_entry = ctk.CTkEntry(
            input_bar,
            placeholder_text="K.A.I.R.O.'ya bir görev veya soru yaz... (↑/↓ komut geçmişi)",
            height=40,
            fg_color="transparent",
            border_width=0,
            text_color=TEXT_MAIN,
            placeholder_text_color=TEXT_MUTED,
            font=ctk.CTkFont(size=13),
        )
        self.msg_entry.grid(row=0, column=0, padx=(14, 8), pady=8, sticky="ew")
        self.msg_entry.bind("<Return>", lambda _e: self._on_send_message())
        self.msg_entry.bind("<Up>", self._on_history_up)
        self.msg_entry.bind("<Down>", self._on_history_down)

        self.voice_btn = ctk.CTkButton(
            input_bar,
            text="Konuş",
            width=74,
            height=34,
            corner_radius=8,
            fg_color=BG_INPUT,
            hover_color="#253044",
            border_width=1,
            border_color=BORDER_SUBTLE,
            text_color=TEXT_MAIN,
            font=ctk.CTkFont(size=12),
            command=self._on_voice_button,
        )
        self.voice_btn.grid(row=0, column=1, padx=(0, 6), pady=8)

        ctk.CTkButton(
            input_bar,
            text="Ekran",
            width=66,
            height=34,
            corner_radius=8,
            fg_color=BG_INPUT,
            hover_color="#253044",
            border_width=1,
            border_color=BORDER_SUBTLE,
            text_color=TEXT_MAIN,
            font=ctk.CTkFont(size=12),
            command=self._on_quick_screenshot,
        ).grid(row=0, column=2, padx=(0, 6), pady=8)

        self.stop_btn = ctk.CTkButton(
            input_bar,
            text="Durdur",
            width=64,
            height=34,
            corner_radius=8,
            fg_color="#2d1920",
            hover_color=DANGER,
            border_width=1,
            border_color="#4c2330",
            text_color="#fca5a5",
            font=ctk.CTkFont(size=12),
            command=self._on_stop_active,
        )
        self.stop_btn.grid(row=0, column=3, padx=(0, 6), pady=8)

        self.send_btn = ctk.CTkButton(
            input_bar,
            text="Gönder",
            width=84,
            height=34,
            corner_radius=8,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            text_color="#061320",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._on_send_message,
        )
        self.send_btn.grid(row=0, column=4, padx=(0, 10), pady=8)

        self._append_chat(
            "K.A.I.R.O.",
            "Tüm sistemler çevrimiçi, Efendim. Robotik ses modülü, Telegram/Discord köprüleri ve otonom görev motoru hazır.",
        )

    def _clear_chat_ui(self) -> None:
        for w in self.chat_scroll.winfo_children():
            w.destroy()
        self._image_refs.clear()
        if self._memory:
            self._memory.clear_session("desktop_ui")
        self._append_chat("Sistem", "Sohbet geçmişi temizlendi. Uzun süreli hafızadaki tercihleriniz korundu.")

    def _append_chat(
        self,
        sender: str,
        text: str,
        attachments: list[Path] | None = None,
        meta: str = "",
    ) -> None:
        ts = datetime.now().strftime("%H:%M")
        is_user = sender == "Sen"
        is_jarvis = sender == "K.A.I.R.O."

        outer = ctk.CTkFrame(self.chat_scroll, fg_color="transparent")
        outer.pack(fill="x", padx=10, pady=6)

        card_bg = BG_USER_BUBBLE if is_user else (BG_CARD if is_jarvis else "#121722")
        border_col = BORDER_SUBTLE if is_jarvis else ("#2b4368" if is_user else BORDER_SUBTLE)

        card = ctk.CTkFrame(
            outer,
            fg_color=card_bg,
            border_width=1,
            border_color=border_col,
            corner_radius=12,
        )
        card.pack(anchor="e" if is_user else "w", padx=4, pady=2, fill="x" if is_jarvis else None)

        hdr = ctk.CTkFrame(card, fg_color="transparent")
        hdr.pack(fill="x", padx=14, pady=(10, 4))
        meta_suffix = f"  •  {meta}" if meta else ""
        ctk.CTkLabel(
            hdr,
            text=f"{sender}  •  {ts}{meta_suffix}",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=ACCENT if is_jarvis else TEXT_MUTED,
        ).pack(side="left")

        if is_jarvis:
            ctk.CTkButton(
                hdr,
                text="Dinle",
                width=52,
                height=22,
                corner_radius=6,
                fg_color="transparent",
                hover_color=BG_INPUT,
                text_color=TEXT_MUTED,
                font=ctk.CTkFont(size=11),
                command=lambda t=text: self._replay_voice(t),
            ).pack(side="right", padx=(4, 0))
            ctk.CTkButton(
                hdr,
                text="Kopyala",
                width=60,
                height=22,
                corner_radius=6,
                fg_color="transparent",
                hover_color=BG_INPUT,
                text_color=TEXT_MUTED,
                font=ctk.CTkFont(size=11),
                command=lambda t=text: self._copy_text_to_clipboard(t),
            ).pack(side="right")

        # Render plain prose and fenced ```lang ... ``` code blocks cleanly (Claude Code-style)
        import re as _re

        parts = _re.split(r"```([a-zA-Z0-9_+-]*)\n(.*?)```", text, flags=_re.DOTALL)
        if len(parts) == 1:
            ctk.CTkLabel(
                card,
                text=text,
                justify="left",
                wraplength=680,
                anchor="w",
                text_color=TEXT_MAIN,
                font=ctk.CTkFont(size=13),
            ).pack(fill="x", padx=12, pady=(2, 10))
        else:
            idx = 0
            while idx < len(parts):
                prose = parts[idx].strip()
                if prose:
                    ctk.CTkLabel(
                        card,
                        text=prose,
                        justify="left",
                        wraplength=680,
                        anchor="w",
                        text_color=TEXT_MAIN,
                        font=ctk.CTkFont(size=13),
                    ).pack(fill="x", padx=12, pady=(2, 6))
                if idx + 2 < len(parts):
                    lang = (parts[idx + 1] or "code").strip()
                    code_body = parts[idx + 2].rstrip("\n")
                    code_card = ctk.CTkFrame(card, fg_color="#060a14", corner_radius=8, border_width=1, border_color="#233457")
                    code_card.pack(fill="x", padx=12, pady=(2, 8))
                    c_hdr = ctk.CTkFrame(code_card, fg_color="#0e1628", corner_radius=0, height=26)
                    c_hdr.pack(fill="x")
                    ctk.CTkLabel(c_hdr, text=lang, font=ctk.CTkFont(size=11, weight="bold"), text_color=ACCENT).pack(side="left", padx=10, pady=2)
                    ctk.CTkButton(
                        c_hdr,
                        text="📋 Kodu Kopyala",
                        width=102,
                        height=20,
                        fg_color=BG_INPUT,
                        hover_color="#273a63",
                        font=ctk.CTkFont(size=10),
                        command=lambda c=code_body: self._copy_text_to_clipboard(c),
                    ).pack(side="right", padx=6, pady=3)
                    line_count = min(max(code_body.count("\n") + 1, 2), 18)
                    code_box = tk.Text(
                        code_card,
                        height=line_count,
                        bg="#060a14",
                        fg="#dce7f5",
                        font=("Consolas", 10),
                        relief="flat",
                        padx=10,
                        pady=6,
                        wrap="none",
                        highlightthickness=0,
                    )
                    code_box.insert("1.0", code_body)
                    code_box.configure(state="disabled")
                    code_box.pack(fill="x")
                idx += 3

        # Inline screenshot thumbnails & file chips
        if attachments:
            seen: set[Path] = set()
            for p in attachments:
                if p in seen or not p.exists():
                    continue
                seen.add(p)
                if p.suffix.lower() in _IMAGE_SUFFIXES:
                    try:
                        pil_img = Image.open(p)
                        pil_img.thumbnail((360, 220))
                        ctk_img = ctk.CTkImage(pil_img, size=pil_img.size)
                        self._image_refs.append(ctk_img)
                        btn = ctk.CTkButton(
                            card,
                            image=ctk_img,
                            text="",
                            fg_color="transparent",
                            hover_color=BG_INPUT,
                            command=lambda path=str(p): os.startfile(path),  # type: ignore[attr-defined]
                        )
                        btn.pack(anchor="w", padx=12, pady=(0, 8))
                    except Exception:
                        pass
                else:
                    ctk.CTkButton(
                        card,
                        text=f"📎 {p.name}",
                        height=26,
                        fg_color=BG_INPUT,
                        command=lambda path=str(p): os.startfile(path),  # type: ignore[attr-defined]
                    ).pack(anchor="w", padx=12, pady=(0, 8))

        self.root.after(40, lambda: self.chat_scroll._parent_canvas.yview_moveto(1.0))

    def _replay_voice(self, text: str) -> None:
        if not self._loop:
            return

        async def _say() -> None:
            await speak_text(
                text,
                voice=self.settings.tts_voice,
                fx_preset=self.settings.voice_fx_preset,
                on_speaking=lambda sp: self.root.after(
                    0, lambda: self.reactor.set_state("speaking" if sp else "idle")
                ),
            )

        asyncio.run_coroutine_threadsafe(_say(), self._loop)

    def _copy_text_to_clipboard(self, text: str) -> None:
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.activity_label.configure(text="📋 Yanıt panoya kopyalandı.")
        except Exception as exc:
            logger.debug("Pano kopyalama hatası: %s", exc)

    def _export_chat_markdown(self) -> None:
        if not self._memory:
            self.activity_label.configure(text="⚠️ Hafıza henüz hazır değil.")
            return
        history = self._memory.get_recent_messages("desktop_ui", limit=100)
        if not history:
            self.activity_label.configure(text="⚠️ Dışa aktarılacak sohbet kaydı yok.")
            return
        out_dir = Path.home() / "Desktop"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"Jarvis_Sohbet_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
        lines = [f"# K.A.I.R.O. Sohbet Raporu ({datetime.now().strftime('%d.%m.%Y %H:%M')})", ""]
        for m in history:
            role = "Sen" if m.get("role") == "user" else "K.A.I.R.O."
            lines.append(f"## {role}\n{m.get('content', '').strip()}\n")
        out_file.write_text("\n".join(lines), encoding="utf-8")
        self.activity_label.configure(text=f"💾 Sohbet kaydedildi: {out_file.name}")

    # =========================================================================
    # Tab 1.5: Command Center Hub (All Iron Man K.A.I.R.O. Modules)
    # =========================================================================
    def _build_hub_tab(self) -> None:
        tab = ctk.CTkScrollableFrame(self.content_area, fg_color="transparent")
        tab.grid_columnconfigure((0, 1), weight=1)
        self._tabs["hub"] = tab

        hdr = ctk.CTkFrame(tab, fg_color=BG_CARD, corner_radius=12)
        hdr.grid(row=0, column=0, columnspan=2, sticky="ew", padx=4, pady=(0, 10))
        ctk.CTkLabel(
            hdr,
            text="🎯  K.A.I.R.O. Komuta Merkezi",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=ACCENT,
        ).pack(side="left", padx=14, pady=12)
        ctk.CTkButton(
            hdr,
            text="🔄 Yenile",
            width=90,
            height=30,
            fg_color=BG_INPUT,
            command=self._refresh_hub,
        ).pack(side="right", padx=12, pady=10)

        # Card 1: YouTube Learning & Skills
        yt_card = ctk.CTkFrame(tab, fg_color=BG_PANEL, corner_radius=12, border_width=1, border_color="#233457")
        yt_card.grid(row=1, column=0, sticky="nsew", padx=(4, 6), pady=6)
        ctk.CTkLabel(yt_card, text="🎓  YouTube'dan Öğren & Yetenekler", font=ctk.CTkFont(size=14, weight="bold"), text_color=ACCENT).pack(anchor="w", padx=14, pady=(12, 4))
        self.hub_yt_url = ctk.CTkEntry(yt_card, placeholder_text="YouTube linki veya video ID yapıştır...", fg_color=BG_INPUT, border_width=0)
        self.hub_yt_url.pack(fill="x", padx=14, pady=4)
        self.hub_yt_goal = ctk.CTkEntry(yt_card, placeholder_text="Ne öğrenip uygulasın? (opsiyonel)", fg_color=BG_INPUT, border_width=0)
        self.hub_yt_goal.pack(fill="x", padx=14, pady=4)
        ctk.CTkButton(
            yt_card,
            text="▶ Videodan Öğren & Kaydet",
            height=32,
            fg_color=ACCENT,
            text_color="#051324",
            command=self._hub_learn_youtube,
        ).pack(fill="x", padx=14, pady=(6, 6))
        self.hub_skills_label = ctk.CTkLabel(yt_card, text="Kayıtlı yetenek: --", justify="left", anchor="w", text_color=TEXT_MUTED, font=ctk.CTkFont(size=12))
        self.hub_skills_label.pack(fill="x", padx=14, pady=(2, 12))

        # Card 2: Research & PDF Report
        pdf_card = ctk.CTkFrame(tab, fg_color=BG_PANEL, corner_radius=12, border_width=1, border_color="#233457")
        pdf_card.grid(row=1, column=1, sticky="nsew", padx=(6, 4), pady=6)
        ctk.CTkLabel(pdf_card, text="📄  Araştır & PDF Rapor Üret", font=ctk.CTkFont(size=14, weight="bold"), text_color=ACCENT).pack(anchor="w", padx=14, pady=(12, 4))
        self.hub_pdf_topic = ctk.CTkEntry(pdf_card, placeholder_text="Araştırılacak konu (ör. Yapay zeka trendleri)", fg_color=BG_INPUT, border_width=0)
        self.hub_pdf_topic.pack(fill="x", padx=14, pady=4)
        self.hub_pdf_path = ctk.CTkEntry(pdf_card, placeholder_text="Kayıt klasörü (boş = Masaüstü)", fg_color=BG_INPUT, border_width=0)
        self.hub_pdf_path.pack(fill="x", padx=14, pady=4)
        ctk.CTkButton(
            pdf_card,
            text="📑 Araştır ve PDF Kaydet",
            height=32,
            fg_color="#2563eb",
            command=self._hub_research_pdf,
        ).pack(fill="x", padx=14, pady=(6, 12))

        # Card 3: Calendar / Quick Meeting
        cal_card = ctk.CTkFrame(tab, fg_color=BG_PANEL, corner_radius=12, border_width=1, border_color="#233457")
        cal_card.grid(row=2, column=0, sticky="nsew", padx=(4, 6), pady=6)
        ctk.CTkLabel(cal_card, text="📅  Takvim & Toplantı", font=ctk.CTkFont(size=14, weight="bold"), text_color=ACCENT).pack(anchor="w", padx=14, pady=(12, 4))
        self.hub_mtg_title = ctk.CTkEntry(cal_card, placeholder_text="Toplantı başlığı", fg_color=BG_INPUT, border_width=0)
        self.hub_mtg_title.pack(fill="x", padx=14, pady=4)
        self.hub_mtg_time = ctk.CTkEntry(cal_card, placeholder_text="Tarih ve saat (ör. 2026-12-20 14:30)", fg_color=BG_INPUT, border_width=0)
        self.hub_mtg_time.pack(fill="x", padx=14, pady=4)
        ctk.CTkButton(
            cal_card,
            text="➕ Toplantı Ekle (.ics + Hatırlatıcı)",
            height=32,
            fg_color="#0f766e",
            command=self._hub_create_meeting,
        ).pack(fill="x", padx=14, pady=(6, 6))
        self.hub_events_label = ctk.CTkLabel(cal_card, text="Yaklaşan toplantı: --", justify="left", anchor="w", text_color=TEXT_MUTED, font=ctk.CTkFont(size=12))
        self.hub_events_label.pack(fill="x", padx=14, pady=(2, 12))

        # Card 4: Twitter / X Automation
        tw_card = ctk.CTkFrame(tab, fg_color=BG_PANEL, corner_radius=12, border_width=1, border_color="#233457")
        tw_card.grid(row=2, column=1, sticky="nsew", padx=(6, 4), pady=6)
        ctk.CTkLabel(tw_card, text="🐦  X (Twitter) Günlük Otomasyon", font=ctk.CTkFont(size=14, weight="bold"), text_color=ACCENT).pack(anchor="w", padx=14, pady=(12, 4))
        self.hub_tw_topic = ctk.CTkEntry(tw_card, placeholder_text="Otomasyon konusu (ör. Teknoloji ve AI)", fg_color=BG_INPUT, border_width=0)
        self.hub_tw_topic.pack(fill="x", padx=14, pady=4)
        self.hub_tw_count = ctk.CTkEntry(tw_card, placeholder_text="Günlük tweet sayısı (ör. 3)", fg_color=BG_INPUT, border_width=0)
        self.hub_tw_count.pack(fill="x", padx=14, pady=4)
        ctk.CTkButton(
            tw_card,
            text="⚡ Günlük Tweet Otomasyonu Kur",
            height=32,
            fg_color="#1d4ed8",
            command=self._hub_create_twitter_auto,
        ).pack(fill="x", padx=14, pady=(6, 6))
        self.hub_tw_label = ctk.CTkLabel(tw_card, text="Aktif otomasyon: --", justify="left", anchor="w", text_color=TEXT_MUTED, font=ctk.CTkFont(size=12))
        self.hub_tw_label.pack(fill="x", padx=14, pady=(2, 12))

        # Card 5: Paper Trading Portfolio & Stock Quote
        tr_card = ctk.CTkFrame(tab, fg_color=BG_PANEL, corner_radius=12, border_width=1, border_color="#233457")
        tr_card.grid(row=3, column=0, sticky="nsew", padx=(4, 6), pady=6)
        ctk.CTkLabel(tr_card, text="📈  Sanal Portföy (Paper Trading)", font=ctk.CTkFont(size=14, weight="bold"), text_color=ACCENT).pack(anchor="w", padx=14, pady=(12, 4))
        self.hub_ticker = ctk.CTkEntry(tr_card, placeholder_text="Hisse sembolü (ör. AAPL, NVDA, THYAO.IS)", fg_color=BG_INPUT, border_width=0)
        self.hub_ticker.pack(fill="x", padx=14, pady=4)
        tr_btns = ctk.CTkFrame(tr_card, fg_color="transparent")
        tr_btns.pack(fill="x", padx=14, pady=(6, 6))
        ctk.CTkButton(tr_btns, text="🔍 Analiz Et", height=30, fg_color=BG_INPUT, command=self._hub_check_stock).pack(side="left", expand=True, fill="x", padx=(0, 4))
        ctk.CTkButton(tr_btns, text="💼 Portföyü Aç", height=30, fg_color=BG_INPUT, command=lambda: self._hub_go_chat("Sanal portföyümü göster.")).pack(side="left", expand=True, fill="x", padx=(4, 0))
        self.hub_trade_label = ctk.CTkLabel(tr_card, text="Nakit bakiye: --", justify="left", anchor="w", text_color=TEXT_MUTED, font=ctk.CTkFont(size=12))
        self.hub_trade_label.pack(fill="x", padx=14, pady=(2, 12))

        # Card 6: Activity Tracker & Quick Stark Actions
        act_card = ctk.CTkFrame(tab, fg_color=BG_PANEL, corner_radius=12, border_width=1, border_color="#233457")
        act_card.grid(row=3, column=1, sticky="nsew", padx=(6, 4), pady=6)
        ctk.CTkLabel(act_card, text="👁️  Arka Plan Aktivite & Araçlar", font=ctk.CTkFont(size=14, weight="bold"), text_color=ACCENT).pack(anchor="w", padx=14, pady=(12, 4))
        self.hub_activity_label = ctk.CTkLabel(act_card, text="Son 24 saat aktivite: --", justify="left", wraplength=340, anchor="w", text_color=TEXT_MUTED, font=ctk.CTkFont(size=12))
        self.hub_activity_label.pack(fill="x", padx=14, pady=4)
        act_btns = ctk.CTkFrame(act_card, fg_color="transparent")
        act_btns.pack(fill="x", padx=14, pady=(4, 6))
        ctk.CTkButton(act_btns, text="📊 Özet", height=28, fg_color=BG_INPUT, command=lambda: self._hub_go_chat("aktivite özeti")).pack(side="left", expand=True, fill="x", padx=(0, 3))
        ctk.CTkButton(act_btns, text="⏸ Duraklat", height=28, fg_color=BG_INPUT, command=lambda: self._hub_go_chat("takibi duraklat")).pack(side="left", expand=True, fill="x", padx=3)
        ctk.CTkButton(act_btns, text="▶ Devam", height=28, fg_color=BG_INPUT, command=lambda: self._hub_go_chat("takibi başlat")).pack(side="left", expand=True, fill="x", padx=(3, 0))
        ctk.CTkButton(
            act_card,
            text="⏱️  25 dk Odak (Pomodoro) Başlat",
            height=30,
            fg_color="#3b2f63",
            command=lambda: self._hub_go_chat("25 dakikalık odak sayacı başlat."),
        ).pack(fill="x", padx=14, pady=(4, 12))

    def _hub_go_chat(self, prompt: str) -> None:
        self._show_tab("chat")
        self._submit_prompt(prompt)

    def _hub_learn_youtube(self) -> None:
        url = self.hub_yt_url.get().strip()
        if not url:
            self.activity_label.configure(text="⚠️ Lütfen bir YouTube linki girin.")
            return
        goal = self.hub_yt_goal.get().strip()
        prompt = f"learn_from_youtube aracıyla şu videoyu incele ve kalıcı yetenek olarak kaydet: {url}"
        if goal:
            prompt += f" — Odak hedef: {goal}"
        self.hub_yt_url.delete(0, "end")
        self.hub_yt_goal.delete(0, "end")
        self._hub_go_chat(prompt)

    def _hub_research_pdf(self) -> None:
        topic = self.hub_pdf_topic.get().strip()
        if not topic:
            self.activity_label.configure(text="⚠️ Lütfen araştırılacak bir konu yazın.")
            return
        out_dir = self.hub_pdf_path.get().strip() or "~/Desktop"
        self.hub_pdf_topic.delete(0, "end")
        self._hub_go_chat(f"'{topic}' konusunu research_and_save_pdf ile araştır ve şu konuma PDF olarak kaydet: {out_dir}")

    def _hub_create_meeting(self) -> None:
        title = self.hub_mtg_title.get().strip()
        when = self.hub_mtg_time.get().strip()
        if not title or not when:
            self.activity_label.configure(text="⚠️ Toplantı başlığı ve tarih/saat gerekli.")
            return
        self.hub_mtg_title.delete(0, "end")
        self.hub_mtg_time.delete(0, "end")
        self._hub_go_chat(f"create_calendar_event ile '{title}' başlıklı toplantıyı '{when}' tarihine ekle.")

    def _hub_create_twitter_auto(self) -> None:
        topic = self.hub_tw_topic.get().strip()
        count = self.hub_tw_count.get().strip() or "2"
        if not topic:
            self.activity_label.configure(text="⚠️ Twitter otomasyon konusu gerekli.")
            return
        self.hub_tw_topic.delete(0, "end")
        self._hub_go_chat(
            f"create_twitter_automation ile '{topic}' konusunda günde {count} tweet hazırlayan günlük otomasyon oluştur."
        )

    def _hub_check_stock(self) -> None:
        sym = self.hub_ticker.get().strip().upper()
        if not sym:
            self.activity_label.configure(text="⚠️ Lütfen bir hisse sembolü girin (ör. AAPL).")
            return
        self.hub_ticker.delete(0, "end")
        self._hub_go_chat(f"get_stock_quote ile {sym} hissesinin canlı fiyatını ve RSI/SMA göstergelerini analiz et.")

    def _refresh_hub(self) -> None:
        if not self._memory:
            return
        try:
            with self._memory._connect() as conn:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                if "learned_skills" in tables:
                    sk = conn.execute("SELECT COUNT(*) FROM learned_skills").fetchone()[0]
                    self.hub_skills_label.configure(text=f"Kayıtlı yetenek: {sk} adet")
                if "calendar_events" in tables:
                    ev = conn.execute("SELECT COUNT(*) FROM calendar_events WHERE start_at >= ?", (datetime.now().strftime("%Y-%m-%d 00:00"),)).fetchone()[0]
                    self.hub_events_label.configure(text=f"Yaklaşan toplantı: {ev} adet")
                if "twitter_automations" in tables:
                    tw = conn.execute("SELECT COUNT(*) FROM twitter_automations WHERE status='active'").fetchone()[0]
                    self.hub_tw_label.configure(text=f"Aktif otomasyon: {tw} adet")
                if "paper_account" in tables:
                    row = conn.execute("SELECT cash_balance, currency FROM paper_account WHERE id=1").fetchone()
                    if row:
                        self.hub_trade_label.configure(text=f"Sanal nakit: {float(row[0]):,.2f} {row[1]} (Simülasyon)")
                if "activity_log" in tables:
                    sec = conn.execute("SELECT COALESCE(SUM(duration_seconds),0) FROM activity_log").fetchone()[0]
                    self.hub_activity_label.configure(text=f"Toplam izlenen süre: {round(int(sec)/60.0, 1)} dk")
        except Exception as exc:
            logger.debug("Hub yenileme uyarısı: %s", exc)

    # =========================================================================
    # Tab 2: Live System Telemetry & Hardware Controls
    # =========================================================================
    def _build_system_tab(self) -> None:
        tab = ctk.CTkFrame(self.content_area, fg_color="transparent")
        tab.grid_rowconfigure(2, weight=1)
        tab.grid_columnconfigure(0, weight=1)
        self._tabs["system"] = tab

        # Top metric cards
        cards = ctk.CTkFrame(tab, fg_color="transparent")
        cards.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        for col in range(3):
            cards.grid_columnconfigure(col, weight=1)

        self._cpu_lbl, self._cpu_bar = self._make_metric_card(cards, 0, "CPU Kullanımı")
        self._ram_lbl, self._ram_bar = self._make_metric_card(cards, 1, "RAM Kullanımı (8 GB Opt.)")
        self._disk_lbl, self._disk_bar = self._make_metric_card(cards, 2, "Disk (C:) & Pil")

        # Quick Windows Controls Bar
        ctrl = ctk.CTkFrame(tab, fg_color=BG_CARD, corner_radius=10)
        ctrl.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        ctk.CTkLabel(ctrl, text="Hızlı Sistem Kontrolleri:", font=ctk.CTkFont(size=13, weight="bold")).pack(
            side="left", padx=12, pady=10
        )

        actions = [
            ("🔊 Ses +", lambda: self._quick_tool("media_and_volume", {"action": "volume_up", "steps": 3})),
            ("🔉 Ses -", lambda: self._quick_tool("media_and_volume", {"action": "volume_down", "steps": 3})),
            ("🔇 Sustur", lambda: self._quick_tool("media_and_volume", {"action": "mute"})),
            ("⏯️ Medya", lambda: self._quick_tool("media_and_volume", {"action": "play_pause"})),
            ("🌐 Tarayıcı RAM", lambda: self._quick_tool("browser_close", {})),
            ("🧹 Temp Temizle", lambda: self._quick_tool("optimize_ram_and_temp", {})),
            ("🔒 Kilitle", lambda: self._submit_prompt("Bilgisayarımı kilitle.")),
        ]
        for lbl, fn in actions:
            ctk.CTkButton(ctrl, text=lbl, height=30, fg_color=BG_INPUT, hover_color="#283a66", command=fn).pack(
                side="left", padx=4, pady=8
            )

        # Top Memory Processes
        proc_box = ctk.CTkFrame(tab, fg_color=BG_CARD, corner_radius=12)
        proc_box.grid(row=2, column=0, sticky="nsew")
        proc_box.grid_rowconfigure(1, weight=1)
        proc_box.grid_columnconfigure(0, weight=1)

        hdr = ctk.CTkFrame(proc_box, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=12, pady=10)
        ctk.CTkLabel(hdr, text="En Çok RAM Kullanan Süreçler", font=ctk.CTkFont(size=15, weight="bold")).pack(side="left")
        ctk.CTkButton(hdr, text="🔄 Yenile", width=85, command=self._refresh_system_dashboard).pack(side="right")

        self.procs_scroll = ctk.CTkScrollableFrame(proc_box, fg_color=BG_PANEL, corner_radius=8)
        self.procs_scroll.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))

    def _make_metric_card(self, parent: Any, col: int, title: str) -> tuple[ctk.CTkLabel, ctk.CTkProgressBar]:
        card = ctk.CTkFrame(parent, fg_color=BG_CARD, corner_radius=12)
        card.grid(row=0, column=col, padx=5, sticky="ew")
        ctk.CTkLabel(card, text=title, font=ctk.CTkFont(size=12), text_color=TEXT_MUTED).pack(
            anchor="w", padx=14, pady=(10, 2)
        )
        val_lbl = ctk.CTkLabel(card, text="--", font=ctk.CTkFont(size=16, weight="bold"), text_color=TEXT_MAIN)
        val_lbl.pack(anchor="w", padx=14, pady=(0, 6))
        bar = ctk.CTkProgressBar(card, progress_color=ACCENT, height=8)
        bar.set(0)
        bar.pack(fill="x", padx=14, pady=(0, 12))
        return val_lbl, bar

    def _refresh_system_dashboard(self) -> None:
        cpu = psutil.cpu_percent(interval=None)
        vm = psutil.virtual_memory()
        disk = psutil.disk_usage("C:\\")
        bat = psutil.sensors_battery()

        self._cpu_lbl.configure(text=f"%{cpu:.1f}")
        self._cpu_bar.set(min(1.0, cpu / 100.0))

        used_gb = vm.used / (1024**3)
        tot_gb = vm.total / (1024**3)
        self._ram_lbl.configure(text=f"{used_gb:.2f} / {tot_gb:.2f} GB (%{vm.percent:.0f})")
        self._ram_bar.set(min(1.0, vm.percent / 100.0))
        self._ram_bar.configure(progress_color=DANGER if vm.percent >= 88 else (WARNING if vm.percent >= 75 else ACCENT))

        bat_txt = f"  |  Pil: %{bat.percent:.0f}" if bat else ""
        self._disk_lbl.configure(text=f"{disk.free / (1024**3):.1f} GB boş{bat_txt}")
        self._disk_bar.set(min(1.0, disk.percent / 100.0))

        for w in self.procs_scroll.winfo_children():
            w.destroy()
        top_procs = sorted(
            (
                (p.info["pid"], p.info["name"] or "?", (p.info["memory_info"].rss if p.info["memory_info"] else 0) / 1048576)
                for p in psutil.process_iter(["pid", "name", "memory_info"])
            ),
            key=lambda x: x[2],
            reverse=True,
        )[:10]

        for pid, pname, ram_mb in top_procs:
            row = ctk.CTkFrame(self.procs_scroll, fg_color=BG_CARD, corner_radius=8)
            row.pack(fill="x", padx=6, pady=3)
            ctk.CTkLabel(
                row,
                text=f"{pname}  (PID {pid})  —  {ram_mb:.0f} MB",
                font=ctk.CTkFont(size=13),
                anchor="w",
            ).pack(side="left", padx=12, pady=7)
            ctk.CTkButton(
                row,
                text="Sonlandır",
                width=85,
                height=26,
                fg_color="#3f1d28",
                hover_color=DANGER,
                command=lambda n=pname: self._submit_prompt(f"{n} sürecini sonlandır."),
            ).pack(side="right", padx=8, pady=5)

    def _quick_tool(self, name: str, args: dict[str, Any]) -> None:
        if not self._loop or not self._agent:
            return

        async def _exec() -> None:
            res = await self._agent.registry.execute(name, args)
            self.root.after(0, lambda: self.activity_label.configure(text=f"⚡ {name}: {json.dumps(res, ensure_ascii=False)[:90]}"))

        asyncio.run_coroutine_threadsafe(_exec(), self._loop)

    # =========================================================================
    # Tab 3: Autonomous Tasks & Visual Automation Builder
    # =========================================================================
    def _build_tasks_tab(self) -> None:
        tab = ctk.CTkFrame(self.content_area, fg_color="transparent")
        tab.grid_rowconfigure(2, weight=1)
        tab.grid_columnconfigure(0, weight=1)
        self._tabs["tasks"] = tab

        # Quick Creator Card
        creator = ctk.CTkFrame(tab, fg_color=BG_CARD, corner_radius=12)
        creator.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        creator.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(creator, text="Yeni Otonom Görev Oluştur", font=ctk.CTkFont(size=15, weight="bold")).grid(
            row=0, column=0, columnspan=4, padx=14, pady=(10, 6), sticky="w"
        )
        self.task_title_entry = ctk.CTkEntry(creator, placeholder_text="Başlık (ör. RAM Bekçisi)", width=180, fg_color=BG_INPUT)
        self.task_title_entry.grid(row=1, column=0, padx=(14, 6), pady=(0, 10))

        self.task_prompt_entry = ctk.CTkEntry(
            creator, placeholder_text="Jarvis'in yapacağı görev talimatı...", fg_color=BG_INPUT
        )
        self.task_prompt_entry.grid(row=1, column=1, padx=6, pady=(0, 10), sticky="ew")

        self.task_mode_menu = ctk.CTkOptionMenu(
            creator, values=["Her X Dakika", "X Dakika Sonra", "Cron (Saat/Gün)"], width=150, fg_color=BG_INPUT
        )
        self.task_mode_menu.grid(row=1, column=2, padx=6, pady=(0, 10))

        self.task_expr_entry = ctk.CTkEntry(creator, placeholder_text="15 veya 0 18 * * *", width=120, fg_color=BG_INPUT)
        self.task_expr_entry.grid(row=1, column=3, padx=6, pady=(0, 10))

        ctk.CTkButton(
            creator,
            text="➕ Ekle",
            width=80,
            fg_color=ACCENT,
            text_color="#04101c",
            font=ctk.CTkFont(weight="bold"),
            command=self._create_task_from_ui,
        ).grid(row=1, column=4, padx=(4, 14), pady=(0, 10))

        # Presets + Refresh row
        hdr = ctk.CTkFrame(tab, fg_color="transparent")
        hdr.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        ctk.CTkLabel(hdr, text="Kayıtlı Otonom Görevler", font=ctk.CTkFont(size=16, weight="bold")).pack(side="left")
        ctk.CTkButton(
            hdr,
            text="⚡ Şablon: 15 dk RAM Bekçisi",
            height=28,
            fg_color=BG_CARD,
            command=lambda: self._add_preset_task("RAM Bekçisi", "Sistem RAM kullanımını kontrol et; %85 üzerindeyse en çok RAM tüketen 3 süreci raporla.", "Her X Dakika", "15"),
        ).pack(side="left", padx=12)
        ctk.CTkButton(hdr, text="🔄 Yenile", width=90, command=self._refresh_tasks).pack(side="right")

        self.tasks_scroll = ctk.CTkScrollableFrame(tab, fg_color=BG_CARD, corner_radius=12)
        self.tasks_scroll.grid(row=2, column=0, sticky="nsew")

    def _add_preset_task(self, title: str, prompt: str, mode: str, expr: str) -> None:
        self.task_title_entry.delete(0, "end")
        self.task_title_entry.insert(0, title)
        self.task_prompt_entry.delete(0, "end")
        self.task_prompt_entry.insert(0, prompt)
        self.task_mode_menu.set(mode)
        self.task_expr_entry.delete(0, "end")
        self.task_expr_entry.insert(0, expr)
        self._create_task_from_ui()

    def _create_task_from_ui(self) -> None:
        title = self.task_title_entry.get().strip()
        prompt = self.task_prompt_entry.get().strip()
        mode = self.task_mode_menu.get()
        expr = self.task_expr_entry.get().strip()
        if not title or not prompt or not expr or not self._loop or not self._agent:
            return

        if mode == "Cron (Saat/Gün)":
            tool, args = "schedule_recurring_task", {"title": title, "prompt": prompt, "cron_expr": expr}
        elif mode == "X Dakika Sonra" and expr.isdigit():
            tool, args = "schedule_delayed_or_interval_task", {"title": title, "prompt": prompt, "delay_minutes": int(expr)}
        elif expr.isdigit():
            tool, args = "schedule_delayed_or_interval_task", {"title": title, "prompt": prompt, "interval_minutes": int(expr)}
        else:
            return

        async def _create() -> None:
            await self._agent.registry.execute(tool, args)
            self.root.after(0, self._refresh_tasks)

        asyncio.run_coroutine_threadsafe(_create(), self._loop)
        self.task_title_entry.delete(0, "end")
        self.task_prompt_entry.delete(0, "end")
        self.task_expr_entry.delete(0, "end")

    def _refresh_tasks(self) -> None:
        for w in self.tasks_scroll.winfo_children():
            w.destroy()
        if not self._memory:
            return
        tasks = self._memory.list_tasks()
        if not tasks:
            ctk.CTkLabel(self.tasks_scroll, text="Henüz kayıtlı otonom görev yok.", text_color=TEXT_MUTED).pack(pady=24)
            return
        for t in tasks:
            card = ctk.CTkFrame(self.tasks_scroll, fg_color=BG_INPUT, corner_radius=8)
            card.pack(fill="x", padx=8, pady=5)
            info = f"#{t['id']} [{t['status'].upper()}] {t['title']}  ({t['schedule_type']}: {t['schedule_expr']})"
            ctk.CTkLabel(card, text=info, font=ctk.CTkFont(size=13, weight="bold"), anchor="w").pack(
                side="left", padx=12, pady=10
            )
            ctk.CTkButton(
                card,
                text="İptal / Sil",
                width=85,
                fg_color="#3f1d28",
                hover_color=DANGER,
                command=lambda tid=t["id"]: self._delete_task(tid),
            ).pack(side="right", padx=10, pady=8)

    def _delete_task(self, task_id: int) -> None:
        if self._loop and self._scheduler:
            async def _cancel() -> None:
                job_id = f"jarvis_task_{task_id}"
                if self._scheduler.scheduler.get_job(job_id):
                    self._scheduler.scheduler.remove_job(job_id)
                self._memory.delete_task(task_id)
                self.root.after(0, self._refresh_tasks)

            asyncio.run_coroutine_threadsafe(_cancel(), self._loop)

    # =========================================================================
    # Tab 4: Memory
    # =========================================================================
    def _build_memory_tab(self) -> None:
        tab = ctk.CTkFrame(self.content_area, fg_color="transparent")
        tab.grid_rowconfigure(2, weight=1)
        tab.grid_columnconfigure(0, weight=1)
        self._tabs["memory"] = tab

        ctk.CTkLabel(tab, text="Uzun Süreli Hafıza & Tercihler (SQLite)", font=ctk.CTkFont(size=17, weight="bold")).grid(
            row=0, column=0, sticky="w", pady=(0, 8)
        )

        add_bar = ctk.CTkFrame(tab, fg_color=BG_CARD, corner_radius=10)
        add_bar.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        add_bar.grid_columnconfigure(1, weight=1)

        self.mem_key_entry = ctk.CTkEntry(add_bar, placeholder_text="Anahtar (ör. mail_adresi)", width=200)
        self.mem_key_entry.grid(row=0, column=0, padx=8, pady=8)
        self.mem_val_entry = ctk.CTkEntry(add_bar, placeholder_text="Değer (ör. ornek@gmail.com)")
        self.mem_val_entry.grid(row=0, column=1, padx=4, pady=8, sticky="ew")
        ctk.CTkButton(add_bar, text="Kaydet", width=90, fg_color=ACCENT, text_color="#04101c", command=self._add_memory).grid(
            row=0, column=2, padx=8, pady=8
        )

        self.mem_scroll = ctk.CTkScrollableFrame(tab, fg_color=BG_CARD, corner_radius=12)
        self.mem_scroll.grid(row=2, column=0, sticky="nsew")

    def _refresh_memory(self) -> None:
        for w in self.mem_scroll.winfo_children():
            w.destroy()
        if not self._memory:
            return
        prefs = self._memory.get_all_preferences()
        if not prefs:
            ctk.CTkLabel(self.mem_scroll, text="Henüz kayıtlı tercih/bilgi yok.", text_color=TEXT_MUTED).pack(pady=24)
            return
        for k, v in prefs.items():
            row = ctk.CTkFrame(self.mem_scroll, fg_color=BG_INPUT, corner_radius=8)
            row.pack(fill="x", padx=8, pady=4)
            ctk.CTkLabel(row, text=f"{k}: {v}", anchor="w", font=ctk.CTkFont(size=13)).pack(side="left", padx=12, pady=8)
            ctk.CTkButton(
                row, text="Sil", width=60, fg_color="#3f1d28", hover_color=DANGER,
                command=lambda key=k: self._del_memory(key),
            ).pack(side="right", padx=8, pady=6)

    def _add_memory(self) -> None:
        k = self.mem_key_entry.get().strip()
        v = self.mem_val_entry.get().strip()
        if k and v and self._memory:
            self._memory.set_preference(k, v)
            self.mem_key_entry.delete(0, "end")
            self.mem_val_entry.delete(0, "end")
            self._refresh_memory()

    def _del_memory(self, key: str) -> None:
        if self._memory:
            self._memory.delete_preference(key)
            self._refresh_memory()

    # =========================================================================
    # Tab 5: Settings & Voice FX Lab
    # =========================================================================
    def _build_settings_tab(self) -> None:
        tab = ctk.CTkScrollableFrame(self.content_area, fg_color=BG_CARD, corner_radius=12)
        self._tabs["settings"] = tab

        ctk.CTkLabel(tab, text="Jarvis Yapılandırması & Ses Efekti (.env)", font=ctk.CTkFont(size=17, weight="bold")).pack(
            anchor="w", padx=16, pady=(14, 10)
        )

        # Voice FX & TTS Selector
        fx_row = ctk.CTkFrame(tab, fg_color=BG_PANEL, corner_radius=10)
        fx_row.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkLabel(fx_row, text="Ses Efekti:", font=ctk.CTkFont(size=13, weight="bold")).pack(side="left", padx=(12, 8), pady=10)
        self.fx_menu = ctk.CTkOptionMenu(fx_row, values=["jarvis", "robot", "natural"], fg_color=BG_INPUT, width=120)
        self.fx_menu.set(self.settings.voice_fx_preset if self.settings.voice_fx_preset in {"jarvis", "robot", "natural"} else "jarvis")
        self.fx_menu.pack(side="left", padx=4)

        ctk.CTkLabel(fx_row, text="Ses Tonu:", font=ctk.CTkFont(size=13, weight="bold")).pack(side="left", padx=(14, 8))
        self.tts_voice_menu = ctk.CTkOptionMenu(
            fx_row,
            values=["tr-TR-AhmetNeural", "tr-TR-EmelNeural", "en-GB-RyanNeural", "en-US-GuyNeural"],
            fg_color=BG_INPUT,
            width=185,
        )
        self.tts_voice_menu.set(self.settings.tts_voice)
        self.tts_voice_menu.pack(side="left", padx=4)

        ctk.CTkButton(
            fx_row,
            text="🔊 Sesi Test Et",
            fg_color=ACCENT,
            text_color="#04101c",
            font=ctk.CTkFont(weight="bold"),
            command=self._test_jarvis_voice,
        ).pack(side="right", padx=12, pady=8)

        self._setting_vars: dict[str, ctk.StringVar] = {}
        fields = [
            ("LLM_PROVIDER", "LLM Sağlayıcı (gemini / openrouter)", self.settings.llm_provider, False),
            ("GEMINI_API_KEY", "Gemini API Anahtarı", self.settings.gemini_api_key, True),
            ("GEMINI_MODEL", "Gemini Modeli", self.settings.gemini_model, False),
            ("OPENROUTER_API_KEY", "OpenRouter API Anahtarı", self.settings.openrouter_api_key, True),
            ("OPENROUTER_MODEL", "OpenRouter Modeli", self.settings.openrouter_model, False),
            ("TELEGRAM_BOT_TOKEN", "Telegram Bot Token", self.settings.telegram_bot_token, True),
            (
                "TELEGRAM_ALLOWED_USER_IDS",
                "İzinli Telegram User ID (virgülle)",
                ",".join(str(i) for i in self.settings.telegram_allowed_user_ids),
                False,
            ),
            ("DISCORD_BOT_TOKEN", "Discord Bot Token", self.settings.discord_bot_token, True),
            (
                "DISCORD_ALLOWED_USER_IDS",
                "İzinli Discord User ID (virgülle)",
                ",".join(str(i) for i in self.settings.discord_allowed_user_ids),
                False,
            ),
            ("SMTP_USER", "E-posta (SMTP Kullanıcı)", self.settings.smtp_user, False),
            ("SMTP_PASSWORD", "E-posta Uygulama Şifresi", self.settings.smtp_password, True),
            ("VOICE_TRIGGER_MODE", "Ses Tetikleme (wakeword / hotkey)", self.settings.voice_trigger_mode, False),
            ("VOICE_HOTKEY", "Ses Kısayolu", self.settings.voice_hotkey, False),
        ]

        for key, label, initial, secret in fields:
            row = ctk.CTkFrame(tab, fg_color="transparent")
            row.pack(fill="x", padx=16, pady=4)
            ctk.CTkLabel(row, text=label, width=260, anchor="w", font=ctk.CTkFont(size=13)).pack(side="left")
            var = ctk.StringVar(value=initial)
            self._setting_vars[key] = var
            ctk.CTkEntry(row, textvariable=var, show="•" if secret else "", fg_color=BG_INPUT).pack(
                side="left", fill="x", expand=True
            )

        self._voice_enable_var = ctk.BooleanVar(value=self.settings.enable_voice_local)
        self._headless_var = ctk.BooleanVar(value=self.settings.headless_browser)
        self._autostart_var = ctk.BooleanVar(value=_startup_shortcut_path().exists())

        toggles = ctk.CTkFrame(tab, fg_color="transparent")
        toggles.pack(fill="x", padx=16, pady=12)
        ctk.CTkCheckBox(toggles, text="Arka Plan Sesli Uyandırma (Jarvis)", variable=self._voice_enable_var).pack(
            side="left", padx=(0, 18)
        )
        ctk.CTkCheckBox(toggles, text="Tarayıcıyı Arka Planda (Headless) Çalıştır", variable=self._headless_var).pack(
            side="left", padx=(0, 18)
        )
        ctk.CTkCheckBox(toggles, text="Windows Açılışında Başlat", variable=self._autostart_var).pack(side="left")

        btn_bar = ctk.CTkFrame(tab, fg_color="transparent")
        btn_bar.pack(fill="x", padx=16, pady=(6, 16))
        ctk.CTkButton(
            btn_bar,
            text="💾 Ayarları Kaydet ve Uygula",
            height=40,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            text_color="#04101c",
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._save_settings,
        ).pack(side="left")
        self.settings_status = ctk.CTkLabel(btn_bar, text="", text_color=SUCCESS)
        self.settings_status.pack(side="left", padx=14)

    def _test_jarvis_voice(self) -> None:
        if not self._loop:
            return
        preset = self.fx_menu.get()
        voice = self.tts_voice_menu.get()
        sample = (
            "Jarvis robotik ses protokolü aktif, efendim. Tüm sistemler optimum seviyede."
            if voice.startswith("tr-")
            else "K.A.I.R.O. vocal matrix online, sir. All systems are operating at peak efficiency."
        )

        async def _test() -> None:
            await asyncio.to_thread(play_hud_sfx, "wake")
            await speak_text(
                sample,
                voice=voice,
                fx_preset=preset,
                on_speaking=lambda sp: self.root.after(0, lambda: self.reactor.set_state("speaking" if sp else "idle")),
            )

        asyncio.run_coroutine_threadsafe(_test(), self._loop)

    def _save_settings(self) -> None:
        updates = {k: v.get().strip() for k, v in self._setting_vars.items()}
        updates["VOICE_FX_PRESET"] = self.fx_menu.get()
        updates["TTS_VOICE"] = self.tts_voice_menu.get()
        updates["ENABLE_VOICE_LOCAL"] = "true" if self._voice_enable_var.get() else "false"
        updates["HEADLESS_BROWSER"] = "true" if self._headless_var.get() else "false"
        updates["AUTONOMOUS_MODE"] = "true" if self.auto_switch.get() else "false"

        env_path = self.settings.base_dir / ".env"
        _update_env_file(env_path, updates)
        self._apply_autostart(self._autostart_var.get())

        from dotenv import load_dotenv

        load_dotenv(env_path, override=True)
        self.settings = Settings()
        if self._agent:
            self._agent.settings = self.settings
            self._agent.llm.settings = self.settings
        self.model_badge.configure(
            text=f"  •  {self.settings.active_model}  •  Ses FX: {self.settings.voice_fx_preset.upper()}"
        )
        self.settings_status.configure(text="✅ Kaydedildi! (Ses efekti anında aktif; bot/uyandırma için yeniden başlatın)")

    def _apply_autostart(self, enabled: bool) -> None:
        shortcut = _startup_shortcut_path()
        if not enabled:
            shortcut.unlink(missing_ok=True)
            return
        try:
            import subprocess
            import sys

            pyw = Path(sys.executable).with_name("pythonw.exe")
            target = str(pyw if pyw.exists() else Path(sys.executable))
            app_script = str(self.settings.base_dir / "jarvis_app.pyw")
            icon_path = str(self.settings.base_dir / "assets" / "jarvis.ico")
            ps = (
                f'$s=(New-Object -COM WScript.Shell).CreateShortcut("{shortcut}");'
                f'$s.TargetPath="{target}";'
                f'$s.Arguments="""{app_script}""";'
                f'$s.WorkingDirectory="{self.settings.base_dir}";'
                f'$s.IconLocation="{icon_path}";'
                f'$s.Save()'
            )
            subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, timeout=10)
        except Exception as exc:
            logger.warning("Startup shortcut failed: %s", exc)

    # =========================================================================
    # Chat Actions & Approvals
    # =========================================================================
    def _on_speed_change(self, choice: str) -> None:
        mapping = {"⚡ Ultra Hızlı": "minimal", "⚖️ Dengeli": "low", "🧠 Derin": "medium"}
        effort = mapping.get(choice, "minimal")
        self.settings.reasoning_effort = effort
        if self._agent:
            self._agent.settings.reasoning_effort = effort
            self._agent.llm.settings.reasoning_effort = effort
        self.activity_label.configure(text=f"⚡ Hız modu güncellendi: {choice} ({effort})")

    def _on_history_up(self, _event: Any = None) -> str:
        if not self._cmd_history:
            return "break"
        if self._cmd_history_idx < len(self._cmd_history) - 1:
            self._cmd_history_idx += 1
        self.msg_entry.delete(0, "end")
        self.msg_entry.insert(0, self._cmd_history[-(self._cmd_history_idx + 1)])
        return "break"

    def _on_history_down(self, _event: Any = None) -> str:
        if self._cmd_history_idx <= 0:
            self._cmd_history_idx = -1
            self.msg_entry.delete(0, "end")
            return "break"
        self._cmd_history_idx -= 1
        self.msg_entry.delete(0, "end")
        self.msg_entry.insert(0, self._cmd_history[-(self._cmd_history_idx + 1)])
        return "break"

    def _on_stop_active(self) -> None:
        stop_speaking()
        if self._active_agent_future and not self._active_agent_future.done():
            self._active_agent_future.cancel()
        self.reactor.set_state("idle")
        self.send_btn.configure(state="normal", text="Gönder")
        self.activity_label.configure(text="⏹️ İşlem / konuşma durduruldu.")

    def _on_toggle_auto(self) -> None:
        enabled = bool(self.auto_switch.get())
        self.settings.autonomous_mode = enabled
        if self._agent:
            self._agent.settings.autonomous_mode = enabled
        state_txt = "AÇIK (Onaysız)" if enabled else "KAPALI (Güvenli Mod)"
        self._append_chat("Sistem", f"Otonom mod: {state_txt}")

    def _resolve_ui_approval(self, approved: bool) -> None:
        pid = self._pending_approval_id
        self._pending_approval_id = None
        self.approval_banner.grid_forget()
        self.reactor.set_state("thinking")
        if pid and self._approval_manager and self._loop:
            self._loop.call_soon_threadsafe(self._approval_manager.resolve, pid, approved)

    def _on_send_message(self) -> None:
        text = self.msg_entry.get().strip()
        if not text:
            return
        self._cmd_history.append(text)
        self._cmd_history_idx = -1
        self.msg_entry.delete(0, "end")
        self._submit_prompt(text)

    def _submit_prompt(self, text: str) -> None:
        if not self._loop or not self._agent:
            self._append_chat("Sistem", "Arka plan henüz hazır değil.")
            return
        self._show_tab("chat")
        self._append_chat("Sen", text)
        self.send_btn.configure(state="disabled", text="İşliyor...")
        self.reactor.set_state("thinking")
        self.activity_label.configure(text="⚡ İstek işleniyor...")

        async def _approval_notifier(approval_id: str, tool_name: str, args: dict[str, Any], reason: str) -> None:
            pretty = json.dumps(args, ensure_ascii=False)[:240]
            msg = f"⚠️ Onay Gerekli ({tool_name}): {reason}\nParametreler: {pretty}"
            await asyncio.to_thread(play_hud_sfx, "alert")

            def _show() -> None:
                self._pending_approval_id = approval_id
                self.reactor.set_state("alert")
                self.approval_text.configure(text=msg)
                self.approval_banner.grid(row=2, column=0, sticky="ew", pady=(0, 8))

            self.root.after(0, _show)

        def _on_step(msg: str) -> None:
            self.root.after(0, lambda m=msg: self.activity_label.configure(text=f"⚡ {m}"))

        async def _run_task() -> None:
            try:
                res: AgentResult = await self._agent.run(
                    user_input=text,
                    session_id="desktop_ui",
                    approval_notifier=_approval_notifier,
                    step_callback=_on_step,
                )
                meta = f"⚡ {res.elapsed_seconds:.2f} sn • {res.steps_used} adım"
                self.root.after(
                    0,
                    lambda: (
                        self._append_chat("K.A.I.R.O.", res.reply, attachments=res.attachments, meta=meta),
                        self.activity_label.configure(text=f"✅ Tamamlandı ({meta})."),
                    ),
                )
                await asyncio.to_thread(play_hud_sfx, "done")
                if self._speak_replies_var.get():
                    await speak_text(
                        res.reply,
                        voice=self.settings.tts_voice,
                        fx_preset=self.settings.voice_fx_preset,
                        on_speaking=lambda sp: self.root.after(
                            0, lambda: self.reactor.set_state("speaking" if sp else "idle")
                        ),
                    )
                else:
                    self.root.after(0, lambda: self.reactor.set_state("idle"))
            except asyncio.CancelledError:
                self.root.after(
                    0,
                    lambda: (
                        self._append_chat("Sistem", "⏹️ Görev kullanıcı tarafından iptal edildi."),
                        self.reactor.set_state("idle"),
                    ),
                )
            except Exception as exc:
                self.root.after(
                    0,
                    lambda err=str(exc): (
                        self._append_chat("Hata", f"❌ {err}"),
                        self.activity_label.configure(text="❌ İşlem hatası."),
                        self.reactor.set_state("idle"),
                    ),
                )
            finally:
                self.root.after(0, lambda: self.send_btn.configure(state="normal", text="Gönder"))

        self._active_agent_future = asyncio.run_coroutine_threadsafe(_run_task(), self._loop)

    def _on_voice_button(self) -> None:
        if not self._loop or not self._agent:
            return
        self.voice_btn.configure(state="disabled", text="🎙️ Dinliyor...")
        self.reactor.set_state("listening")
        self.activity_label.configure(text="🎙️ Mikrofon dinleniyor...")

        async def _listen_and_run() -> None:
            try:
                await asyncio.to_thread(play_hud_sfx, "wake")
                vi = self._voice_iface or LocalVoiceInterface(self.settings, self._agent)
                spoken = await asyncio.to_thread(vi._listen_once_sync, 6.0, 0.004)
                if not spoken:
                    self.root.after(
                        0,
                        lambda: (
                            self._append_chat("Sistem", "🎙️ Ses algılanamadı."),
                            self.reactor.set_state("idle"),
                            self.activity_label.configure(text="⚡ Hazır."),
                        ),
                    )
                    return
                self.root.after(0, lambda s=spoken: self._submit_prompt(s))
            except Exception as exc:
                self.root.after(
                    0,
                    lambda err=str(exc): (
                        self._append_chat("Hata", f"Mikrofon hatası: {err}"),
                        self.reactor.set_state("idle"),
                    ),
                )
            finally:
                self.root.after(0, lambda: self.voice_btn.configure(state="normal", text="🎙️ Konuş"))

        asyncio.run_coroutine_threadsafe(_listen_and_run(), self._loop)

    def _on_quick_screenshot(self) -> None:
        if not self._loop or not self._agent:
            return

        async def _shot() -> None:
            res = await self._agent.registry.execute("take_screenshot", {})
            p = res.get("image_path")
            if p and Path(p).exists():
                self.root.after(
                    0,
                    lambda: self._append_chat("Sistem", f"📸 Anlık ekran görüntüsü kaydedildi.", attachments=[Path(p)]),
                )

        asyncio.run_coroutine_threadsafe(_shot(), self._loop)

    # =========================================================================
    # Backend & System Tray
    # =========================================================================
    def _start_backend(self) -> None:
        def _thread_entry() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            loop.run_until_complete(self._init_services())
            loop.run_forever()

        self._backend_thread = threading.Thread(target=_thread_entry, daemon=True)
        self._backend_thread.start()

    async def _init_services(self) -> None:
        agent, memory, approval_manager, browser_manager, scheduler = build_jarvis(self.settings)
        self._agent = agent
        self._memory = memory
        self._approval_manager = approval_manager
        self._browser_manager = browser_manager
        self._scheduler = scheduler

        async def _desktop_task_notifier(_chat: Any, msg: str, atts: list[Path], _ctx: dict[str, Any]) -> None:
            self.root.after(0, lambda: self._append_chat("K.A.I.R.O.", msg, attachments=atts, meta="🤖 Otonom Görev"))

        scheduler.add_notifier(_desktop_task_notifier)
        scheduler.start()
        activity_tracker = getattr(agent, "activity_tracker", None)
        if activity_tracker is not None:
            activity_tracker.start()

        active_channels = ["Zamanlayıcı ✓"]
        if activity_tracker is not None and activity_tracker.is_running:
            active_channels.append("Aktivite Takibi ✓")

        if _has_valid_token(self.settings.telegram_bot_token, "your_telegram_bot_token_here"):
            try:
                self._telegram_bot = TelegramInterface(
                    settings=self.settings,
                    agent=agent,
                    memory=memory,
                    approval_manager=approval_manager,
                    scheduler=scheduler,
                )
                await self._telegram_bot.start()
                active_channels.append("Telegram ✓")
            except Exception as exc:
                logger.warning("Telegram start failed: %s", exc)
                active_channels.append("Telegram ✗")

        if self.settings.discord_bot_token:
            try:
                self._discord_bot = DiscordInterface(
                    settings=self.settings,
                    agent=agent,
                    memory=memory,
                    approval_manager=approval_manager,
                    scheduler=scheduler,
                )
                await self._discord_bot.start()
                active_channels.append("Discord ✓")
            except Exception as exc:
                logger.warning("Discord start failed: %s", exc)
                active_channels.append("Discord ✗")

        # Always keep background voice listening off at startup (user can trigger via 'Konuş' button)
        active_channels.append("Ses: Kapalı")
        # Live RAM stream & cursor buddy stay idle on boot to prevent CPU/DWM freeze (start on-demand)

        summary = "  |  ".join(active_channels)
        self.root.after(0, lambda: self.channels_label.configure(text=summary, text_color=SUCCESS))

    def _schedule_stats_refresh(self) -> None:
        if self._is_quitting:
            return
        try:
            cpu = psutil.cpu_percent(interval=None)
            vm = psutil.virtual_memory()
            used_gb = vm.used / (1024**3)
            total_gb = vm.total / (1024**3)
            self.stats_label.configure(
                text=f"CPU: %{cpu:.0f}  |  RAM: {used_gb:.1f}/{total_gb:.1f} GB (%{vm.percent:.0f})",
                text_color=DANGER if vm.percent >= 88 else TEXT_MAIN,
            )
            if self._active_tab == "system":
                self._refresh_system_dashboard()
        except Exception:
            pass
        self.root.after(3000, self._schedule_stats_refresh)

    def _start_tray(self) -> None:
        try:
            import pystray

            icon_png = self.settings.base_dir / "assets" / "jarvis.png"
            image = Image.open(icon_png) if icon_png.exists() else Image.new("RGB", (64, 64), (0, 212, 255))

            menu = pystray.Menu(
                pystray.MenuItem("Jarvis'i Aç", lambda _i, _item: self.root.after(0, self._restore_window), default=True),
                pystray.MenuItem("🎙️ Sesli Komut", lambda _i, _item: self.root.after(0, self._on_voice_button)),
                pystray.MenuItem("Otonom Mod Aç/Kapat", lambda _i, _item: self.root.after(0, self._toggle_auto_from_tray)),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Çıkış", lambda _i, _item: self.root.after(0, self.quit_app)),
            )
            self._tray_icon = pystray.Icon("Jarvis", image, "K.A.I.R.O. Kontrol Merkezi", menu)
            threading.Thread(target=self._tray_icon.run, daemon=True).start()
        except Exception as exc:
            logger.warning("System tray unavailable: %s", exc)

    def _toggle_auto_from_tray(self) -> None:
        if self.auto_switch.get():
            self.auto_switch.deselect()
        else:
            self.auto_switch.select()
        self._on_toggle_auto()

    def _minimize_to_tray(self) -> None:
        if self._tray_icon is not None:
            self.root.withdraw()
        else:
            self.quit_app()

    def _restore_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _toggle_live_speed(self) -> None:
        vl = getattr(self._agent, "vega_live", None) if self._agent else None
        if vl is None:
            return
        new_mode = "fastest" if vl.speed_mode == "default" else "default"
        vl.set_mode(speed_mode=new_mode)
        label = "🚀 Hız: Fastest (6 FPS)" if new_mode == "fastest" else "⚡ Hız: Default (2 FPS)"
        self.live_speed_btn.configure(text=label)

    def _destroy_buddy_win(self) -> None:
        if getattr(self, "_buddy_after_id", None) is not None:
            try:
                self.root.after_cancel(self._buddy_after_id)
            except Exception:
                pass
            self._buddy_after_id = None
        if getattr(self, "_buddy_win", None) is not None:
            try:
                self._buddy_win.destroy()
            except Exception:
                pass
            self._buddy_win = None
            self._buddy_canvas = None

    def _create_buddy_win(self) -> None:
        import math
        import tkinter as tk

        self._destroy_buddy_win()
        trans = "#010203"
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=trans)
        size = 64
        px, py = self.root.winfo_pointerx(), self.root.winfo_pointery()
        self._buddy_x = float(px + 22)
        self._buddy_y = float(py - 54)
        win.geometry(f"{size}x{size}+{int(self._buddy_x)}+{int(self._buddy_y)}")
        c = tk.Canvas(win, width=size, height=size, bg=trans, highlightthickness=0, bd=0)
        c.pack()

        # Draw static cute buddy once (zero 30 FPS canvas delete/create thrashing!)
        bx, by, r = 32, 34, 16
        c.create_oval(bx - r - 4, by - r - 4, bx + r + 4, by + r + 4, outline="#7DD3FC", width=1)
        c.create_polygon(bx - 12, by - 9, bx - 16, by - 20, bx - 5, by - 14, fill="#38BDF8", outline="#0F172A")
        c.create_polygon(bx + 12, by - 9, bx + 16, by - 20, bx + 5, by - 14, fill="#38BDF8", outline="#0F172A")
        c.create_oval(bx - r, by - r, bx + r, by + r, fill="#0F172A", outline="#38BDF8", width=2)
        c.create_line(bx, by - r, bx, by - r - 7, fill="#38BDF8", width=2)
        c.create_oval(bx - 3, by - r - 10, bx + 3, by - r - 4, fill="#7DD3FC", outline="")
        c.create_oval(bx - 7.5, by - 5, bx - 3.5, by + 1, fill="#FFFFFF", outline="")
        c.create_oval(bx + 3.5, by - 5, bx + 7.5, by + 1, fill="#FFFFFF", outline="")
        c.create_oval(bx - 6.5, by - 4, bx - 5, by - 2, fill="#38BDF8", outline="")
        c.create_oval(bx + 4.5, by - 4, bx + 6, by - 2, fill="#38BDF8", outline="")
        c.create_oval(bx - 12, by + 1, bx - 8, by + 4, fill="#FB7185", outline="")
        c.create_oval(bx + 8, by + 1, bx + 12, by + 4, fill="#FB7185", outline="")
        c.create_arc(bx - 5, by + 2, bx + 5, by + 9, start=200, extent=140, style="arc", outline="#FFFFFF", width=1.8)

        # Let Tkinter properly initialize color-key transparency FIRST before adding click-through
        try:
            win.wm_attributes("-transparentcolor", trans)
        except Exception:
            pass
        win.update_idletasks()
        win.deiconify()
        win.lift()

        try:
            import ctypes

            hwnd = ctypes.windll.user32.GetAncestor(win.winfo_id(), 2) or win.winfo_id()
            gwl_exstyle = -20
            style = ctypes.windll.user32.GetWindowLongW(hwnd, gwl_exstyle)
            # Preserve Tk's WS_EX_LAYERED color-key, only add click-through & no-activate
            ctypes.windll.user32.SetWindowLongW(hwnd, gwl_exstyle, style | 0x00000020 | 0x08000000)
        except Exception:
            pass

        self._buddy_win = win
        self._buddy_canvas = c

        def _tick() -> None:
            if not self._buddy_enabled or self._is_quitting or self._buddy_win is None:
                return
            try:
                tx = float(self.root.winfo_pointerx()) + 22.0
                ty = float(self.root.winfo_pointery()) - 54.0
                self._buddy_x += (tx - self._buddy_x) * 0.25
                self._buddy_y += (ty - self._buddy_y) * 0.25
                self._buddy_phase += 0.18
                bob = math.sin(self._buddy_phase) * 2.0
                self._buddy_win.geometry(f"+{int(self._buddy_x)}+{int(self._buddy_y + bob)}")
            except Exception:
                return
            self._buddy_after_id = self.root.after(45, _tick)

        self._buddy_after_id = self.root.after(45, _tick)

    def _toggle_cursor_buddy(self) -> None:
        self._buddy_enabled = not getattr(self, "_buddy_enabled", False)
        if self._buddy_enabled:
            self._create_buddy_win()
        else:
            self._destroy_buddy_win()
        self.buddy_btn.configure(
            text="✨ İkon: Açık" if self._buddy_enabled else "✨ İkon: Kapalı",
            text_color=ACCENT if self._buddy_enabled else TEXT_MUTED,
        )

    def _clear_live_overlay(self) -> None:
        vl = getattr(self._agent, "vega_live", None) if self._agent else None
        if vl is not None:
            vl.overlay.clear()

    def _emergency_stop_live(self) -> None:
        vl = getattr(self._agent, "vega_live", None) if self._agent else None
        if vl is not None:
            vl.trigger_emergency_stop("Arayüzden acil durduruldu")
        self._on_stop_active()

    def quit_app(self) -> None:
        if self._is_quitting:
            return
        self._is_quitting = True
        self._destroy_buddy_win()
        vl = getattr(self._agent, "vega_live", None) if self._agent else None
        if vl is not None:
            try:
                vl.stream.stop()
                vl.overlay.shutdown()
            except Exception:
                pass
        self.reactor.stop()

        async def _shutdown() -> None:
            if self._voice_iface:
                self._voice_iface.stop()
            if self._voice_task:
                self._voice_task.cancel()
                try:
                    await asyncio.wait_for(asyncio.gather(self._voice_task, return_exceptions=True), timeout=2.0)
                except Exception:
                    pass
            if self._telegram_bot:
                await self._telegram_bot.stop()
            if self._discord_bot:
                await self._discord_bot.stop()
            if self._scheduler:
                self._scheduler.shutdown()
            if self._browser_manager:
                await self._browser_manager.close()
            if self._loop:
                self._loop.stop()

        if self._loop and self._loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(_shutdown(), self._loop)
            try:
                fut.result(timeout=4)
            except Exception:
                pass

        if self._tray_icon:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def launch_desktop_app() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    )
    app = JarvisDesktopApp()
    app.run()


if __name__ == "__main__":
    launch_desktop_app()
