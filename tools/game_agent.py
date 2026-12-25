"""Universal app/game launcher, action+vision game control, and self-learning playbook memory."""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from config import Settings
from core.memory import MemoryStore
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9çğıöşü]+", " ", (text or "").lower()).strip()


def _shortcut_roots() -> list[Path]:
    roots: list[Path] = []
    home = Path.home()
    roots.extend([home / "Desktop", home / "OneDrive" / "Desktop"])
    appdata = os.getenv("APPDATA", "")
    progdata = os.getenv("PROGRAMDATA", "")
    public = os.getenv("PUBLIC", "")
    if public:
        roots.append(Path(public) / "Desktop")
    if appdata:
        roots.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    if progdata:
        roots.append(Path(progdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return [r for r in roots if r.exists() and r.is_dir()]


def discover_installed_apps(query: str = "", limit: int = 40) -> dict[str, Any]:
    """Scan Desktop and Start Menu for launchable .lnk, .url, and .exe shortcuts."""
    allowed_exts = {".lnk", ".url", ".exe"}
    q_norm = _norm(query)
    seen: set[str] = set()
    items: list[dict[str, Any]] = []

    for root in _shortcut_roots():
        try:
            for path in root.rglob("*"):
                if not path.is_file() or path.suffix.lower() not in allowed_exts:
                    continue
                if "uninstall" in path.stem.lower() or "kaldır" in path.stem.lower():
                    continue
                key = str(path).lower()
                if key in seen:
                    continue
                seen.add(key)

                stem = path.stem
                score = 1.0
                if q_norm:
                    s_norm = _norm(stem)
                    if q_norm in s_norm:
                        score = 1.0 + (len(q_norm) / max(1, len(s_norm)))
                    else:
                        score = SequenceMatcher(None, q_norm, s_norm).ratio()
                        if score < 0.35:
                            continue
                items.append(
                    {
                        "name": stem,
                        "path": str(path),
                        "ext": path.suffix.lower(),
                        "score": round(score, 3),
                        "source": root.name,
                    }
                )
        except Exception as exc:
            logger.debug("Shortcut scan skipped for %s: %s", root, exc)

    items.sort(key=lambda x: (-x["score"], x["name"].lower()))
    return {"ok": True, "query": query, "count": len(items), "apps": items[: max(5, min(int(limit), 100))]}


_COMMON_ALIASES: dict[str, str] = {
    "google": "https://www.google.com",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "firefox": "firefox",
    "brave": "brave",
    "youtube": "https://www.youtube.com",
    "youtube music": "https://music.youtube.com",
    "gmail": "https://mail.google.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "spotify": "spotify:",
    "whatsapp": "whatsapp:",
    "discord": "discord",
    "steam": "steam:",
    "not defteri": "notepad",
    "notepad": "notepad",
    "hesap makinesi": "calc",
    "calculator": "calc",
    "dosya gezgini": "explorer",
    "explorer": "explorer",
    "ayarlar": "ms-settings:",
    "settings": "ms-settings:",
    "görev yöneticisi": "taskmgr",
    "task manager": "taskmgr",
    "paint": "mspaint",
    "cmd": "cmd",
    "powershell": "powershell",
    "terminal": "wt",
    "vs code": "code",
    "vscode": "code",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
}


def launch_any_app(target: str, wait_seconds: float = 1.8) -> dict[str, Any]:
    """Launch any app, game, website alias, Desktop/Start Menu shortcut, URL, or URI scheme on Windows."""
    clean = (target or "").strip().strip('"')
    if not clean:
        return {"ok": False, "error": "Açılacak uygulama, site, oyun veya kısayol adı boş olamaz."}

    if os.name != "nt":
        alias_key = _norm(clean)
        hint_url = _COMMON_ALIASES.get(alias_key, "")
        extra = f" Doğrudan aç: {hint_url}" if hint_url.startswith("http") else ""
        return {
            "ok": False,
            "error": (
                f"Bu sunucu bulutta (Linux) çalıştığı için telefonunda veya bilgisayarında '{clean}' uygulamasını açamam.{extra} "
                "Masaüstü kontrolü için bilgisayarında Start_KAIRO_Online.bat çalıştır."
            ),
        }

    direct = Path(clean).expanduser()
    resolved_target = ""
    matched_name = clean
    alias_key = _norm(clean)

    if direct.exists():
        resolved_target = str(direct.resolve())
        matched_name = direct.stem
    elif re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", clean):
        resolved_target = clean
    elif alias_key in _COMMON_ALIASES:
        resolved_target = _COMMON_ALIASES[alias_key]
        matched_name = clean
    else:
        found = discover_installed_apps(clean, limit=5)
        apps = found.get("apps", [])
        if apps and apps[0]["score"] >= 0.48:
            resolved_target = apps[0]["path"]
            matched_name = apps[0]["name"]
        else:
            # Fallback to raw target (PATH executables like notepad, calc, chrome, steam)
            resolved_target = clean

    try:
        if os.name == "nt":
            os.startfile(resolved_target)  # type: ignore[attr-defined]
        else:
            import subprocess
            subprocess.Popen([resolved_target], start_new_session=True)
    except Exception as exc:
        return {
            "ok": False,
            "error": f"'{clean}' açılamadı ({resolved_target}): {exc}",
        }

    if wait_seconds > 0:
        time.sleep(min(float(wait_seconds), 8.0))

    return {
        "ok": True,
        "launched": matched_name,
        "target": resolved_target,
        "note": "Uygulama/site/oyun başlatıldı. Görseli kontrol edip istenen göreve devam et.",
    }


def _compute_image_diff_pct(img_a_path: Path | None, img_b_path: Path) -> float | None:
    if img_a_path is None or not img_a_path.exists() or not img_b_path.exists():
        return None
    try:
        from PIL import Image, ImageChops

        with Image.open(img_a_path) as a_raw, Image.open(img_b_path) as b_raw:
            a = a_raw.convert("L").resize((160, 90))
            b = b_raw.convert("L").resize((160, 90))
            diff = ImageChops.difference(a, b)
            hist = diff.histogram()
            changed = sum(cnt for val, cnt in enumerate(hist) if val > 18)
            total = 160 * 90
            return round((changed / total) * 100.0, 2)
    except Exception:
        return None


def _capture_screen_jpg(settings: Settings, monitor: int = 1, max_width: int = 1024) -> tuple[Path, dict[str, Any]]:
    import mss
    from tools.vision_gui_tools import ensure_dpi_aware, get_active_window_title

    ensure_dpi_aware()
    settings.screenshots_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
    out_path = settings.screenshots_dir / f"game_{ts}.jpg"
    with mss.mss() as sct:
        idx = monitor if 0 <= monitor < len(sct.monitors) else 1
        mon = sct.monitors[idx]
        raw = sct.grab(mon)
        orig_w, orig_h = raw.size
        saved_w, saved_h = orig_w, orig_h
        if orig_w > max_width:
            ratio = max_width / orig_w
            saved_w = max_width
            saved_h = int(orig_h * ratio)
        try:
            import cv2
            import numpy as np

            frame = np.frombuffer(raw.bgra, dtype=np.uint8).reshape((orig_h, orig_w, 4))[:, :, :3]
            if orig_w > max_width:
                frame = cv2.resize(frame, (saved_w, saved_h), interpolation=cv2.INTER_LINEAR)
            ok, enc = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 68])
            if ok:
                out_path.write_bytes(enc.tobytes())
            else:
                raise RuntimeError("cv2.imencode failed")
        except Exception:
            from PIL import Image

            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            if orig_w > max_width:
                img = img.resize((saved_w, saved_h), Image.Resampling.BILINEAR)
            img.save(out_path, format="JPEG", quality=68, optimize=False)

    meta = {
        "width": orig_w,
        "height": orig_h,
        "saved_size": {"width": saved_w, "height": saved_h},
        "scale_x": round(orig_w / max(1, saved_w), 4),
        "scale_y": round(orig_h / max(1, saved_h), 4),
        "monitor_origin": {"left": int(mon["left"]), "top": int(mon["top"])},
        "active_window": get_active_window_title(),
    }
    return out_path, meta


