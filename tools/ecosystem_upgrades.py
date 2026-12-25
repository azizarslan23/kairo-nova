"""Integrated upgrades distilled from 8 open-source computer-use & desktop AI projects.

Sources distilled (zero bloat, tuned for 8 GB RAM Windows 11):
- Konohamaru04/Computer-Use-Agent: zero-LLM quick actions + per-phase timing telemetry
- Jeomon/Windows-Use: Windows virtual desktop control + multi-field form fill
- stormrider-mcp 0.5.0: UIA background invoke (no mouse hijack), password-field privacy masking,
  cheapest-first 3-tier grounding (UIA -> OCR -> vision coordinates)
- 420-ai/OpenOperator: structured step observability (success/fail + avg latency)
- Ibrahim-Taskiran/Jarvis_AI-Asistan / Jarvis ecosystem: unified health_check diagnostic
- hemreduru/opensky-desktop / VoxPilot / Autonomous-AI-Agent-For-Windows: local-first stop & routing
"""

from __future__ import annotations

import collections
import ctypes
import importlib.util
import platform
import socket
import time
from typing import Any

from config import Settings
from core.memory import MemoryStore
from tools.registry import ToolRegistry
from tools.vision_gui_tools import _normalize_tr


class StepObservability:
    """Lightweight in-memory telemetry (Konohamaru04/Computer-Use-Agent + OpenOperator style)."""

    def __init__(self, maxlen: int = 100) -> None:
        self._steps: collections.deque[dict[str, Any]] = collections.deque(maxlen=maxlen)
        self.zero_llm_hits: int = 0
        self.ok_count: int = 0
        self.fail_count: int = 0

    def record(
        self,
        action: str,
        ok: bool,
        capture_ms: float = 0.0,
        uia_ms: float = 0.0,
        execute_ms: float = 0.0,
        verify_ms: float = 0.0,
        llm_ms: float = 0.0,
        zero_llm: bool = False,
    ) -> None:
        if ok:
            self.ok_count += 1
        else:
            self.fail_count += 1
        if zero_llm:
            self.zero_llm_hits += 1
        self._steps.append(
            {
                "ts": time.time(),
                "action": action,
                "ok": ok,
                "zero_llm": zero_llm,
                "capture_ms": round(capture_ms, 1),
                "uia_ms": round(uia_ms, 1),
                "execute_ms": round(execute_ms, 1),
                "verify_ms": round(verify_ms, 1),
                "llm_ms": round(llm_ms, 1),
            }
        )

    def summary(self) -> dict[str, Any]:
        total = self.ok_count + self.fail_count
        items = list(self._steps)

        def _avg(key: str) -> float:
            vals = [float(x[key]) for x in items if float(x[key]) > 0.0]
            return round(sum(vals) / len(vals), 1) if vals else 0.0

        return {
            "ok": True,
            "total_steps": total,
            "ok_count": self.ok_count,
            "fail_count": self.fail_count,
            "success_rate_pct": round((self.ok_count / total) * 100.0, 1) if total else 0.0,
            "zero_llm_hits": self.zero_llm_hits,
            "avg_ms": {
                "capture": _avg("capture_ms"),
                "uia": _avg("uia_ms"),
                "execute": _avg("execute_ms"),
                "verify": _avg("verify_ms"),
                "llm": _avg("llm_ms"),
            },
            "recent": items[-12:],
        }


def find_password_field_rects(max_visit: int = 400) -> list[tuple[int, int, int, int]]:
    """Locate visible password input boxes via Windows UIA so screenshots can redact them."""
    rects: list[tuple[int, int, int, int]] = []
    try:
        import uiautomation as auto

        hwnd = ctypes.windll.user32.GetForegroundWindow()
        root = auto.ControlFromHandle(hwnd) if hwnd else auto.GetRootControl()
        stack: list[tuple[Any, int]] = [(root, 0)]
        visited = 0
        while stack and visited < max_visit:
            ctrl, depth = stack.pop()
            visited += 1
            try:
                is_pw = bool(getattr(ctrl, "IsPassword", False))
                if is_pw:
                    r = ctrl.BoundingRectangle
                    if r.width() > 0 and r.height() > 0:
                        rects.append((int(r.left), int(r.top), int(r.right), int(r.bottom)))
            except Exception:
                pass
            if depth >= 6:
                continue
            try:
                for ch in ctrl.GetChildren():
                    stack.append((ch, depth + 1))
            except Exception:
                continue
    except Exception:
        return []
    return rects


