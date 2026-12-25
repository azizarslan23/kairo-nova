"""Sleek, minimal, modern top-center Dynamic Island status pill for K.A.I.R.O.

Fixes Windows 11 Tkinter transparentcolor black-rectangle bug by using:
- Native DWM rounded corners (DWMWA_WINDOW_CORNER_PREFERENCE = DWMWCP_ROUND)
- Clean solid dark-glass fill (#0B1120) with LWA_ALPHA (no colorkey artifacts!)
- 64-bit Win32 click-through + no-activate (never blocks clicks or steals focus)
- Compact pill (250x34 px) centered near top of screen; auto-hides when idle
"""

from __future__ import annotations

import logging
import math
import queue
import threading
import time
from typing import Any

logger = logging.getLogger("kairo.island")

_THEMES: dict[str, tuple[str, str, str]] = {
    # (dot_color, border_color, text_color)
    "idle": ("#38BDF8", "#1E293B", "#CBD5E1"),
    "running": ("#FBBF24", "#38BDF8", "#F8FAFC"),
    "done": ("#10B981", "#10B981", "#ECFDF5"),
    "stopped": ("#F59E0B", "#F59E0B", "#FEF3C7"),
    "error": ("#EF4444", "#EF4444", "#FEF2F2"),
}


class TopStatusIsland:
    """Thread-safe sleek rounded status pill at the top center of the Windows desktop."""

    def __init__(self, width: int = 250, height: int = 34, top_margin: int = 8) -> None:
        self._width = width
        self._height = height
        self._top_margin = top_margin
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._running = False

    def ensure_started(self) -> bool:
        with self._lock:
            if self._running and self._thread and self._thread.is_alive():
                return True
            self._running = True
            self._thread = threading.Thread(target=self._run_loop, name="kairo-top-island", daemon=True)
            self._thread.start()
            return True

    def show_state(
        self,
        state: str,
        text: str,
        auto_hide_seconds: float | None = None,
    ) -> None:
        """Update pill state: 'running' | 'done' | 'stopped' | 'error' | 'hide'."""
        if state == "hide":
            if self._running:
                self._queue.put({"kind": "hide"})
            return
        self.ensure_started()
        self._queue.put(
            {
                "kind": "state",
                "state": state,
                "text": str(text or "").strip()[:30],
                "auto_hide_seconds": auto_hide_seconds,
            }
        )

    def update_text(self, text: str) -> None:
        if self._running:
            self._queue.put({"kind": "text", "text": str(text or "").strip()[:30]})

    def shutdown(self) -> None:
        if self._running:
            self._queue.put({"kind": "stop"})

    def _run_loop(self) -> None:
        try:
            import tkinter as tk
        except Exception as exc:
            logger.debug("TopStatusIsland Tkinter başlatılamadı: %s", exc)
            self._running = False
            return

        bg_fill = "#0B1120"
        root = tk.Tk()
        root.title("K.A.I.R.O. Status Island")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg=bg_fill)

        w, h = self._width, self._height
        sw = root.winfo_screenwidth()
        x_pos = max(0, (sw - w) // 2)
        y_pos = self._top_margin
        root.geometry(f"{w}x{h}+{x_pos}+{y_pos}")

        canvas = tk.Canvas(root, width=w, height=h, bg=bg_fill, highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)

        root.update_idletasks()
        root.update()

        def _apply_win32_style() -> None:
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
                lwa_alpha = 0x00000002

                dwmapi = getattr(ctypes.windll, "dwmapi", None)
                hwnd_self = root.winfo_id()
                hwnd_parent = user32.GetParent(hwnd_self)
                for hwnd in {h_id for h_id in (hwnd_self, hwnd_parent) if h_id}:
                    style = get_long(hwnd, gwl_exstyle)
                    set_long(hwnd, gwl_exstyle, style | flags)
                    # Pure alpha blending (94%) — NO colorkey, zero black rectangle artifacts!
                    user32.SetLayeredWindowAttributes(hwnd, 0, 240, lwa_alpha)
                    user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, swp_flags)
                    # Native Windows 11 crisp rounded corners (DWMWCP_ROUND = 2)
                    if dwmapi is not None:
                        corner_pref = ctypes.c_int(2)
                        dwmapi.DwmSetWindowAttribute(
                            ctypes.c_void_p(hwnd),
                            33,  # DWMWA_WINDOW_CORNER_PREFERENCE
                            ctypes.byref(corner_pref),
                            ctypes.sizeof(corner_pref),
                        )
            except Exception:
                pass

        _apply_win32_style()
        root.withdraw()

        st = {
            "visible": False,
            "state": "idle",
            "text": "K.A.I.R.O. hazır",
            "started_at": time.monotonic(),
            "hide_at": 0.0,
            "phase": 0.0,
        }

        def _render() -> None:
            canvas.delete("all")
            dot_c, border_c, text_c = _THEMES.get(st["state"], _THEMES["idle"])

            # Crisp thin inset accent border matching native DWM rounded corners
            canvas.create_rectangle(1, 1, w - 2, h - 2, outline=border_c, width=1.4)

            # Pulsing indicator dot on the left
            cx, cy = 20, h // 2
            if st["state"] == "running":
                st["phase"] += 0.30
                pulse = 1.0 + 0.35 * math.sin(st["phase"])
                canvas.create_oval(
                    cx - 6.5 * pulse, cy - 6.5 * pulse, cx + 6.5 * pulse, cy + 6.5 * pulse,
                    outline=border_c, width=1.1,
                )
            canvas.create_oval(cx - 4, cy - 4, cx + 4, cy + 4, fill=dot_c, outline="")

            # Clean status text
            canvas.create_text(
                34, cy, text=st["text"], fill=text_c, font=("Segoe UI", 9, "bold"), anchor="w"
            )

            # Live elapsed seconds on the right while running
            if st["state"] == "running":
                sec = time.monotonic() - st["started_at"]
                canvas.create_text(
                    w - 14, cy, text=f"{sec:.1f}s", fill="#94A3B8", font=("Segoe UI", 9), anchor="e"
                )

        def _tick() -> None:
            now = time.monotonic()
            while True:
                try:
                    msg = self._queue.get_nowait()
                except queue.Empty:
                    break
                kind = msg.get("kind")
                if kind == "stop":
                    self._running = False
                    root.destroy()
                    return
                if kind == "hide":
                    st["visible"] = False
                    st["hide_at"] = 0.0
                    root.withdraw()
                    continue
                if kind == "text":
                    st["text"] = msg.get("text") or st["text"]
                    continue
                if kind == "state":
                    new_state = msg.get("state", "running")
                    if new_state == "running":
                        st["started_at"] = now
                    st["state"] = new_state
                    st["text"] = msg.get("text") or st["text"]
                    ah = msg.get("auto_hide_seconds")
                    st["hide_at"] = (now + float(ah)) if ah else 0.0
                    if not st["visible"]:
                        st["visible"] = True
                        root.deiconify()
                        root.attributes("-topmost", True)
                        _apply_win32_style()

            if st["visible"] and st["hide_at"] > 0.0 and now >= st["hide_at"]:
                st["visible"] = False
                st["hide_at"] = 0.0
                root.withdraw()

            if st["visible"]:
                _render()
                root.after(80, _tick)
            else:
                root.after(140, _tick)

        root.after(100, _tick)
        root.mainloop()


_singleton: TopStatusIsland | None = None


def get_top_island() -> TopStatusIsland:
    global _singleton
    if _singleton is None:
        _singleton = TopStatusIsland()
    return _singleton