class GamePlaybookStore:
    """SQLite memory for learned game/app controls, strategies, and lessons."""

    def __init__(self, memory: MemoryStore) -> None:
        self.memory = memory
        self._init_schema()

    def _init_schema(self) -> None:
        with self.memory._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS game_playbooks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    app_name TEXT NOT NULL UNIQUE,
                    controls TEXT DEFAULT '',
                    strategy TEXT DEFAULT '',
                    lessons TEXT DEFAULT '',
                    sessions_count INTEGER DEFAULT 1,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def save_playbook(
        self,
        app_name: str,
        controls: str = "",
        strategy: str = "",
        lessons: str = "",
    ) -> dict[str, Any]:
        key = app_name.strip()
        if not key:
            return {"ok": False, "error": "Oyun/uygulama adı boş olamaz."}
        now = datetime.now().isoformat(timespec="seconds")
        with self.memory._connect() as conn:
            existing = conn.execute(
                "SELECT controls, strategy, lessons, sessions_count FROM game_playbooks WHERE lower(app_name) = lower(?)",
                (key,),
            ).fetchone()
            if existing:
                new_controls = controls.strip() or existing["controls"]
                new_strategy = strategy.strip() or existing["strategy"]
                old_lessons = (existing["lessons"] or "").strip()
                new_lessons = (
                    f"{old_lessons}\n- {lessons.strip()}".strip()
                    if lessons.strip() and lessons.strip() not in old_lessons
                    else old_lessons
                )
                sessions = int(existing["sessions_count"]) + 1
                conn.execute(
                    """
                    UPDATE game_playbooks
                    SET controls = ?, strategy = ?, lessons = ?, sessions_count = ?, updated_at = ?
                    WHERE lower(app_name) = lower(?)
                    """,
                    (new_controls, new_strategy, new_lessons[-4000:], sessions, now, key),
                )
            else:
                sessions = 1
                conn.execute(
                    """
                    INSERT INTO game_playbooks (app_name, controls, strategy, lessons, sessions_count, updated_at)
                    VALUES (?, ?, ?, ?, 1, ?)
                    """,
                    (key, controls.strip(), strategy.strip(), f"- {lessons.strip()}" if lessons.strip() else "", now),
                )
        return {"ok": True, "app_name": key, "sessions_count": sessions, "updated_at": now}

    def get_playbook(self, app_name: str) -> dict[str, Any]:
        key = app_name.strip()
        with self.memory._connect() as conn:
            row = conn.execute(
                "SELECT * FROM game_playbooks WHERE lower(app_name) LIKE lower(?) ORDER BY updated_at DESC LIMIT 1",
                (f"%{key}%",),
            ).fetchone()
        if not row:
            return {"ok": True, "found": False, "app_name": key, "playbook": None}
        return {"ok": True, "found": True, "playbook": dict(row)}

    def list_playbooks(self) -> dict[str, Any]:
        with self.memory._connect() as conn:
            rows = conn.execute("SELECT * FROM game_playbooks ORDER BY updated_at DESC").fetchall()
        return {"ok": True, "count": len(rows), "playbooks": [dict(r) for r in rows]}