def mask_password_regions(image: Any, rects: list[tuple[int, int, int, int]] | None = None, origin: tuple[int, int] = (0, 0)) -> tuple[Any, int]:
    """Black out password input boxes in-place on a PIL image before any cloud upload (Stormrider-style)."""
    boxes = rects if rects is not None else find_password_field_rects()
    if not boxes:
        return image, 0
    try:
        from PIL import ImageDraw

        draw = ImageDraw.Draw(image)
        ox, oy = origin
        masked = 0
        for left, top, right, bottom in boxes:
            x1, y1 = max(0, left - ox), max(0, top - oy)
            x2, y2 = max(x1 + 1, right - ox), max(y1 + 1, bottom - oy)
            draw.rectangle([x1, y1, x2, y2], fill=(0, 0, 0))
            masked += 1
        return image, masked
    except Exception:
        return image, 0


def uia_background_invoke(
    name: str,
    action: str = "invoke",
    value: str = "",
    window_title: str = "",
    max_visit: int = 700,
) -> dict[str, Any]:
    """Click/toggle/set text through UI Automation patterns WITHOUT hijacking the user's mouse cursor."""
    t0 = time.perf_counter()
    target = _normalize_tr(name)
    if not target:
        return {"ok": False, "error": "Kontrol adı boş olamaz."}
    try:
        import uiautomation as auto

        root = None
        q_win = _normalize_tr(window_title)
        if q_win:
            for w in auto.GetRootControl().GetChildren():
                if q_win in _normalize_tr(getattr(w, "Name", "") or ""):
                    root = w
                    break
        if root is None:
            hwnd = ctypes.windll.user32.GetForegroundWindow()
            root = auto.ControlFromHandle(hwnd) if hwnd else auto.GetRootControl()

        stack: list[tuple[Any, int]] = [(root, 0)]
        visited = 0
        found = None
        while stack and visited < max_visit:
            ctrl, depth = stack.pop()
            visited += 1
            cname = _normalize_tr(getattr(ctrl, "Name", "") or "")
            if cname and target in cname:
                found = ctrl
                break
            if depth >= 7:
                continue
            try:
                for ch in reversed(ctrl.GetChildren()):
                    stack.append((ch, depth + 1))
            except Exception:
                continue

        if found is None:
            return {"ok": False, "error": f"UIA kontrolü bulunamadı: '{name}'", "uia_ms": round((time.perf_counter() - t0) * 1000, 1)}

        act = action.strip().lower()
        used_pattern = ""
        if act == "set_value":
            vp = found.GetValuePattern()
            if vp is not None:
                vp.SetValue(value)
                used_pattern = "ValuePattern.SetValue"
        elif act == "toggle":
            tp = found.GetTogglePattern()
            if tp is not None:
                tp.Toggle()
                used_pattern = "TogglePattern.Toggle"
        else:
            ip = found.GetInvokePattern()
            if ip is not None:
                ip.Invoke()
                used_pattern = "InvokePattern.Invoke"
            else:
                sp = found.GetSelectionItemPattern()
                if sp is not None:
                    sp.Select()
                    used_pattern = "SelectionItemPattern.Select"

        if not used_pattern:
            return {
                "ok": False,
                "error": f"'{found.Name}' kontrolü arka plan '{act}' desenini desteklemiyor.",
                "uia_ms": round((time.perf_counter() - t0) * 1000, 1),
            }

        return {
            "ok": True,
            "mode": "background_uia_no_mouse",
            "control": getattr(found, "Name", "") or name,
            "pattern": used_pattern,
            "uia_ms": round((time.perf_counter() - t0) * 1000, 1),
        }
    except Exception as exc:
        return {"ok": False, "error": f"UIA arka plan hatası: {exc}"}


