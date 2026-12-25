"""Windows UI Automation (UIA) tools for reading and controlling desktop app controls by exact name."""

from __future__ import annotations

import ctypes
from typing import Any

from tools.registry import ToolRegistry
from tools.vision_gui_tools import _normalize_tr

_INTERACTIVE_TYPES = {
    "ButtonControl",
    "EditControl",
    "MenuItemControl",
    "TabItemControl",
    "HyperlinkControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "ComboBoxControl",
    "ListItemControl",
    "TreeItemControl",
}


def _find_target_window(window_title: str = ""):
    import uiautomation as auto

    q = _normalize_tr(window_title)
    if not q:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if hwnd:
            try:
                return auto.ControlFromHandle(hwnd)
            except Exception:
                pass
        return auto.GetRootControl()

    root = auto.GetRootControl()
    for win in root.GetChildren():
        name = _normalize_tr(getattr(win, "Name", "") or "")
        if q in name:
            return win
    return None


def _iter_controls(root_ctrl, max_depth: int = 7, max_visit: int = 800):
    stack: list[tuple[Any, int]] = [(root_ctrl, 0)]
    visited = 0
    while stack and visited < max_visit:
        ctrl, depth = stack.pop()
        visited += 1
        yield ctrl
        if depth >= max_depth:
            continue
        try:
            children = ctrl.GetChildren()
        except Exception:
            continue
        for ch in reversed(children):
            stack.append((ch, depth + 1))


def uia_list_controls(window_title: str = "", max_items: int = 60) -> dict[str, Any]:
    """List interactive Windows UI controls (buttons, inputs, tabs, menus) with exact names and bounds."""
    try:
        win = _find_target_window(window_title)
        if win is None:
            return {"ok": False, "error": f"Eşleşen pencere bulunamadı: {window_title}"}

        items: list[dict[str, Any]] = []
        limit = max(5, min(int(max_items), 150))
        for ctrl in _iter_controls(win):
            ctype = getattr(ctrl, "ControlTypeName", "") or ""
            if ctype not in _INTERACTIVE_TYPES:
                continue
            name = (getattr(ctrl, "Name", "") or "").strip()
            if not name:
                continue
            try:
                rect = ctrl.BoundingRectangle
                if rect.width() <= 0 or rect.height() <= 0:
                    continue
                items.append(
                    {
                        "name": name[:120],
                        "type": ctype.replace("Control", ""),
                        "cx": int((rect.left + rect.right) // 2),
                        "cy": int((rect.top + rect.bottom) // 2),
                        "w": int(rect.width()),
                        "h": int(rect.height()),
                    }
                )
            except Exception:
                continue
            if len(items) >= limit:
                break

        return {
            "ok": True,
            "window": getattr(win, "Name", "") or "",
            "count": len(items),
            "controls": items,
        }
    except Exception as exc:
        return {"ok": False, "error": f"UIA kontrol listeleme hatası: {exc}"}


def uia_click_control(
    name: str,
    control_type: str = "",
    window_title: str = "",
    exact: bool = False,
) -> dict[str, Any]:
    """Find a Windows UI control by Turkish/English name and click it with zero pixel guessing."""
    try:
        win = _find_target_window(window_title)
        if win is None:
            return {"ok": False, "error": f"Eşleşen pencere bulunamadı: {window_title}"}

        target_name = _normalize_tr(name)
        target_type = _normalize_tr(control_type).replace("control", "")
        if not target_name:
            return {"ok": False, "error": "Tıklanacak öğe adı boş olamaz."}

        for ctrl in _iter_controls(win):
            ctype = getattr(ctrl, "ControlTypeName", "") or ""
            if target_type and target_type not in _normalize_tr(ctype):
                continue
            cname = (getattr(ctrl, "Name", "") or "").strip()
            if not cname:
                continue
            norm_c = _normalize_tr(cname)
            matched = (norm_c == target_name) if exact else (target_name in norm_c)
            if not matched:
                continue
            try:
                rect = ctrl.BoundingRectangle
                cx = int((rect.left + rect.right) // 2)
                cy = int((rect.top + rect.bottom) // 2)
                ctrl.Click(simulateMove=False)
                return {
                    "ok": True,
                    "clicked_name": cname,
                    "type": ctype.replace("Control", ""),
                    "window": getattr(win, "Name", "") or "",
                    "x": cx,
                    "y": cy,
                }
            except Exception as exc:
                return {"ok": False, "error": f"'{cname}' tıklanamadı: {exc}"}

        return {"ok": False, "error": f"'{name}' adlı UI öğesi bulunamadı."}
    except Exception as exc:
        return {"ok": False, "error": f"UIA tıklama hatası: {exc}"}


def uia_type_control(
    name: str,
    text: str,
    window_title: str = "",
    press_enter: bool = False,
) -> dict[str, Any]:
    """Focus a Windows input/Edit control by name and type text directly."""
    try:
        win = _find_target_window(window_title)
        if win is None:
            return {"ok": False, "error": f"Eşleşen pencere bulunamadı: {window_title}"}

        target_name = _normalize_tr(name)
        for ctrl in _iter_controls(win):
            ctype = getattr(ctrl, "ControlTypeName", "") or ""
            if ctype not in {"EditControl", "DocumentControl", "ComboBoxControl"}:
                continue
            cname = (getattr(ctrl, "Name", "") or "").strip()
            if target_name and target_name not in _normalize_tr(cname):
                continue
            try:
                ctrl.SetFocus()
                ctrl.SendKeys(text + ("{Enter}" if press_enter else ""))
                return {
                    "ok": True,
                    "target_name": cname or ctype,
                    "chars": len(text),
                    "press_enter": press_enter,
                }
            except Exception as exc:
                return {"ok": False, "error": f"'{cname}' alanına yazılamadı: {exc}"}

        return {"ok": False, "error": f"'{name}' adlı giriş alanı bulunamadı."}
    except Exception as exc:
        return {"ok": False, "error": f"UIA yazma hatası: {exc}"}


def register_uia_tools(registry: ToolRegistry) -> None:
    """Register Windows UI Automation tools for exact desktop control reading and clicking."""
    registry.register(
        name="uia_list_controls",
        description=(
            "Aktif (veya başlığı verilen) Windows penceresindeki buton, sekme, menü ve giriş alanlarını "
            "gerçek adları ve tam koordinatlarıyla listeler."
        ),
        parameters={
            "type": "object",
            "properties": {
                "window_title": {"type": "string", "default": ""},
                "max_items": {"type": "integer", "default": 60},
            },
        },
        handler=uia_list_controls,
    )
    registry.register(
        name="uia_click_control",
        description="Windows masaüstü uygulamasındaki buton/menü/sekme öğesini adıyla bulup sıfır tahminle tıklar.",
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "control_type": {"type": "string", "default": ""},
                "window_title": {"type": "string", "default": ""},
                "exact": {"type": "boolean", "default": False},
            },
            "required": ["name"],
        },
        handler=uia_click_control,
    )
    registry.register(
        name="uia_type_control",
        description="Windows masaüstü uygulamasındaki giriş (Edit) alanına adıyla odaklanıp doğrudan metin yazar.",
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "text": {"type": "string"},
                "window_title": {"type": "string", "default": ""},
                "press_enter": {"type": "boolean", "default": False},
            },
            "required": ["name", "text"],
        },
        handler=uia_type_control,
    )