def register_game_agent_tools(
    registry: ToolRegistry,
    settings: Settings,
    memory: MemoryStore,
    live_controller: Any = None,
) -> GamePlaybookStore:
    """Register universal app launcher, computer-use game actions, and learning playbook tools."""
    store = GamePlaybookStore(memory)
    last_shot: dict[str, Path | None] = {"path": None}

    def gui_hold_key(key: str, duration_seconds: float = 0.5) -> dict[str, Any]:
        import pyautogui

        pyautogui.FAILSAFE = True
        dur = max(0.05, min(float(duration_seconds), 4.0))
        pyautogui.keyDown(key)
        try:
            time.sleep(dur)
        finally:
            pyautogui.keyUp(key)
        return {"ok": True, "key": key, "held_seconds": dur}

    def gui_drag(x1: int, y1: int, x2: int, y2: int, duration: float = 0.35, button: str = "left") -> dict[str, Any]:
        import pyautogui

        pyautogui.FAILSAFE = True
        pyautogui.moveTo(x1, y1, duration=0.1)
        pyautogui.dragTo(x2, y2, duration=max(0.05, min(float(duration), 3.0)), button=button)
        return {"ok": True, "from": [x1, y1], "to": [x2, y2], "button": button}

    def gui_move_mouse(x: int, y: int, duration: float = 0.15) -> dict[str, Any]:
        import pyautogui

        pyautogui.FAILSAFE = True
        pyautogui.moveTo(x, y, duration=max(0.0, min(float(duration), 2.0)))
        return {"ok": True, "moved_to": [x, y]}

    def _get_monitor_geom(monitor: int = 1, max_width: int = 1024) -> dict[str, int]:
        import mss

        with mss.mss() as sct:
            idx = monitor if 0 <= monitor < len(sct.monitors) else 1
            mon = sct.monitors[idx]
            orig_w = int(mon["width"])
            orig_h = int(mon["height"])
            left = int(mon["left"])
            top = int(mon["top"])
        saved_w = min(orig_w, max_width)
        saved_h = int(orig_h * (saved_w / max(1, orig_w))) if orig_w > max_width else orig_h
        return {
            "left": left,
            "top": top,
            "width": orig_w,
            "height": orig_h,
            "saved_w": max(1, saved_w),
            "saved_h": max(1, saved_h),
        }

    def _map_xy(x: Any, y: Any, coord_space: str, geom: dict[str, int]) -> tuple[int, int]:
        fx, fy = float(x), float(y)
        space = (coord_space or "physical").lower().strip()
        left, top = geom["left"], geom["top"]
        orig_w, orig_h = geom["width"], geom["height"]
        if space in {"normalized_1000", "norm_1000", "normalized", "norm"}:
            px = left + int(round((fx / 1000.0) * orig_w))
            py = top + int(round((fy / 1000.0) * orig_h))
        elif space in {"image", "preview", "saved"}:
            px = left + int(round(fx * (orig_w / geom["saved_w"])))
            py = top + int(round(fy * (orig_h / geom["saved_h"])))
        else:
            px = int(round(fx))
            py = int(round(fy))
        # Keep clicks safely inside monitor bounds and away from (0, 0) failsafe corner
        px = max(left + 2, min(px, left + orig_w - 3))
        py = max(top + 2, min(py, top + orig_h - 3))
        return px, py

    def gui_act_and_observe(
        actions: list[dict[str, Any]],
        wait_after_seconds: float = 0.15,
        monitor: int = 1,
        coord_space: str = "normalized_1000",
    ) -> dict[str, Any]:
        """Execute a sequence of mouse/keyboard actions, wait, take a fresh screenshot, and report % screen change.

        coord_space:
          - "normalized_1000": (DEFAULT & RECOMMENDED) x, y in 0..1000 range matching the drawn grid.
          - "image": x, y in preview image pixels (e.g. 1024x576).
          - "physical": x, y in raw Windows desktop pixels.
        """
        import ctypes

        import pyautogui
        from tools.vision_gui_tools import ensure_dpi_aware

        ensure_dpi_aware()
        pyautogui.FAILSAFE = True
        geom = _get_monitor_geom(monitor=monitor)
        executed: list[str] = []
        cursor_warnings: list[str] = []

        def _move_cursor_verified(tx: int, ty: int, dur: float) -> tuple[int, int]:
            pyautogui.moveTo(tx, ty, duration=dur)
            ax, ay = pyautogui.position()
            if abs(ax - tx) > 20 or abs(ay - ty) > 20:
                try:
                    ctypes.windll.user32.SetCursorPos(tx, ty)
                    time.sleep(0.02)
                    ax, ay = pyautogui.position()
                except Exception:
                    pass
                if abs(ax - tx) > 20 or abs(ay - ty) > 20:
                    cursor_warnings.append(f"target=({tx},{ty}) actual=({ax},{ay})")
            return ax, ay

        speed_mult = 1.0
        if live_controller is not None:
            if live_controller.abort_event.is_set():
                return {"ok": False, "aborted": True, "error": "İşlem çift Esc veya acil durdurma nedeniyle kesildi."}
            # Fresh batch starts clean; preemption only guards against mid-batch manual takeover.
            if hasattr(live_controller, "reset_cursor_tracking"):
                live_controller.reset_cursor_tracking()
            speed_mult = float(getattr(live_controller, "mouse_speed", 1.0) or 1.0)
            if getattr(live_controller, "speed_mode", "default") == "fastest":
                speed_mult = max(speed_mult, 2.0)

        for act in (actions or [])[:12]:
            if live_controller is not None:
                if live_controller.abort_event.is_set():
                    return {
                        "ok": False,
                        "aborted": True,
                        "executed": executed,
                        "error": "Çift Esc / acil durdurma algılandı; kalan adımlar iptal edildi.",
                    }
                if live_controller.check_user_preemption():
                    return {
                        "ok": False,
                        "paused_for_user": True,
                        "executed": executed,
                        "error": "Fareyi oynattığın için kontrol önceliği sana bırakıldı.",
                    }

            atype = str(act.get("type", "")).lower().strip()
            act_space = str(act.get("coord_space", coord_space))
            move_dur = max(0.01, min(0.06 / max(0.3, speed_mult), 0.25))
            if atype == "click":
                cx, cy = _map_xy(act["x"], act["y"], act_space, geom)
                _move_cursor_verified(cx, cy, move_dur)
                pyautogui.click(
                    x=cx,
                    y=cy,
                    clicks=int(act.get("clicks", 1)),
                    button=str(act.get("button", "left")),
                )
                if live_controller is not None:
                    live_controller.record_agent_cursor(cx, cy)
                executed.append(f"click({cx},{cy})")
            elif atype == "move":
                mx, my = _map_xy(act["x"], act["y"], act_space, geom)
                dur = float(act.get("duration", move_dur)) / max(0.3, speed_mult)
                _move_cursor_verified(mx, my, max(0.01, min(dur, 1.0)))
                if live_controller is not None:
                    live_controller.record_agent_cursor(mx, my)
                executed.append(f"move({mx},{my})")
            elif atype == "drag":
                x1, y1 = _map_xy(act["x1"], act["y1"], act_space, geom)
                x2, y2 = _map_xy(act["x2"], act["y2"], act_space, geom)
                btn = str(act.get("button", "left"))
                dur = max(0.10, min(float(act.get("duration", 0.22)) / max(0.3, speed_mult), 2.0))
                # HTML5 drag-and-drop (e.g. chess.com) needs explicit down/settle/move/settle/up
                pyautogui.moveTo(x1, y1, duration=move_dur)
                time.sleep(0.03)
                pyautogui.mouseDown(x=x1, y=y1, button=btn)
                time.sleep(0.03)
                pyautogui.moveTo(x2, y2, duration=dur)
                time.sleep(0.03)
                pyautogui.mouseUp(x2, y2, button=btn)
                if live_controller is not None:
                    live_controller.record_agent_cursor(x2, y2)
                executed.append(f"drag({x1},{y1}->{x2},{y2})")
            elif atype == "key":
                key_val = act.get("key") or act.get("value") or act.get("k")
                if not key_val and isinstance(act.get("keys"), list) and act["keys"]:
                    keys_list = [str(x) for x in act["keys"] if x]
                    if len(keys_list) == 1:
                        key_val = keys_list[0]
                    elif len(keys_list) > 1:
                        pyautogui.hotkey(*keys_list)
                        executed.append(f"hotkey({'+'.join(keys_list)})")
                        continue
                if key_val:
                    pyautogui.press(str(key_val))
                    executed.append(f"key({key_val})")
                else:
                    executed.append("key(missing_key_ignored)")
            elif atype == "hold":
                dur = max(0.05, min(float(act.get("seconds", 0.5)), 4.0))
                k_val = act.get("key") or act.get("value") or act.get("k")
                if not k_val:
                    executed.append("hold(missing_key_ignored)")
                else:
                    k = str(k_val)
                    pyautogui.keyDown(k)
                    try:
                        time.sleep(dur)
                    finally:
                        pyautogui.keyUp(k)
                    executed.append(f"hold({k},{dur}s)")
            elif atype == "hotkey":
                keys = [str(k) for k in act.get("keys", [])]
                if keys:
                    if live_controller is not None:
                        flag = live_controller.tier1_safety_check(" ".join(keys))
                        if flag.get("flagged"):
                            time.sleep(min(float(flag.get("review_pause_seconds", 1.5)), 4.0))
                    pyautogui.hotkey(*keys)
                    executed.append(f"hotkey({'+'.join(keys)})")
            elif atype == "write":
                txt = str(act.get("text", ""))
                if live_controller is not None:
                    flag = live_controller.tier1_safety_check(txt)
                    if flag.get("flagged"):
                        time.sleep(min(float(flag.get("review_pause_seconds", 1.5)), 4.0))
                if any(ord(ch) > 127 for ch in txt):
                    try:
                        import pyperclip

                        pyperclip.copy(txt)
                        pyautogui.hotkey("ctrl", "v")
                    except Exception:
                        pyautogui.write(txt, interval=0.02)
                else:
                    pyautogui.write(txt, interval=0.02)
                if act.get("enter"):
                    pyautogui.press("enter")
                executed.append(f"write({len(txt)} chars)")
            elif atype == "scroll":
                amt = int(act.get("amount", -300))
                pyautogui.scroll(amt)
                executed.append(f"scroll({amt})")
            elif atype == "wait":
                w = max(0.05, min(float(act.get("seconds", 0.5)), 5.0))
                time.sleep(w)
                executed.append(f"wait({w}s)")

        if wait_after_seconds > 0:
            time.sleep(min(float(wait_after_seconds), 4.0))

        shot_path, shot_meta = _capture_screen_jpg(settings, monitor=monitor)
        diff_pct = _compute_image_diff_pct(last_shot["path"], shot_path)
        last_shot["path"] = shot_path
        stagnant = int(last_shot.get("stagnant", 0))
        if diff_pct is not None and diff_pct < 0.8:
            stagnant += 1
        else:
            stagnant = 0
        last_shot["stagnant"] = stagnant

        logger.info(
            "gui_act_and_observe space=%s executed=%s window=%r diff=%.2f%% stagnant=%d",
            coord_space,
            executed,
            shot_meta.get("active_window", ""),
            diff_pct if diff_pct is not None else -1.0,
            stagnant,
        )

        result_payload: dict[str, Any] = {
            "ok": True,
            "coord_space_used": coord_space,
            "executed": executed,
            "image_path": str(shot_path),
            "original_size": {"width": shot_meta["width"], "height": shot_meta["height"]},
            "saved_size": shot_meta["saved_size"],
            "scale_x": shot_meta["scale_x"],
            "scale_y": shot_meta["scale_y"],
            "monitor_origin": shot_meta["monitor_origin"],
            "active_window": shot_meta["active_window"],
            "screen_changed_pct": diff_pct,
            "stagnant_steps": stagnant,
            "note": (
                "Eylemler uygulandı ve yeni ekran görüntüsü eklendi. "
                "Görselden koordinat seçerken `coord_space='normalized_1000'` (0-1000 aralığı) kullan; "
                "chess.com gibi HTML5 oyunlarda sürükle-bırak çalışmazsa önce taşa tıklayıp sonra hedef kareye tıkla."
            ),
        }
        if stagnant >= 3:
            result_payload["warning"] = (
                f"EKRAN {stagnant} ADIMDIR DEĞİŞMEDİ! Aynı tıklama/tuşu tekrarlama. "
                "Döngüyü durdur, mevcut ekranda ne gördüğünü ve neden ilerleyemediğini kullanıcıya açıkça bildir."
            )
        elif stagnant >= 1:
            result_payload["warning"] = (
                "EKRAN DEĞİŞMEDİ! Aynı koordinatı/tuşu tekrarlama. Farklı bir koordinat dene, "
                "önce `window_control('focus', ...)` ile pencereyi öne getir veya `esc` / `enter` / farklı bir kısayol kullan."
            )
        return result_payload

    registry.register(
        name="discover_installed_apps",
        description=(
            "Masaüstü ve Başlat Menüsündeki tüm uygulama, oyun ve kısayolları (.lnk, .url, .exe) "
            "tarayıp isme göre eşleşenleri listeler."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Aranacak oyun veya uygulama adı (boş bırakılırsa tümü)."},
                "limit": {"type": "integer", "default": 40},
            },
        },
        handler=discover_installed_apps,
    )

    def _launch_and_optional_capture(
        target: str,
        wait_seconds: float = 1.8,
        capture_after: bool = True,
        monitor: int = 1,
    ) -> dict[str, Any]:
        result = launch_any_app(target=target, wait_seconds=wait_seconds)
        if result.get("ok") and capture_after:
            try:
                shot_path, orig_size = _capture_screen_jpg(settings, monitor=monitor)
                last_shot["path"] = shot_path
                result["image_path"] = str(shot_path)
                result["original_size"] = orig_size
                result["note"] = (
                    "Uygulama/site açıldı ve ekran görüntüsü analiz için eklendi. "
                    "(Acil durdurma: fareyi sol üst köşeye çek.)"
                )
            except Exception as exc:
                result["capture_error"] = str(exc)
        return result

    registry.register(
        name="launch_any_app",
        description=(
            "Bilgisayardaki herhangi bir oyun, uygulama, web sitesi (Google, YouTube, Gmail vb.), "
            "Steam/Epic .url kısayolu, .lnk dosyası veya program adını Türkçe/İngilizce takma adlarla "
            "ve bulanık eşleştirmeyle bulup başlatır; istenirse açılış sonrası ekran görüntüsünü de döner."
        ),
        parameters={
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": (
                        "Oyun/uygulama/site adı, URL, dosya yolu veya URI "
                        "(ör. 'Google', 'YouTube', 'Not Defteri', 'FC 27', 'Football Manager', 'Chrome')."
                    ),
                },
                "wait_seconds": {"type": "number", "default": 1.8},
                "capture_after": {
                    "type": "boolean",
                    "default": True,
                    "description": "True ise açılış sonrası ekran görüntüsü alıp görsel analiz için ekler.",
                },
                "monitor": {"type": "integer", "default": 1},
            },
            "required": ["target"],
        },
        handler=_launch_and_optional_capture,
    )

    registry.register(
        name="gui_hold_key",
        description="Belirtilen klavye tuşunu (ör. 'w', 'a', 's', 'd', 'space', 'shift', 'up') belirli bir süre basılı tutar.",
        parameters={
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "duration_seconds": {"type": "number", "default": 0.5},
            },
            "required": ["key"],
        },
        handler=gui_hold_key,
    )

    registry.register(
        name="gui_drag",
        description="Fareyi (x1, y1) noktasından (x2, y2) noktasına sürükler.",
        parameters={
            "type": "object",
            "properties": {
                "x1": {"type": "integer"},
                "y1": {"type": "integer"},
                "x2": {"type": "integer"},
                "y2": {"type": "integer"},
                "duration": {"type": "number", "default": 0.35},
                "button": {"type": "string", "enum": ["left", "right"], "default": "left"},
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
        handler=gui_drag,
    )

    registry.register(
        name="gui_move_mouse",
        description="Fare imlecini ekranda belirtilen (x, y) koordinatına taşır.",
        parameters={
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "duration": {"type": "number", "default": 0.15},
            },
            "required": ["x", "y"],
        },
        handler=gui_move_mouse,
    )

    registry.register(
        name="gui_act_and_observe",
        description=(
            "Bilgisayar veya oyun kontrolü için bir dizi fare/klavye eylemini (click, move, drag, key, hold, "
            "hotkey, write, scroll, wait) uygular, bekler, yeni ekran görüntüsünü alıp görsel değişim yüzdesini "
            "(screen_changed_pct) döndürür. Görselden koordinat seçerken coord_space='normalized_1000' (0–1000) "
            "kullanmak piksel ölçekleme hatasını önler."
        ),
        parameters={
            "type": "object",
            "properties": {
                "actions": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": (
                        "Uygulanacak eylem listesi (en fazla 12 adım). Örn: "
                        "{'type':'click','x':500,'y':500} veya {'type':'drag','x1':400,'y1':700,'x2':400,'y2':500}."
                    ),
                },
                "coord_space": {
                    "type": "string",
                    "enum": ["normalized_1000", "image", "physical"],
                    "default": "physical",
                    "description": (
                        "Koordinat sistemi: 'normalized_1000' (önerilen, 0..1000), "
                        "'image' (önizleme görsel pikselleri) veya 'physical' (ham ekran pikselleri)."
                    ),
                },
                "wait_after_seconds": {"type": "number", "default": 0.4},
                "monitor": {"type": "integer", "default": 1},
            },
            "required": ["actions"],
        },
        handler=gui_act_and_observe,
    )

    registry.register(
        name="save_game_playbook",
        description=(
            "Bir oyun veya uygulama hakkında öğrenilen tuş kontrollerini, taktikleri ve dersleri kalıcı "
            "hafızaya (game_playbooks) kaydeder; bir sonraki açılışta daha iyi oynamanı sağlar."
        ),
        parameters={
            "type": "object",
            "properties": {
                "app_name": {"type": "string"},
                "controls": {"type": "string", "description": "Öğrenilen tuşlar/kontroller."},
                "strategy": {"type": "string", "description": "İşe yarayan strateji/taktik."},
                "lessons": {"type": "string", "description": "Bu denemede çıkarılan ders veya hata."},
            },
            "required": ["app_name"],
        },
        handler=store.save_playbook,
    )

    registry.register(
        name="get_game_playbook",
        description="Belirtilen oyun veya uygulama için daha önce öğrenilmiş kontrol ve strateji rehberini getirir.",
        parameters={
            "type": "object",
            "properties": {"app_name": {"type": "string"}},
            "required": ["app_name"],
        },
        handler=store.get_playbook,
    )

    registry.register(
        name="list_game_playbooks",
        description="Öğrenilmiş tüm oyun ve uygulama rehberlerini (playbook) listeler.",
        parameters={"type": "object", "properties": {}},
        handler=store.list_playbooks,
    )

    return store