def windows_virtual_desktop(action: str = "next") -> dict[str, Any]:
    """Manage Windows 10/11 virtual desktops (Windows-Use style): create, next, prev, close."""
    act = action.strip().lower()
    mapping = {
        "create": ("win", "ctrl", "d"),
        "new": ("win", "ctrl", "d"),
        "next": ("win", "ctrl", "right"),
        "right": ("win", "ctrl", "right"),
        "prev": ("win", "ctrl", "left"),
        "left": ("win", "ctrl", "left"),
        "close": ("win", "ctrl", "f4"),
    }
    if act not in mapping:
        return {"ok": False, "error": f"Geçersiz işlem: '{action}'. Geçerli: create, next, prev, close."}
    try:
        import pyautogui

        pyautogui.hotkey(*mapping[act])
        return {"ok": True, "action": act, "hotkey": "+".join(mapping[act])}
    except Exception as exc:
        return {"ok": False, "error": f"Sanal masaüstü hatası: {exc}"}


def _check_port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def kairo_health_check(registry: ToolRegistry, memory: MemoryStore) -> dict[str, Any]:
    """Unified diagnostic (Jarvis_AI-Asistan / health_check.py style)."""
    pkgs = [
        "uiautomation",
        "pyautogui",
        "mss",
        "cv2",
        "PIL",
        "numpy",
        "youtube_transcript_api",
        "playwright",
        "httpx",
        "fastapi",
    ]
    pkg_status = {p: bool(importlib.util.find_spec(p)) for p in pkgs}
    cdp_open = _check_port_open("127.0.0.1", 9222)
    kb_stats = memory.get_memory_stats() if hasattr(memory, "get_memory_stats") else {}
    return {
        "ok": True,
        "python": platform.python_version(),
        "os": platform.platform(),
        "tool_count": len(registry.list_names()),
        "chrome_cdp_9222": cdp_open,
        "packages": pkg_status,
        "memory_stats": kb_stats,
    }


