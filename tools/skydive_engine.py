"""K.A.I.R.O. Live Operator Engine (Skydive-style real-time desktop control & overlay).

Provides:
- Rolling in-memory live desktop frame buffer (privacy-first: zero disk persistence)
- Transparent always-on-top Windows overlay (circles, arrows, customizable HUD text)
- Speed modes ('default' / 'fastest') and configurable mouse speed
- Double-Esc emergency stop + user-input preemption (moving mouse yields control)
- Hybrid voice/text session state & usage time tracker
- Two-tier fast pre-action safety guard for risky desktop actions
"""

from __future__ import annotations

import collections
import io
import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from config import Settings

logger = logging.getLogger(__name__)

# Fast Tier-1 risky action keywords (Skydive-style real-time safeguard)
_TIER1_RISKY_ACTIONS = (
    "delete",
    "sil",
    "remove",
    "format",
    "shutdown",
    "kapat",
    "restart",
    "send",
    "gönder",
    "post",
    "paylaş",
    "purchase",
    "satın",
)


@dataclass
class OverlayCommand:
    kind: str  # "circle" | "text" | "arrow" | "clear" | "stop"
    payload: dict[str, Any] = field(default_factory=dict)


class ScreenOverlayManager:
    """Thread-safe transparent always-on-top overlay built with Tkinter on Windows."""

    def __init__(self) -> None:
        self._cmd_queue: queue.Queue[OverlayCommand] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._started = threading.Event()
        self._lock = threading.Lock()
        self._running = False
        self._active_items = 0

    def ensure_started(self) -> bool:
        with self._lock:
            if self._running and self._thread and self._thread.is_alive():
                return True
            self._running = True
            self._started.clear()
            self._thread = threading.Thread(target=self._run_loop, name="vega-overlay", daemon=True)
            self._thread.start()
        return self._started.wait(timeout=2.5)

    def _run_loop(self) -> None:
        try:
            import tkinter as tk
        except Exception as exc:
            logger.warning("Overlay Tkinter başlatılamadı: %s", exc)
            self._running = False
            self._started.set()
            return

        root = tk.Tk()
        root.title("K.A.I.R.O. Overlay")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        transparent_color = "#010203"
        root.configure(bg=transparent_color)
        try:
            root.wm_attributes("-transparentcolor", transparent_color)
        except Exception:
            try:
                root.attributes("-alpha", 0.85)
            except Exception:
                pass

        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        root.geometry(f"{sw}x{sh}+0+0")

        canvas = tk.Canvas(
            root,
            width=sw,
            height=sh,
            bg=transparent_color,
            highlightthickness=0,
            bd=0,
        )
        canvas.pack(fill="both", expand=True)

        # Realize window BEFORE applying 64-bit click-through Win32 styles
        root.update_idletasks()
        root.update()
        def _apply_click_through() -> None:
            try:
                import ctypes

                user32 = ctypes.windll.user32
                get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
                set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
                get_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
                get_long.restype = ctypes.c_longlong
                set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_longlong]
                set_long.restype = ctypes.c_longlong

                gwl_exstyle = -20
                ws_ex_layered = 0x00080000
                ws_ex_transparent = 0x00000020
                ws_ex_noactivate = 0x08000000
                ws_ex_toolwindow = 0x00000080
                flags = ws_ex_layered | ws_ex_transparent | ws_ex_noactivate | ws_ex_toolwindow
                swp_flags = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020

                hwnd_self = root.winfo_id()
                hwnd_parent = user32.GetParent(hwnd_self)
                for hwnd in {h for h in (hwnd_self, hwnd_parent) if h}:
                    style = get_long(hwnd, gwl_exstyle)
                    set_long(hwnd, gwl_exstyle, style | flags)
                    user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, swp_flags)
                    user32.SetLayeredWindowAttributes(hwnd, 0x00030201, 255, 0x00000001)
            except Exception as exc:
                logger.debug("Click-through flag uygulanamadı: %s", exc)

        _apply_click_through()

        # Start hidden so nothing covers the desktop when there are no active drawings
        overlay_visible = False
        try:
            root.withdraw()
        except Exception:
            overlay_visible = True

        expiry_ids: list[tuple[float, list[int]]] = []
        buddy_state: dict[str, Any] = {
            "enabled": False,
            "state": "idle",  # idle | thinking | acting | paused
            "x": float(sw // 2),
            "y": float(sh // 2),
            "bubble": "",
            "bubble_until": 0.0,
            "blink_until": 0.0,
            "next_blink": time.monotonic() + 3.0,
            "phase": 0.0,
            "items": [],
        }
        self._started.set()

        def _draw_buddy(now_t: float) -> None:
            import math

            for bid in buddy_state["items"]:
                try:
                    canvas.delete(bid)
                except Exception:
                    pass
            buddy_state["items"] = []

            if not buddy_state["enabled"]:
                return

            # Smoothly follow mouse cursor with gentle spring/lerp easing
            try:
                px = float(root.winfo_pointerx()) + 28.0
                py = float(root.winfo_pointery()) - 30.0
            except Exception:
                px, py = buddy_state["x"], buddy_state["y"]
            px = max(24.0, min(px, float(sw - 32)))
            py = max(28.0, min(py, float(sh - 32)))
            buddy_state["x"] += (px - buddy_state["x"]) * 0.24
            buddy_state["y"] += (py - buddy_state["y"]) * 0.24

            buddy_state["phase"] += 0.22
            bob = math.sin(buddy_state["phase"]) * 2.5
            bx = buddy_state["x"]
            by = buddy_state["y"] + bob

            st = buddy_state["state"]
            palette = {
                "idle": ("#0F172A", "#38BDF8", "#7DD3FC"),      # obsidian + sky blue
                "thinking": ("#1E1B4B", "#A78BFA", "#C4B5FD"),  # deep indigo + violet
                "acting": ("#064E3B", "#34D399", "#6EE7B7"),    # emerald + mint
                "paused": ("#451A03", "#FBBF24", "#FDE68A"),    # warm amber
            }
            fill_c, ring_c, glow_c = palette.get(st, palette["idle"])

            ids: list[int] = []
            r = 16
            # Soft outer halo ring
            ids.append(canvas.create_oval(bx - r - 4, by - r - 4, bx + r + 4, by + r + 4, outline=glow_c, width=1))
            # Cute mini ears / antennas
            ids.append(canvas.create_polygon(bx - 12, by - 9, bx - 16, by - 20, bx - 5, by - 14, fill=ring_c, outline=fill_c, width=1))
            ids.append(canvas.create_polygon(bx + 12, by - 9, bx + 16, by - 20, bx + 5, by - 14, fill=ring_c, outline=fill_c, width=1))
            # Rounded buddy body
            ids.append(canvas.create_oval(bx - r, by - r, bx + r, by + r, fill=fill_c, outline=ring_c, width=2))
            # Top tiny antenna dot
            ant_y = by - r - 7 + math.sin(buddy_state["phase"] * 1.4) * 1.5
            ids.append(canvas.create_line(bx, by - r, bx, ant_y, fill=ring_c, width=2))
            ids.append(canvas.create_oval(bx - 3, ant_y - 3, bx + 3, ant_y + 3, fill=glow_c, outline=""))

            # Natural blinking logic
            if now_t >= buddy_state["next_blink"]:
                buddy_state["blink_until"] = now_t + 0.14
                buddy_state["next_blink"] = now_t + 3.4
            is_blinking = now_t < buddy_state["blink_until"]

            # Eyes
            eye_y = by - 2
            if is_blinking or st == "paused":
                ids.append(canvas.create_line(bx - 8, eye_y, bx - 3, eye_y, fill="#FFFFFF", width=2))
                ids.append(canvas.create_line(bx + 3, eye_y, bx + 8, eye_y, fill="#FFFFFF", width=2))
            elif st == "acting":
                # Happy excited ^ ^ eyes
                ids.append(canvas.create_line(bx - 8, eye_y + 1, bx - 5.5, eye_y - 2, bx - 3, eye_y + 1, fill="#FFFFFF", width=2))
                ids.append(canvas.create_line(bx + 3, eye_y + 1, bx + 5.5, eye_y - 2, bx + 8, eye_y + 1, fill="#FFFFFF", width=2))
            else:
                ids.append(canvas.create_oval(bx - 7.5, eye_y - 3, bx - 3.5, eye_y + 3, fill="#FFFFFF", outline=""))
                ids.append(canvas.create_oval(bx + 3.5, eye_y - 3, bx + 7.5, eye_y + 3, fill="#FFFFFF", outline=""))
                # Eye sparkle dots
                ids.append(canvas.create_oval(bx - 6.5, eye_y - 2, bx - 5, eye_y - 0.5, fill=ring_c, outline=""))
                ids.append(canvas.create_oval(bx + 4.5, eye_y - 2, bx + 6, eye_y - 0.5, fill=ring_c, outline=""))

            # Rosy cheeks
            ids.append(canvas.create_oval(bx - 12, eye_y + 3, bx - 8, eye_y + 6, fill="#FB7185", outline=""))
            ids.append(canvas.create_oval(bx + 8, eye_y + 3, bx + 12, eye_y + 6, fill="#FB7185", outline=""))

            # Smile / expression mouth
            if st == "thinking":
                ids.append(canvas.create_oval(bx - 2, by + 5, bx + 2, by + 9, outline="#E2E8F0", width=1.5))
                # Orbiting thinking spark
                ang = buddy_state["phase"] * 1.8
                ox = bx + math.cos(ang) * (r + 7)
                oy = by + math.sin(ang) * (r + 7)
                ids.append(canvas.create_oval(ox - 3, oy - 3, ox + 3, oy + 3, fill="#FDE047", outline=""))
            else:
                ids.append(canvas.create_arc(bx - 5, by + 2, bx + 5, by + 9, start=200, extent=140, style="arc", outline="#FFFFFF", width=1.8))

            # Optional cute speech bubble
            if buddy_state["bubble"] and now_t < buddy_state["bubble_until"]:
                btxt = buddy_state["bubble"]
                tx = min(float(sw - 140), bx + 24)
                ty = max(18.0, by - 26)
                t_id = canvas.create_text(tx, ty, text=btxt, fill="#FFFFFF", font=("Segoe UI", 9, "bold"), anchor="w")
                bbox = canvas.bbox(t_id)
                if bbox:
                    bg_id = canvas.create_rectangle(
                        bbox[0] - 7, bbox[1] - 3, bbox[2] + 7, bbox[3] + 3,
                        fill="#0F172A", outline=ring_c, width=1.5,
                    )
                    canvas.tag_lower(bg_id, t_id)
                    ids.append(bg_id)
                ids.append(t_id)

            buddy_state["items"] = ids

        def _poll() -> None:
            now = time.monotonic()
            # Clean expired drawings (keeps buddy alive!)
            still_alive: list[tuple[float, list[int]]] = []
            for exp, ids in expiry_ids:
                if exp <= now:
                    for item_id in ids:
                        try:
                            canvas.delete(item_id)
                        except Exception:
                            pass
                else:
                    still_alive.append((exp, ids))
            expiry_ids[:] = still_alive
            self._active_items = len(expiry_ids)

            while True:
                try:
                    cmd = self._cmd_queue.get_nowait()
                except queue.Empty:
                    break

                if cmd.kind == "stop":
                    self._running = False
                    root.destroy()
                    return
                if cmd.kind == "clear":
                    for _exp, ids in expiry_ids:
                        for item_id in ids:
                            try:
                                canvas.delete(item_id)
                            except Exception:
                                pass
                    expiry_ids.clear()
                    self._active_items = 0
                    continue
                if cmd.kind == "buddy":
                    bp = cmd.payload
                    if bp.get("enabled") is not None:
                        buddy_state["enabled"] = bool(bp["enabled"])
                    if bp.get("state"):
                        buddy_state["state"] = str(bp["state"])
                    if bp.get("bubble") is not None:
                        buddy_state["bubble"] = str(bp["bubble"]).strip()[:60]
                        dur_b = max(0.8, min(float(bp.get("bubble_seconds", 3.5)), 20.0))
                        buddy_state["bubble_until"] = now + dur_b if buddy_state["bubble"] else 0.0
                    continue

                p = cmd.payload
                duration = float(p.get("duration_seconds", 8.0))
                exp_time = now + max(1.0, min(duration, 120.0))
                created: list[int] = []

                if cmd.kind == "circle":
                    cx = int(p.get("x", sw // 2))
                    cy = int(p.get("y", sh // 2))
                    r = max(12, int(p.get("radius", 48)))
                    color = str(p.get("color", "#00E5FF"))
                    label = str(p.get("label", "")).strip()
                    created.append(
                        canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=color, width=4)
                    )
                    created.append(
                        canvas.create_oval(cx - 5, cy - 5, cx + 5, cy + 5, fill=color, outline="")
                    )
                    if label:
                        tx = cx
                        ty = max(28, cy - r - 22)
                        txt_id = canvas.create_text(
                            tx, ty, text=label, fill="#FFFFFF", font=("Segoe UI", 12, "bold")
                        )
                        bbox = canvas.bbox(txt_id)
                        if bbox:
                            pad = 8
                            bg_id = canvas.create_rectangle(
                                bbox[0] - pad,
                                bbox[1] - 4,
                                bbox[2] + pad,
                                bbox[3] + 4,
                                fill="#0F172A",
                                outline=color,
                                width=2,
                            )
                            canvas.tag_lower(bg_id, txt_id)
                            created.append(bg_id)
                        created.append(txt_id)

                elif cmd.kind == "arrow":
                    x1 = int(p.get("x1", sw // 2 - 120))
                    y1 = int(p.get("y1", sh // 2 - 60))
                    x2 = int(p.get("x2", sw // 2))
                    y2 = int(p.get("y2", sh // 2))
                    color = str(p.get("color", "#F59E0B"))
                    label = str(p.get("label", "")).strip()
                    created.append(
                        canvas.create_line(
                            x1, y1, x2, y2, fill=color, width=4, arrow="last", arrowshape=(14, 16, 6)
                        )
                    )
                    if label:
                        txt_id = canvas.create_text(
                            x1, max(24, y1 - 18), text=label, fill="#FFFFFF", font=("Segoe UI", 11, "bold")
                        )
                        bbox = canvas.bbox(txt_id)
                        if bbox:
                            bg_id = canvas.create_rectangle(
                                bbox[0] - 6, bbox[1] - 3, bbox[2] + 6, bbox[3] + 3, fill="#0F172A", outline=color
                            )
                            canvas.tag_lower(bg_id, txt_id)
                            created.append(bg_id)
                        created.append(txt_id)

                elif cmd.kind == "text":
                    text = str(p.get("text", "")).strip()
                    tx = int(p.get("x", 32))
                    ty = int(p.get("y", 32))
                    fg = str(p.get("fg_color", "#F8FAFC"))
                    bg = str(p.get("bg_color", "#0F172A"))
                    border = str(p.get("border_color", "#38BDF8"))
                    font_size = max(10, min(28, int(p.get("font_size", 13))))
                    if text:
                        txt_id = canvas.create_text(
                            tx + 14,
                            ty + 10,
                            text=text,
                            fill=fg,
                            font=("Segoe UI", font_size, "bold"),
                            anchor="nw",
                            width=int(sw * 0.42),
                        )
                        bbox = canvas.bbox(txt_id)
                        if bbox:
                            bg_id = canvas.create_rectangle(
                                bbox[0] - 12,
                                bbox[1] - 8,
                                bbox[2] + 12,
                                bbox[3] + 8,
                                fill=bg,
                                outline=border,
                                width=2,
                            )
                            canvas.tag_lower(bg_id, txt_id)
                            created.append(bg_id)
                        created.append(txt_id)

                if created:
                    expiry_ids.append((exp_time, created))
                    self._active_items = len(expiry_ids)

            # Auto-hide fullscreen overlay whenever nothing is drawn so desktop clicks are NEVER blocked
            nonlocal overlay_visible
            should_show = bool(expiry_ids) or bool(buddy_state["enabled"])
            if should_show and not overlay_visible:
                try:
                    root.deiconify()
                    root.attributes("-topmost", True)
                    _apply_click_through()
                    overlay_visible = True
                except Exception:
                    pass
            elif not should_show and overlay_visible:
                try:
                    root.withdraw()
                    overlay_visible = False
                except Exception:
                    pass

            _draw_buddy(now)
            if self._running:
                root.after(33 if buddy_state["enabled"] else 60, _poll)

        root.after(33, _poll)
        root.mainloop()

    def set_buddy(
        self,
        enabled: bool | None = None,
        state: str | None = None,
        bubble: str | None = None,
        bubble_seconds: float = 3.5,
    ) -> bool:
        """No-op guard: buddy rendering lives on main Tk thread (64x64 window) to avoid Windows freeze."""
        return True

    def send(self, kind: str, **payload: Any) -> bool:
        if kind != "stop" and not self.ensure_started():
            return False
        self._cmd_queue.put(OverlayCommand(kind=kind, payload=payload))
        return True

    def clear(self) -> None:
        if self._running:
            self._cmd_queue.put(OverlayCommand(kind="clear"))

    def shutdown(self) -> None:
        if self._running:
            self._cmd_queue.put(OverlayCommand(kind="stop"))

    @property
    def active_items(self) -> int:
        return self._active_items


class LiveScreenStream:
    """Privacy-first rolling in-memory screen stream (never writes frames to disk)."""

    def __init__(self, max_frames: int = 12) -> None:
        self._buffer: collections.deque[dict[str, Any]] = collections.deque(maxlen=max_frames)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._fps: float = 2.0
        self._monitor: int = 1
        self._frames_captured: int = 0
        self._last_thumb_bytes: bytes | None = None
        self._running = False

    def start(self, fps: float = 2.0, monitor: int = 1) -> bool:
        self._fps = max(0.5, min(float(fps), 8.0))
        self._monitor = max(1, int(monitor))
        if self._running and self._thread and self._thread.is_alive():
            return True
        self._stop_event.clear()
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="vega-live-stream", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False

    def set_fps(self, fps: float) -> None:
        self._fps = max(0.5, min(float(fps), 8.0))

    def _compute_diff_pct(self, prev_bytes: bytes | None, curr_bytes: bytes) -> float:
        if not prev_bytes or len(prev_bytes) != len(curr_bytes):
            return 100.0
        try:
            import numpy as np

            a = np.frombuffer(prev_bytes, dtype=np.uint8)
            b = np.frombuffer(curr_bytes, dtype=np.uint8)
            diff = np.abs(a.astype(np.int16) - b.astype(np.int16))
            return round(float((diff > 12).mean() * 100.0), 2)
        except Exception:
            diff = sum(1 for a, b in zip(prev_bytes, curr_bytes) if abs(a - b) > 12)
            return round((diff / len(curr_bytes)) * 100.0, 2)

    def _loop(self) -> None:
        try:
            import mss
            from PIL import Image
            from tools.vision_gui_tools import ensure_dpi_aware, get_active_window_title

            ensure_dpi_aware()
        except Exception as exc:
            self._last_error = str(exc)
            logger.warning("Canlı ekran akışı başlatılamadı (mss/PIL): %s", exc)
            self._running = False
            return

        with mss.mss() as sct:
            while not self._stop_event.is_set():
                t0 = time.perf_counter()
                try:
                    mon_idx = min(self._monitor, len(sct.monitors) - 1)
                    mon = sct.monitors[mon_idx]
                    raw = sct.grab(mon)
                    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                    thumb = img.resize((64, 36)).convert("L").tobytes()
                    changed_pct = self._compute_diff_pct(self._last_thumb_bytes, thumb)
                    self._last_thumb_bytes = thumb

                    # Encode compact JPEG strictly in RAM (never written to disk)
                    preview = img.copy()
                    preview.thumbnail((1024, 576))
                    buf = io.BytesIO()
                    preview.save(buf, format="JPEG", quality=66)
                    frame_info = {
                        "ts": time.time(),
                        "size": raw.size,
                        "preview_size": preview.size,
                        "origin": (int(mon["left"]), int(mon["top"])),
                        "active_window": get_active_window_title(),
                        "changed_pct": changed_pct,
                        "jpeg_bytes": buf.getvalue(),
                    }
                    with self._lock:
                        self._buffer.append(frame_info)
                        self._frames_captured += 1
                    self._last_error = ""
                except Exception as exc:
                    self._last_error = str(exc)
                    logger.debug("Live frame yakalama hatası: %s", exc)

                interval = 1.0 / max(0.5, self._fps)
                elapsed = time.perf_counter() - t0
                wait_time = max(0.05, interval - elapsed)
                self._stop_event.wait(wait_time)

        self._running = False

    def capture_once_sync(self, monitor: int | None = None) -> dict[str, Any] | None:
        """Immediate synchronous RAM capture fallback when background stream is cold or stale."""
        try:
            import mss
            from PIL import Image
            from tools.vision_gui_tools import ensure_dpi_aware, get_active_window_title

            ensure_dpi_aware()
            with mss.mss() as sct:
                target = monitor if monitor is not None else self._monitor
                mon_idx = min(max(0, target), len(sct.monitors) - 1)
                mon = sct.monitors[mon_idx]
                raw = sct.grab(mon)
                img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                thumb = img.resize((64, 36)).convert("L").tobytes()
                changed_pct = self._compute_diff_pct(self._last_thumb_bytes, thumb)
                self._last_thumb_bytes = thumb
                preview = img.copy()
                preview.thumbnail((1024, 576))
                masked_pw = 0
                try:
                    from tools.ecosystem_upgrades import mask_password_regions

                    preview, masked_pw = mask_password_regions(
                        preview, origin=(int(mon["left"]), int(mon["top"]))
                    )
                except Exception:
                    masked_pw = 0
                buf = io.BytesIO()
                preview.save(buf, format="JPEG", quality=66)
                frame_info = {
                    "ts": time.time(),
                    "size": raw.size,
                    "preview_size": preview.size,
                    "origin": (int(mon["left"]), int(mon["top"])),
                    "active_window": get_active_window_title(),
                    "changed_pct": changed_pct,
                    "password_boxes_masked": masked_pw,
                    "jpeg_bytes": buf.getvalue(),
                }
                with self._lock:
                    self._buffer.append(frame_info)
                    self._frames_captured += 1
                self._last_error = ""
                return frame_info
        except Exception as exc:
            self._last_error = str(exc)
            logger.debug("Sync fallback capture hatası: %s", exc)
            return None

    def latest_frame(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._buffer[-1]) if self._buffer else None

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def frames_captured(self) -> int:
        return self._frames_captured

    @property
    def fps(self) -> float:
        return self._fps

    @property
    def last_error(self) -> str:
        return getattr(self, "_last_error", "")


class VegaLiveController:
    """Central runtime state for Skydive-style live control, speed modes & double-Esc safety."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.overlay = ScreenOverlayManager()
        self.stream = LiveScreenStream(max_frames=12)
        self.speed_mode: str = "default"  # "default" | "fastest"
        self.mouse_speed: float = 1.0  # 0.2 (yavaş/takip) .. 2.5 (maks hız)
        self.input_mode: str = "hybrid"  # "voice" | "text" | "hybrid"
        self.teacher_mode: bool = False  # "Bana Göster" mode: highlight on screen without clicking
        self.review_pause_seconds: float = 2.0
        self.privacy_mode: bool = True  # Live frames/audio kept strictly in RAM
        self.abort_event = threading.Event()
        self.paused_for_user = False
        self.session_started_at = time.time()
        # Smart idle-pause usage tracker (unlike Skydive, timer pauses when user is silent/idle)
        self.idle_timeout_seconds: float = 30.0
        self._last_activity_ts: float = time.time()
        self._active_seconds: float = 0.0
        self._last_tick_ts: float = time.time()
        self._last_esc_time = 0.0
        self._esc_listener_started = False
        self._expected_cursor: tuple[int, int] | None = None
        self._safety_flags: list[dict[str, Any]] = []
        self._checklist_items: list[dict[str, Any]] = []
        self._last_diagram: dict[str, Any] | None = None
        self._start_double_esc_listener()

    def _start_double_esc_listener(self) -> None:
        if self._esc_listener_started:
            return
        self._esc_listener_started = True

        def _on_esc() -> None:
            now = time.monotonic()
            if now - self._last_esc_time <= 1.0:
                self.trigger_emergency_stop("Çift Esc algılandı")
            self._last_esc_time = now

        try:
            import keyboard  # type: ignore

            keyboard.add_hotkey("esc", _on_esc, suppress=False)
            logger.info("K.A.I.R.O. çift Esc acil durdurma dinleyicisi aktif.")
        except Exception:
            logger.debug("Global Esc dinleyicisi için 'keyboard' kullanılamıyor; fare köşe FAILSAFE aktif.")

    def trigger_emergency_stop(self, reason: str = "Kullanıcı durdurma talebi") -> dict[str, Any]:
        self.abort_event.set()
        self.stream.stop()
        self.overlay.clear()
        self.overlay.send(
            "text",
            text=f"K.A.I.R.O. DURDURULDU: {reason}",
            x=28,
            y=28,
            bg_color="#7F1D1D",
            fg_color="#FFFFFF",
            border_color="#EF4444",
            duration_seconds=4.0,
        )
        return {"ok": True, "aborted": True, "reason": reason}

    def reset_stop(self) -> dict[str, Any]:
        self.abort_event.clear()
        self.paused_for_user = False
        return {"ok": True, "aborted": False, "paused_for_user": False}

    def get_latest_frame_data_url(
        self,
        auto_start: bool = True,
        max_wait_seconds: float = 1.2,
        max_age_seconds: float = 3.0,
    ) -> tuple[str | None, float]:
        """Return latest fresh desktop frame as a JPEG data URL strictly from RAM (zero disk writes)."""
        import base64

        if self.abort_event.is_set():
            return None, 0.0
        if auto_start and not self.stream.is_running:
            fps = 6.0 if self.speed_mode == "fastest" else 2.0
            self.stream.start(fps=fps, monitor=1)

        deadline = time.monotonic() + max(0.0, max_wait_seconds)
        frame = self.stream.latest_frame()
        while (frame is None or (time.time() - float(frame.get("ts", 0.0)) > max_age_seconds)) and time.monotonic() < deadline:
            time.sleep(0.08)
            frame = self.stream.latest_frame()

        # Immediate synchronous fallback if background stream hasn't delivered a fresh frame
        is_stale = frame is not None and (time.time() - float(frame.get("ts", 0.0)) > max_age_seconds)
        if frame is None or is_stale:
            fresh = self.stream.capture_once_sync()
            if fresh is not None:
                frame = fresh

        if not frame or not frame.get("jpeg_bytes"):
            return None, 0.0

        b64 = base64.b64encode(frame["jpeg_bytes"]).decode("ascii")
        return f"data:image/jpeg;base64,{b64}", float(frame.get("changed_pct", 0.0))

    def record_agent_cursor(self, x: int, y: int) -> None:
        self._expected_cursor = (int(x), int(y))
        self._expected_cursor_ts = time.monotonic()

    def reset_cursor_tracking(self) -> None:
        """Clear stale cursor expectation so a new prompt/action batch never self-blocks."""
        self._expected_cursor = None
        self._expected_cursor_ts = 0.0
        self.paused_for_user = False

    def check_user_preemption(self, threshold_px: int = 140, max_age_seconds: float = 8.0) -> bool:
        """If user moved mouse away shortly after agent's last move, yield immediately."""
        if self._expected_cursor is None:
            return False
        last_ts = getattr(self, "_expected_cursor_ts", 0.0)
        if last_ts <= 0.0 or (time.monotonic() - last_ts) > max_age_seconds:
            self._expected_cursor = None
            return False
        try:
            import pyautogui

            cx, cy = pyautogui.position()
            ex, ey = self._expected_cursor
            dist = ((cx - ex) ** 2 + (cy - ey) ** 2) ** 0.5
            if dist > threshold_px:
                self.paused_for_user = True
                return True
        except Exception:
            pass
        return False

    def tier1_safety_check(self, action_text: str) -> dict[str, Any]:
        """Fast Tier-1 check before executing an action."""
        low = str(action_text).lower()
        for kw in _TIER1_RISKY_ACTIONS:
            if kw in low:
                event = {"ts": time.time(), "keyword": kw, "summary": action_text[:140]}
                self._safety_flags.append(event)
                self._safety_flags = self._safety_flags[-50:]
                return {
                    "flagged": True,
                    "keyword": kw,
                    "review_pause_seconds": self.review_pause_seconds,
                    "message": f"Riskli işlem algılandı ('{kw}'). Güvenlik için {self.review_pause_seconds} sn bekleniyor.",
                }
        return {"flagged": False}

    def record_activity(self) -> None:
        """Advance smart active timer only when user/agent wasn't idle beyond timeout."""
        now = time.time()
        gap = max(0.0, now - self._last_tick_ts)
        if (now - self._last_activity_ts) <= self.idle_timeout_seconds:
            self._active_seconds += min(gap, self.idle_timeout_seconds)
        self._last_activity_ts = now
        self._last_tick_ts = now

    def is_idle_paused(self) -> bool:
        return (time.time() - self._last_activity_ts) > self.idle_timeout_seconds

    def classify_utterance_intent(self, text: str) -> dict[str, Any]:
        """Distinguish direct AI commands vs room side-talk vs quick confirmations (zero-token)."""
        raw = (text or "").strip()
        low = raw.lower()
        if not raw:
            return {"intent": "silence", "directed_to_ai": False, "confidence": 1.0}

        confirm_words = ("tamam gönder", "evet gönder", "onayla", "uygula", "şak", "haydi yap", "başla", "gönder")
        if any(cw in low for cw in confirm_words) and len(raw.split()) <= 4:
            return {"intent": "confirm_action", "directed_to_ai": True, "confidence": 0.92}

        ai_markers = (
            "kairo", "nova", "jarvis", "bana göster", "ekranı", "aç", "kapat", "yaz", "tıkla",
            "çiz", "şema", "listele", "kaydet", "öğren", "bul", "ara", "özetle", "nasıl", "nerede",
        )
        side_talk_markers = ("bence de", "vallahi", "kanka", "abi neyse", "dün akşam", "kahve al", "şaka maka")
        if any(st in low for st in side_talk_markers) and not any(m in low for m in ("kairo", "nova", "jarvis")):
            return {"intent": "side_talk", "directed_to_ai": False, "confidence": 0.78}
        if any(m in low for m in ai_markers) or raw.endswith("?"):
            kind = "question" if raw.endswith("?") else "command"
            return {"intent": kind, "directed_to_ai": True, "confidence": 0.86}
        return {"intent": "side_talk", "directed_to_ai": False, "confidence": 0.55}

    def build_live_diagram(self, text: str, title: str = "Canlı Akış Şeması") -> dict[str, Any]:
        """Convert spoken/typed notes into a clean Mermaid flowchart definition (zero-token)."""
        import re as _re

        self.record_activity()
        raw = (text or "").strip()
        if not raw:
            return {"ok": False, "error": "Şema için metin boş olamaz."}
        # Split on arrows, semicolons, newlines, numbered steps, or Turkish sequence words
        parts = _re.split(r"(?:->|→|;|\n+|\s+sonra\s+|\s+ardından\s+|\s+daha sonra\s+|\s+ve son olarak\s+)", raw, flags=_re.IGNORECASE)
        nodes = [p.strip(" .-•\t0123456789)") for p in parts if p.strip(" .-•\t0123456789)")]
        if not nodes:
            nodes = [raw[:80]]
        nodes = nodes[:10]

        mermaid_lines = ["flowchart LR"]
        for i, label in enumerate(nodes):
            safe = label.replace('"', "'").replace("[", "(").replace("]", ")")[:48]
            mermaid_lines.append(f'    N{i}["{i + 1}. {safe}"]')
            if i > 0:
                mermaid_lines.append(f"    N{i - 1} --> N{i}")

        result = {
            "ok": True,
            "title": title.strip() or "Canlı Akış Şeması",
            "nodes": nodes,
            "mermaid": "\n".join(mermaid_lines),
            "node_count": len(nodes),
            "ts": time.time(),
        }
        self._last_diagram = result
        return result

    def set_mode(
        self,
        speed_mode: str | None = None,
        mouse_speed: float | None = None,
        input_mode: str | None = None,
        teacher_mode: bool | None = None,
        review_pause_seconds: float | None = None,
    ) -> dict[str, Any]:
        self.record_activity()
        if speed_mode is not None:
            sm = speed_mode.strip().lower()
            if sm not in {"default", "fastest"}:
                return {"ok": False, "error": "speed_mode 'default' veya 'fastest' olmalı."}
            self.speed_mode = sm
            self.stream.set_fps(6.0 if sm == "fastest" else 2.0)
        if mouse_speed is not None:
            self.mouse_speed = max(0.2, min(float(mouse_speed), 2.5))
        if input_mode is not None:
            im = input_mode.strip().lower()
            if im not in {"voice", "text", "hybrid"}:
                return {"ok": False, "error": "input_mode 'voice', 'text' veya 'hybrid' olmalı."}
            self.input_mode = im
        if teacher_mode is not None:
            self.teacher_mode = bool(teacher_mode)
        if review_pause_seconds is not None:
            self.review_pause_seconds = max(0.0, min(float(review_pause_seconds), 10.0))
        return self.status()

    def status(self) -> dict[str, Any]:
        now = time.time()
        uptime_min = round((now - self.session_started_at) / 60.0, 1)
        idle_paused = self.is_idle_paused()
        if not idle_paused:
            gap = max(0.0, now - self._last_tick_ts)
            self._active_seconds += min(gap, self.idle_timeout_seconds)
            self._last_tick_ts = now
        return {
            "ok": True,
            "assistant": "K.A.I.R.O.",
            "speed_mode": self.speed_mode,
            "mouse_speed": self.mouse_speed,
            "input_mode": self.input_mode,
            "teacher_mode": self.teacher_mode,
            "live_stream_running": self.stream.is_running,
            "live_stream_fps": self.stream.fps,
            "frames_in_ram": self.stream.frames_captured,
            "privacy_ram_only": self.privacy_mode,
            "overlay_active_items": self.overlay.active_items,
            "aborted": self.abort_event.is_set(),
            "paused_for_user": self.paused_for_user,
            "review_pause_seconds": self.review_pause_seconds,
            "safety_flags_count": len(self._safety_flags),
            "session_minutes": uptime_min,
            "active_seconds": round(self._active_seconds, 1),
            "idle_paused": idle_paused,
            "idle_timeout_seconds": self.idle_timeout_seconds,
            "checklist_count": len(self._checklist_items),
            "has_live_diagram": self._last_diagram is not None,
            "emergency_stop": "Çift Esc (1 sn içinde) veya fareyi sol üst köşeye çekme",
        }


def register_skydive_tools(registry: Any, settings: Settings) -> VegaLiveController:
    """Register Skydive-style live control, overlay & safety tools."""
    controller = VegaLiveController(settings)

    def live_stream_control(action: str = "status", fps: float = 2.0, monitor: int = 1) -> dict[str, Any]:
        act = action.strip().lower()
        if act == "start":
            ok = controller.stream.start(fps=fps, monitor=monitor)
            return {"ok": ok, "running": controller.stream.is_running, "fps": controller.stream.fps}
        if act == "stop":
            controller.stream.stop()
            return {"ok": True, "running": False}
        if act == "latest":
            frame = controller.stream.latest_frame()
            if not frame:
                return {"ok": False, "error": "Canlı akış henüz kare üretmedi. Önce 'start' çağırın."}
            return {
                "ok": True,
                "ts": frame["ts"],
                "size": frame["size"],
                "changed_pct": frame["changed_pct"],
                "ram_bytes": len(frame["jpeg_bytes"]),
                "privacy": "RAM-only (diske kaydedilmez)",
            }
        return controller.status()

    def overlay_circle(
        x: int,
        y: int,
        radius: int = 48,
        color: str = "#00E5FF",
        label: str = "",
        duration_seconds: float = 8.0,
    ) -> dict[str, Any]:
        ok = controller.overlay.send(
            "circle",
            x=x,
            y=y,
            radius=radius,
            color=color,
            label=label,
            duration_seconds=duration_seconds,
        )
        return {"ok": ok, "kind": "circle", "x": x, "y": y, "label": label}

    def overlay_arrow(
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        color: str = "#F59E0B",
        label: str = "",
        duration_seconds: float = 8.0,
    ) -> dict[str, Any]:
        ok = controller.overlay.send(
            "arrow",
            x1=x1,
            y1=y1,
            x2=x2,
            y2=y2,
            color=color,
            label=label,
            duration_seconds=duration_seconds,
        )
        return {"ok": ok, "kind": "arrow", "label": label}

    def overlay_text(
        text: str,
        x: int = 32,
        y: int = 32,
        bg_color: str = "#0F172A",
        fg_color: str = "#F8FAFC",
        border_color: str = "#38BDF8",
        font_size: int = 13,
        duration_seconds: float = 8.0,
    ) -> dict[str, Any]:
        ok = controller.overlay.send(
            "text",
            text=text,
            x=x,
            y=y,
            bg_color=bg_color,
            fg_color=fg_color,
            border_color=border_color,
            font_size=font_size,
            duration_seconds=duration_seconds,
        )
        return {"ok": ok, "kind": "text", "text": text, "bg_color": bg_color, "fg_color": fg_color}

    def overlay_clear() -> dict[str, Any]:
        controller.overlay.clear()
        return {"ok": True, "cleared": True}

    def set_live_mode(
        speed_mode: str | None = None,
        mouse_speed: float | None = None,
        input_mode: str | None = None,
        review_pause_seconds: float | None = None,
    ) -> dict[str, Any]:
        return controller.set_mode(
            speed_mode=speed_mode,
            mouse_speed=mouse_speed,
            input_mode=input_mode,
            review_pause_seconds=review_pause_seconds,
        )

    def emergency_stop(action: str = "stop", reason: str = "Kullanıcı durdurma talebi") -> dict[str, Any]:
        if action.strip().lower() == "reset":
            return controller.reset_stop()
        return controller.trigger_emergency_stop(reason=reason)

    registry.register(
        name="vega_live_stream",
        description=(
            "Ekranı diske kaydetmeden RAM'de canlı olarak izleyen düşük gecikmeli video akışını "
            "başlatır/durdurur veya son kare değişim yüzdesini verir (Skydive gizlilik öncelikli akış)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["start", "stop", "latest", "status"], "default": "status"},
                "fps": {"type": "number", "default": 2.0},
                "monitor": {"type": "integer", "default": 1},
            },
        },
        handler=live_stream_control,
    )

    registry.register(
        name="vega_overlay_circle",
        description=(
            "Kullanıcıya öğretmek veya yönlendirmek için ekranda şeffaf bir katman (overlay) üzerinde "
            "(x, y) noktasını daire içine alır ve isteğe bağlı etiket gösterir."
        ),
        parameters={
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "radius": {"type": "integer", "default": 48},
                "color": {"type": "string", "default": "#00E5FF"},
                "label": {"type": "string", "default": ""},
                "duration_seconds": {"type": "number", "default": 8.0},
            },
            "required": ["x", "y"],
        },
        handler=overlay_circle,
    )

    registry.register(
        name="vega_overlay_arrow",
        description="Ekran üstü şeffaf katmanda (x1, y1)'den (x2, y2)'ye yönlendirici ok çizer.",
        parameters={
            "type": "object",
            "properties": {
                "x1": {"type": "integer"},
                "y1": {"type": "integer"},
                "x2": {"type": "integer"},
                "y2": {"type": "integer"},
                "color": {"type": "string", "default": "#F59E0B"},
                "label": {"type": "string", "default": ""},
                "duration_seconds": {"type": "number", "default": 8.0},
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
        handler=overlay_arrow,
    )

    registry.register(
        name="vega_overlay_text",
        description=(
            "Ekran üstü şeffaf katmanda arka plan ve metin rengi özelleştirilebilir bilgi/yanıt kutusu gösterir."
        ),
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "x": {"type": "integer", "default": 32},
                "y": {"type": "integer", "default": 32},
                "bg_color": {"type": "string", "default": "#0F172A"},
                "fg_color": {"type": "string", "default": "#F8FAFC"},
                "border_color": {"type": "string", "default": "#38BDF8"},
                "font_size": {"type": "integer", "default": 13},
                "duration_seconds": {"type": "number", "default": 8.0},
            },
            "required": ["text"],
        },
        handler=overlay_text,
    )

    registry.register(
        name="vega_overlay_clear",
        description="Ekrandaki tüm V.E.G.A. overlay çizimlerini ve metin kutularını temizler.",
        parameters={"type": "object", "properties": {}},
        handler=overlay_clear,
    )

    registry.register(
        name="vega_set_live_mode",
        description=(
            "V.E.G.A. canlı operatör hız modunu ('default' veya 'fastest'), fare hızını (0.2-2.5), "
            "girdi modunu ('voice', 'text', 'hybrid') ve riskli işlem onay bekleme süresini ayarlar."
        ),
        parameters={
            "type": "object",
            "properties": {
                "speed_mode": {"type": "string", "enum": ["default", "fastest"]},
                "mouse_speed": {"type": "number"},
                "input_mode": {"type": "string", "enum": ["voice", "text", "hybrid"]},
                "review_pause_seconds": {"type": "number"},
            },
        },
        handler=set_live_mode,
    )

    registry.register(
        name="vega_emergency_stop",
        description="Canlı ekran akışını ve tüm eylemleri acil olarak durdurur veya durdurma kilidini sıfırlar.",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["stop", "reset"], "default": "stop"},
                "reason": {"type": "string", "default": "Kullanıcı durdurma talebi"},
            },
        },
        handler=emergency_stop,
    )

    def cursor_buddy(
        enabled: bool | None = None,
        state: str = "idle",
        bubble: str = "",
        bubble_seconds: float = 3.5,
    ) -> dict[str, Any]:
        ok = controller.overlay.set_buddy(
            enabled=enabled,
            state=state,
            bubble=bubble,
            bubble_seconds=bubble_seconds,
        )
        return {"ok": ok, "enabled": enabled, "state": state, "bubble": bubble}

    registry.register(
        name="vega_cursor_buddy",
        description=(
            "Fare imlecini yumuşakça takip eden tatlı K.A.I.R.O. ikonunu açar/kapatır, ruh halini "
            "('idle', 'thinking', 'acting', 'paused') değiştirir ve yanında kısa konuşma balonu gösterir."
        ),
        parameters={
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean"},
                "state": {"type": "string", "enum": ["idle", "thinking", "acting", "paused"], "default": "idle"},
                "bubble": {"type": "string", "default": ""},
                "bubble_seconds": {"type": "number", "default": 3.5},
            },
        },
        handler=cursor_buddy,
    )

    async def guide_to_text(
        query: str,
        label: str = "",
        monitor: int = 1,
        lang: str = "tr",
        duration_seconds: float = 10.0,
        color: str = "#38BDF8",
    ) -> dict[str, Any]:
        """'Bana Göster' (Teacher Mode): find text via Windows 11 OCR and circle it on screen without clicking."""
        controller.record_activity()
        q = (query or "").strip()
        if not q:
            return {"ok": False, "error": "Ekranda gösterilecek metin boş olamaz."}
        if "screen_ocr_find_text" not in registry.list_names():
            return {"ok": False, "error": "OCR aracı (screen_ocr_find_text) yüklü değil."}
        ocr_res = await registry.execute(
            "screen_ocr_find_text",
            {"query": q, "click_match": False, "monitor": monitor, "lang": lang},
        )
        matches = ocr_res.get("matches") or []
        if not ocr_res.get("ok") or not matches:
            return {"ok": False, "error": f"Ekranda '{q}' bulunamadı.", "ocr": ocr_res}
        top = matches[0]
        cx, cy = int(top["x"]), int(top["y"])
        tag = label.strip() or f"Buraya tıkla: {top.get('text', q)}"
        ok = controller.overlay.send(
            "circle",
            x=cx,
            y=cy,
            radius=44,
            color=color,
            label=tag,
            duration_seconds=duration_seconds,
        )
        return {
            "ok": ok,
            "mode": "teacher_highlight_only",
            "clicked": False,
            "highlighted": {"x": cx, "y": cy, "text": top.get("text", q), "label": tag},
            "total_matches": len(matches),
        }

    def overlay_checklist(
        items: str,
        title: str = "K.A.I.R.O. Planı",
        done_indices: str = "",
        x: int = 28,
        y: int = 72,
        duration_seconds: float = 25.0,
    ) -> dict[str, Any]:
        """Display a live floating task checklist on the screen corner (Skydive Illustrator-style)."""
        controller.record_activity()
        raw_items = [p.strip() for p in items.replace("\n", ";").split(";") if p.strip()]
        if not raw_items:
            return {"ok": False, "error": "Liste öğesi boş olamaz."}
        done_set: set[int] = set()
        for tok in done_indices.replace(" ", ",").split(","):
            if tok.strip().isdigit():
                done_set.add(int(tok.strip()))
        structured = [
            {"index": i + 1, "text": txt, "done": (i + 1) in done_set}
            for i, txt in enumerate(raw_items[:12])
        ]
        controller._checklist_items = structured
        lines = [title.strip() or "K.A.I.R.O. Planı"]
        for it in structured:
            mark = "✓" if it["done"] else "○"
            lines.append(f"{mark} {it['index']}. {it['text']}")
        ok = controller.overlay.send(
            "text",
            text="\n".join(lines),
            x=x,
            y=y,
            bg_color="#0F172A",
            fg_color="#F8FAFC",
            border_color="#34D399",
            font_size=12,
            duration_seconds=duration_seconds,
        )
        return {"ok": ok, "title": title, "items": structured}

    def live_diagram(text: str, title: str = "Canlı Akış Şeması") -> dict[str, Any]:
        return controller.build_live_diagram(text=text, title=title)

    def classify_utterance(text: str) -> dict[str, Any]:
        return {"ok": True, **controller.classify_utterance_intent(text)}

    registry.register(
        name="vega_guide_to_text",
        description=(
            "'Bana Göster' öğretmen modu: fareyi hareket ettirmeden veya tıklamadan ekranda belirtilen "
            "metin/butonu Windows 11 OCR ile bulup şeffaf katmanda daire içine alarak gösterir."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Ekranda işaretlenecek metin veya buton adı"},
                "label": {"type": "string", "default": ""},
                "monitor": {"type": "integer", "default": 1},
                "lang": {"type": "string", "default": "tr"},
                "duration_seconds": {"type": "number", "default": 10.0},
            },
            "required": ["query"],
        },
        handler=guide_to_text,
    )

    registry.register(
        name="vega_overlay_checklist",
        description=(
            "Ekranın köşesinde şeffaf, tıklanabilir olmayan canlı görev listesi gösterir; tamamlanan "
            "maddelerin yanına tik (✓) atar (Skydive Illustrator/plan rehberi gibi)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "items": {"type": "string", "description": "';' veya satır sonu ile ayrılmış adımlar"},
                "title": {"type": "string", "default": "K.A.I.R.O. Planı"},
                "done_indices": {"type": "string", "default": "", "description": "Tamamlanan madde numaraları, ör: '1,2'"},
                "duration_seconds": {"type": "number", "default": 25.0},
            },
            "required": ["items"],
        },
        handler=overlay_checklist,
    )

    registry.register(
        name="vega_live_diagram",
        description="Konuşulan veya yazılan adımları/fikirleri anında Mermaid akış şemasına dönüştürür (0 token).",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Akış veya anlatım metni"},
                "title": {"type": "string", "default": "Canlı Akış Şeması"},
            },
            "required": ["text"],
        },
        handler=live_diagram,
    )

    registry.register(
        name="vega_classify_utterance",
        description=(
            "Konuşmanın doğrudan yapay zekâya komut/soru mu, odadaki yan sohbet mi, yoksa hızlı onay "
            "('gönder', 'onayla', 'şak') mı olduğunu ayırır."
        ),
        parameters={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        handler=classify_utterance,
    )

    return controller