def register_ecosystem_tools(
    registry: ToolRegistry,
    settings: Settings,
    memory: MemoryStore,
) -> StepObservability:
    """Register integrated capabilities from the 8 analyzed open-source desktop-agent projects."""
    obs = StepObservability(maxlen=100)

    async def ground_target_cheapest_first(
        target: str,
        window_title: str = "",
        monitor: int = 1,
        lang: str = "tr",
    ) -> dict[str, Any]:
        """3-tier Stormrider-style target lookup: UIA tree (fastest) -> OCR -> report fallback needed."""
        t0 = time.perf_counter()
        # Tier 1: UI Automation tree (no image needed)
        if "uia_list_controls" in registry.list_names():
            res = await registry.execute("uia_list_controls", {"window_title": window_title, "max_items": 80})
            if res.get("ok"):
                q = _normalize_tr(target)
                for ctrl in res.get("controls", []):
                    if q in _normalize_tr(ctrl.get("name", "")):
                        ms = round((time.perf_counter() - t0) * 1000, 1)
                        obs.record("ground_target_uia", True, uia_ms=ms, zero_llm=True)
                        return {"ok": True, "tier": "uia", "ms": ms, "x": ctrl["cx"], "y": ctrl["cy"], "match": ctrl}

        # Tier 2: Windows 11 native OCR
        if "screen_ocr_find_text" in registry.list_names():
            ocr_res = await registry.execute(
                "screen_ocr_find_text",
                {"query": target, "click_match": False, "monitor": monitor, "lang": lang},
            )
            matches = ocr_res.get("matches") or []
            if ocr_res.get("ok") and matches:
                ms = round((time.perf_counter() - t0) * 1000, 1)
                obs.record("ground_target_ocr", True, capture_ms=ms, zero_llm=True)
                return {"ok": True, "tier": "ocr", "ms": ms, "x": matches[0]["x"], "y": matches[0]["y"], "match": matches[0]}

        ms = round((time.perf_counter() - t0) * 1000, 1)
        obs.record("ground_target_miss", False, verify_ms=ms)
        return {"ok": False, "tier": "vision_needed", "ms": ms, "error": f"UIA ve OCR ile '{target}' bulunamadı; ekran görüntüsü ile bakın."}

    def multi_edit_fields(pairs_json: str, window_title: str = "") -> dict[str, Any]:
        """Fill multiple UIA form fields in one call (Windows-Use multi_edit_tool style)."""
        import json

        try:
            pairs = json.loads(pairs_json)
            if not isinstance(pairs, dict):
                return {"ok": False, "error": "pairs_json bir JSON nesnesi olmalı (ör. {\"Ad\": \"Berkay\"})."}
        except Exception as exc:
            return {"ok": False, "error": f"Geçersiz JSON: {exc}"}
        results = []
        for field_name, val in list(pairs.items())[:12]:
            r = uia_background_invoke(str(field_name), action="set_value", value=str(val), window_title=window_title)
            results.append({"field": str(field_name), "ok": r.get("ok", False), "detail": r.get("pattern") or r.get("error")})
        ok_all = any(x["ok"] for x in results)
        obs.record("multi_edit_fields", ok_all, zero_llm=True)
        return {"ok": ok_all, "results": results}

    def health_check() -> dict[str, Any]:
        return kairo_health_check(registry, memory)

    def observability_summary() -> dict[str, Any]:
        return obs.summary()

    def _wrapped_uia_bg(name: str, action: str = "invoke", value: str = "", window_title: str = "") -> dict[str, Any]:
        res = uia_background_invoke(name=name, action=action, value=value, window_title=window_title)
        obs.record("uia_background_invoke", bool(res.get("ok")), uia_ms=float(res.get("uia_ms", 0.0)), zero_llm=True)
        return res

    def _wrapped_vdm(action: str = "next") -> dict[str, Any]:
        res = windows_virtual_desktop(action=action)
        obs.record("windows_virtual_desktop", bool(res.get("ok")), zero_llm=True)
        return res

    registry.register(
        name="uia_background_invoke",
        description=(
            "Kullanıcının fare imlecini hareket ettirmeden Windows UI Automation desenleriyle "
            "(Invoke/Toggle/SetValue) arka planda buton tıklar veya metin yazar (Stormrider modu)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Kontrol/buton adı"},
                "action": {"type": "string", "enum": ["invoke", "toggle", "set_value"], "default": "invoke"},
                "value": {"type": "string", "default": ""},
                "window_title": {"type": "string", "default": ""},
            },
            "required": ["name"],
        },
        handler=_wrapped_uia_bg,
    )

    registry.register(
        name="ground_target_cheapest_first",
        description=(
            "Önce en hızlı katmanı deneyerek hedefin koordinatını bulur: 1) Windows UIA ağacı "
            "2) Windows 11 OCR 3) Vision gerektiği bilgisi (Stormrider 3 katmanlı hedefleme)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Aranan buton/metin adı"},
                "window_title": {"type": "string", "default": ""},
                "monitor": {"type": "integer", "default": 1},
                "lang": {"type": "string", "default": "tr"},
            },
            "required": ["target"],
        },
        handler=ground_target_cheapest_first,
    )

    registry.register(
        name="windows_virtual_desktop",
        description="Windows 10/11 sanal masaüstlerini yönetir: create, next, prev, close (Windows-Use stili).",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "next", "prev", "close"], "default": "next"},
            },
        },
        handler=_wrapped_vdm,
    )

    registry.register(
        name="multi_edit_fields",
        description="Tek çağrıda birden çok form alanını arka plan UIA ile doldurur (JSON sözlüğü).",
        parameters={
            "type": "object",
            "properties": {
                "pairs_json": {"type": "string", "description": "Ör: {\"Ad\": \"Berkay\", \"Şehir\": \"İstanbul\"}"},
                "window_title": {"type": "string", "default": ""},
            },
            "required": ["pairs_json"],
        },
        handler=multi_edit_fields,
    )

    registry.register(
        name="kairo_health_check",
        description="Tüm yerel modüllerin, Python paketlerinin, Chrome CDP portunun ve hafızanın sağlık durumunu raporlar.",
        parameters={"type": "object", "properties": {}},
        handler=health_check,
    )

    registry.register(
        name="kairo_observability",
        description="Adım bazlı başarı oranı, 0-LLM kısayol sayısı ve ortalama gecikme metriklerini döndürür.",
        parameters={"type": "object", "properties": {}},
        handler=observability_summary,
    )

    return obs
