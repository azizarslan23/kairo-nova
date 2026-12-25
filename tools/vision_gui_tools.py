"""Screen capture (mss/Pillow), zero-dependency Windows 11 native OCR, and Unicode-safe GUI control."""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from config import Settings
from tools.registry import ToolRegistry

_DPI_INITIALIZED = False


def ensure_dpi_aware() -> None:
    """Enable Per-Monitor DPI awareness on Windows so mss pixels match pyautogui coordinates."""
    global _DPI_INITIALIZED
    if _DPI_INITIALIZED:
        return
    _DPI_INITIALIZED = True
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def get_active_window_title() -> str:
    """Return the title of the currently focused Windows window."""
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def _normalize_tr(text: str) -> str:
    """Case-fold and fold Turkish diacritics so OCR matching handles İ/i, I/ı, ş/s, ğ/g, etc."""
    s = (text or "").replace("İ", "i").replace("I", "i").replace("ı", "i").lower()
    s = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in s if not unicodedata.combining(ch)).strip()


_GRID_CACHE_BGR: dict[tuple[int, int], tuple[Any, Any]] = {}


def _get_cv2_grid_cache(w: int, h: int) -> tuple[Any, Any]:
    """Cache pre-rendered 0..1000 coordinate grid overlay & alpha mask per resolution."""
    key = (w, h)
    cached = _GRID_CACHE_BGR.get(key)
    if cached is not None:
        return cached
    import cv2
    import numpy as np

    overlay = np.zeros((h, w, 3), dtype=np.uint8)
    mask = np.zeros((h, w), dtype=bool)
    line_bgr = (248, 189, 56)  # cyan
    pill_bgr = (42, 23, 15)    # dark slate
    txt_bgr = (254, 242, 224)  # bright cyan-white

    for v in range(100, 1000, 100):
        x = int(round((v / 1000.0) * w))
        y = int(round((v / 1000.0) * h))
        cv2.line(overlay, (x, 0), (x, h), line_bgr, 1)
        mask[:, max(0, x) : min(w, x + 1)] = True
        cv2.line(overlay, (0, y), (w, y), line_bgr, 1)
        mask[max(0, y) : min(h, y + 1), :] = True

        lbl = str(v)
        cv2.rectangle(overlay, (x - 14, 1), (x + 14, 15), pill_bgr, -1)
        mask[1:16, max(0, x - 14) : min(w, x + 15)] = True
        cv2.putText(overlay, lbl, (x - 11, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.34, txt_bgr, 1, cv2.LINE_AA)

        cv2.rectangle(overlay, (1, y - 7), (29, y + 7), pill_bgr, -1)
        mask[max(0, y - 7) : min(h, y + 8), 1:30] = True
        cv2.putText(overlay, lbl, (3, y + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.34, txt_bgr, 1, cv2.LINE_AA)

    if len(_GRID_CACHE_BGR) > 6:
        _GRID_CACHE_BGR.clear()
    _GRID_CACHE_BGR[key] = (overlay, mask)
    return overlay, mask


def annotate_vision_frame_data_url(
    source: bytes | Path | str,
    last_click_norm: tuple[float, float] | None = None,
    quality: int = 68,
) -> str | None:
    """Overlay a cached 0..1000 coordinate grid + optional red last-click crosshair in RAM (OpenCV fast-path)."""
    import base64

    raw_bytes: bytes | None = None
    if isinstance(source, (bytes, bytearray)):
        raw_bytes = bytes(source)
    else:
        p = Path(source)
        if not p.exists():
            return None
        raw_bytes = p.read_bytes()

    if not raw_bytes:
        return None

    # Fast OpenCV path (cached grid mask, ~3-5x faster than PIL alpha_composite)
    try:
        import cv2
        import numpy as np

        arr = np.frombuffer(raw_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is not None:
            h, w = frame.shape[:2]
            overlay, mask = _get_cv2_grid_cache(w, h)
            frame[mask] = (frame[mask].astype(np.uint16) * 102 + overlay[mask].astype(np.uint16) * 154 >> 8).astype(np.uint8)

            if last_click_norm is not None:
                nx, ny = last_click_norm
                cx = max(2, min(w - 3, int(round((nx / 1000.0) * w))))
                cy = max(2, min(h - 3, int(round((ny / 1000.0) * h))))
                r = 12
                red = (68, 68, 239)
                cv2.circle(frame, (cx, cy), r, red, 3, cv2.LINE_AA)
                cv2.line(frame, (cx - r - 6, cy), (cx + r + 6, cy), red, 2)
                cv2.line(frame, (cx, cy - r - 6), (cx, cy + r + 6), red, 2)
                cv2.circle(frame, (cx, cy), 3, (138, 240, 254), -1)

            ok, enc = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), max(40, min(int(quality), 90))])
            if ok:
                b64 = base64.b64encode(enc.tobytes()).decode("ascii")
                return f"data:image/jpeg;base64,{b64}"
    except Exception:
        pass

    try:
        import io
        from PIL import Image, ImageDraw

        with Image.open(io.BytesIO(raw_bytes)) as im:
            base = im.convert("RGBA")
        w, h = base.size
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        line_color = (56, 189, 248, 72)
        bg_pill = (15, 23, 42, 165)
        txt_color = (224, 242, 254, 235)

        for v in range(100, 1000, 100):
            x = int(round((v / 1000.0) * w))
            y = int(round((v / 1000.0) * h))
            draw.line([(x, 0), (x, h)], fill=line_color, width=1)
            lbl = str(v)
            draw.rectangle([x - 13, 1, x + 13, 14], fill=bg_pill)
            draw.text((x - 10, 2), lbl, fill=txt_color)
            draw.line([(0, y), (w, y)], fill=line_color, width=1)
            draw.rectangle([1, y - 7, 26, y + 7], fill=bg_pill)
            draw.text((3, y - 6), lbl, fill=txt_color)

        if last_click_norm is not None:
            nx, ny = last_click_norm
            cx = max(2, min(w - 3, int(round((nx / 1000.0) * w))))
            cy = max(2, min(h - 3, int(round((ny / 1000.0) * h))))
            r = 12
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(239, 68, 68, 240), width=3)
            draw.line([(cx - r - 6, cy), (cx + r + 6, cy)], fill=(239, 68, 68, 240), width=2)
            draw.line([(cx, cy - r - 6), (cx, cy + r + 6)], fill=(239, 68, 68, 240), width=2)
            draw.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], fill=(254, 240, 138, 255))

        merged = Image.alpha_composite(base, overlay).convert("RGB")
        buf = io.BytesIO()
        merged.save(buf, format="JPEG", quality=max(40, min(int(quality), 90)))
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"
    except Exception:
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"


def _run_windows_native_ocr(image_path: Path, lang_hint: str = "tr") -> dict[str, Any]:
    """Run built-in Windows 10/11 WinRT OCR via PowerShell with zero external installs."""
    ps_script = r"""
param([string]$ImgPath, [string]$LangHint)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null
[Windows.Storage.StorageFile, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function AwaitOp($WinRtOp, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $task = $asTask.Invoke($null, @($WinRtOp))
    $task.Wait() | Out-Null
    return $task.Result
}

$file = AwaitOp ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImgPath)) ([Windows.Storage.StorageFile])
$stream = AwaitOp ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
try {
    $decoder = AwaitOp ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = AwaitOp ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
} finally {
    $stream.Dispose()
}

$engine = $null
if ($LangHint) {
    $avail = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages
    foreach ($lang in $avail) {
        if ($lang.LanguageTag.ToLower().StartsWith($LangHint.ToLower())) {
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
            if ($engine) { break }
        }
    }
}
if (-not $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if (-not $engine) {
    throw "No Windows OCR language pack available."
}

$ocrResult = AwaitOp ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$lines = @()
foreach ($line in $ocrResult.Lines) {
    $words = @()
    $minX = [double]::MaxValue; $minY = [double]::MaxValue
    $maxX = 0.0; $maxY = 0.0
    foreach ($w in $line.Words) {
        $r = $w.BoundingRect
        $x = [int][Math]::Round($r.X)
        $y = [int][Math]::Round($r.Y)
        $bw = [int][Math]::Round($r.Width)
        $bh = [int][Math]::Round($r.Height)
        if ($r.X -lt $minX) { $minX = $r.X }
        if ($r.Y -lt $minY) { $minY = $r.Y }
        if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
        if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }
        $words += [PSCustomObject]@{ text = $w.Text; x = $x; y = $y; w = $bw; h = $bh }
    }
    $lx = if ($minX -lt [double]::MaxValue) { [int][Math]::Round($minX) } else { 0 }
    $ly = if ($minY -lt [double]::MaxValue) { [int][Math]::Round($minY) } else { 0 }
    $lw = [int][Math]::Round([Math]::Max(0.0, $maxX - $lx))
    $lh = [int][Math]::Round([Math]::Max(0.0, $maxY - $ly))
    $lines += [PSCustomObject]@{ text = $line.Text; x = $lx; y = $ly; w = $lw; h = $lh; words = $words }
}
$out = [PSCustomObject]@{
    ok = $true
    engine = "windows_native_ocr"
    language = $engine.RecognizerLanguage.LanguageTag
    text = $ocrResult.Text
    lines = $lines
}
$out | ConvertTo-Json -Depth 5 -Compress
"""
    script_path = Path(tempfile.gettempdir()) / "kairo_win_ocr.ps1"
    if not script_path.exists() or script_path.read_text(encoding="utf-8", errors="ignore") != ps_script:
        script_path.write_text(ps_script, encoding="utf-8")

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-ImgPath",
            str(image_path),
            "-LangHint",
            lang_hint,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=25,
        creationflags=creationflags,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        return {"ok": False, "error": f"Windows native OCR hatası: {err[:300]}"}
    raw = (proc.stdout or "").strip()
    if not raw:
        return {"ok": False, "error": "Windows native OCR boş çıktı döndürdü."}
    # Strip any stray warning lines before JSON
    json_start = raw.find("{")
    if json_start > 0:
        raw = raw[json_start:]
    return json.loads(raw, strict=False)


def _run_pytesseract_ocr(img: Any) -> dict[str, Any]:
    """Run pytesseract OCR if installed (supports tur+eng when available)."""
    import pytesseract

    lang = "eng"
    try:
        langs = pytesseract.get_languages(config="")
        if "tur" in langs and "eng" in langs:
            lang = "tur+eng"
        elif "tur" in langs:
            lang = "tur"
    except Exception:
        pass

    data = pytesseract.image_to_data(img, lang=lang, output_type=pytesseract.Output.DICT)
    lines_map: dict[tuple[int, int, int], dict[str, Any]] = {}
    all_words: list[str] = []
    for i, word in enumerate(data.get("text", [])):
        w = (word or "").strip()
        if not w:
            continue
        all_words.append(w)
        key = (
            int(data.get("block_num", [0])[i]),
            int(data.get("par_num", [0])[i]),
            int(data.get("line_num", [0])[i]),
        )
        lx = int(data["left"][i])
        ly = int(data["top"][i])
        lw = int(data["width"][i])
        lh = int(data["height"][i])
        entry = lines_map.setdefault(
            key, {"words": [], "min_x": lx, "min_y": ly, "max_x": lx + lw, "max_y": ly + lh}
        )
        entry["words"].append({"text": w, "x": lx, "y": ly, "w": lw, "h": lh})
        entry["min_x"] = min(entry["min_x"], lx)
        entry["min_y"] = min(entry["min_y"], ly)
        entry["max_x"] = max(entry["max_x"], lx + lw)
        entry["max_y"] = max(entry["max_y"], ly + lh)

    lines: list[dict[str, Any]] = []
    for entry in lines_map.values():
        lines.append(
            {
                "text": " ".join(w["text"] for w in entry["words"]),
                "x": entry["min_x"],
                "y": entry["min_y"],
                "w": entry["max_x"] - entry["min_x"],
                "h": entry["max_y"] - entry["min_y"],
                "words": entry["words"],
            }
        )
    return {
        "ok": True,
        "engine": "pytesseract",
        "language": lang,
        "text": "\n".join(line["text"] for line in lines),
        "lines": lines,
    }


def _grab_screen_image(monitor: int = 1, region: dict[str, int] | None = None) -> tuple[Any, dict[str, int]]:
    """Capture a monitor or region using mss with DPI awareness enabled."""
    import mss
    from PIL import Image

    ensure_dpi_aware()
    with mss.mss() as sct:
        if region:
            box = {
                "left": int(region["x"]),
                "top": int(region["y"]),
                "width": max(1, int(region["width"])),
                "height": max(1, int(region["height"])),
            }
        else:
            idx = monitor if 0 <= monitor < len(sct.monitors) else 1
            box = dict(sct.monitors[idx])
        raw = sct.grab(box)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    return img, box


def run_ocr_on_image(img: Any, lang_hint: str = "tr") -> dict[str, Any]:
    """Run best available OCR engine (Windows 11 native OCR first, pytesseract fallback)."""
    tmp_path: Path | None = None
    errors: list[str] = []

    if os.name == "nt":
        try:
            fd, name = tempfile.mkstemp(prefix="kairo_ocr_", suffix=".png")
            os.close(fd)
            tmp_path = Path(name)
            img.save(tmp_path, format="PNG")
            res = _run_windows_native_ocr(tmp_path, lang_hint=lang_hint)
            if res.get("ok"):
                return res
            errors.append(str(res.get("error", "windows_native_ocr failed")))
        except Exception as exc:
            errors.append(f"windows_native_ocr: {exc}")
        finally:
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    try:
        return _run_pytesseract_ocr(img)
    except Exception as exc:
        errors.append(f"pytesseract: {exc}")

    return {
        "ok": False,
        "error": "OCR motoru çalıştırılamadı: " + " | ".join(errors),
    }


def _find_ocr_matches(ocr_result: dict[str, Any], query: str, offset_x: int = 0, offset_y: int = 0) -> list[dict[str, Any]]:
    """Match multi-word phrases and single words with Turkish-safe normalization."""
    q_norm = _normalize_tr(query)
    if not q_norm:
        return []
    matches: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int]] = set()

    for line in ocr_result.get("lines", []):
        line_text = str(line.get("text", "")).strip()
        if not line_text:
            continue
        # Word-level exact/substring match (best click precision for single words)
        for word in line.get("words", []):
            w_text = str(word.get("text", "")).strip()
            if q_norm in _normalize_tr(w_text):
                cx = offset_x + int(word.get("x", 0)) + int(word.get("w", 0)) // 2
                cy = offset_y + int(word.get("y", 0)) + int(word.get("h", 0)) // 2
                sig = (w_text.lower(), cx // 6, cy // 6)
                if sig not in seen:
                    seen.add(sig)
                    matches.append({"text": w_text, "line": line_text, "x": cx, "y": cy, "match_type": "word"})

        # Phrase/line-level match (critical for multi-word queries like "Dosya Kaydet")
        if " " in q_norm and q_norm in _normalize_tr(line_text):
            cx = offset_x + int(line.get("x", 0)) + int(line.get("w", 0)) // 2
            cy = offset_y + int(line.get("y", 0)) + int(line.get("h", 0)) // 2
            sig = (line_text.lower(), cx // 6, cy // 6)
            if sig not in seen:
                seen.add(sig)
                matches.append({"text": line_text, "line": line_text, "x": cx, "y": cy, "match_type": "phrase"})

    return matches


def register_vision_gui_tools(registry: ToolRegistry, settings: Settings) -> None:
    """Register upgraded DPI-aware screenshot, native OCR, and Unicode-safe GUI automation tools."""

    def take_screenshot(monitor: int = 1, max_width: int = 1280) -> dict[str, Any]:
        from PIL import Image

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path: Path = settings.screenshots_dir / f"screen_{ts}.jpg"
        img, mon = _grab_screen_image(monitor=monitor)

        orig_w, orig_h = img.size
        saved_w, saved_h = orig_w, orig_h
        if orig_w > max_width:
            ratio = max_width / orig_w
            saved_w = max_width
            saved_h = int(orig_h * ratio)
            img = img.resize((saved_w, saved_h), Image.Resampling.LANCZOS)

        img.save(out_path, format="JPEG", quality=82, optimize=True)
        return {
            "ok": True,
            "image_path": str(out_path),
            "original_size": {"width": orig_w, "height": orig_h},
            "saved_size": {"width": saved_w, "height": saved_h},
            "scale_x": round(orig_w / max(1, saved_w), 4),
            "scale_y": round(orig_h / max(1, saved_h), 4),
            "monitor_origin": {"left": mon["left"], "top": mon["top"]},
            "active_window": get_active_window_title(),
            "note": "Ekran görüntüsü alındı. Koordinat tıklarken scale_x/scale_y ve monitor_origin değerlerini dikkate al.",
        }

    def get_screen_size() -> dict[str, Any]:
        import pyautogui

        ensure_dpi_aware()
        w, h = pyautogui.size()
        x, y = pyautogui.position()
        return {
            "ok": True,
            "width": w,
            "height": h,
            "mouse_x": x,
            "mouse_y": y,
            "active_window": get_active_window_title(),
        }

    def gui_click(
        x: int,
        y: int,
        button: str = "left",
        clicks: int = 1,
        coord_space: str = "normalized_1000",
        monitor: int = 1,
    ) -> dict[str, Any]:
        import time as _time

        import mss
        import pyautogui

        ensure_dpi_aware()
        pyautogui.FAILSAFE = True
        with mss.mss() as sct:
            idx = monitor if 0 <= monitor < len(sct.monitors) else 1
            mon = sct.monitors[idx]
            left, top = int(mon["left"]), int(mon["top"])
            ow, oh = int(mon["width"]), int(mon["height"])

        space = (coord_space or "normalized_1000").lower().strip()
        if space in {"normalized_1000", "norm_1000", "normalized", "norm"}:
            tx = left + int(round((float(x) / 1000.0) * ow))
            ty = top + int(round((float(y) / 1000.0) * oh))
        else:
            tx, ty = int(round(float(x))), int(round(float(y)))

        tx = max(left + 2, min(tx, left + ow - 3))
        ty = max(top + 2, min(ty, top + oh - 3))

        pyautogui.moveTo(tx, ty, duration=0.05)
        ax, ay = pyautogui.position()
        if abs(ax - tx) > 20 or abs(ay - ty) > 20:
            try:
                ctypes.windll.user32.SetCursorPos(tx, ty)
                _time.sleep(0.02)
                ax, ay = pyautogui.position()
            except Exception:
                pass
        pyautogui.click(x=tx, y=ty, clicks=clicks, button=button)
        return {
            "ok": True,
            "clicked": {"x": tx, "y": ty, "button": button, "clicks": clicks},
            "coord_space": space,
            "cursor_actual": {"x": ax, "y": ay},
            "cursor_matched": abs(ax - tx) <= 20 and abs(ay - ty) <= 20,
        }

    def gui_type(text: str, interval: float = 0.02, press_enter: bool = False) -> dict[str, Any]:
        import pyautogui

        ensure_dpi_aware()
        pyautogui.FAILSAFE = True
        is_ascii = all(ord(ch) < 128 for ch in text)
        method = "pyautogui"
        if is_ascii:
            pyautogui.write(text, interval=interval)
        else:
            # Turkish characters (ğ, ş, ı, İ, ö, ü, ç) are dropped by pyautogui.write -> use clipboard paste
            try:
                import pyperclip

                prev = None
                try:
                    prev = pyperclip.paste()
                except Exception:
                    pass
                pyperclip.copy(text)
                pyautogui.hotkey("ctrl", "v")
                if prev is not None:
                    try:
                        import time
                        time.sleep(0.08)
                        pyperclip.copy(prev)
                    except Exception:
                        pass
                method = "clipboard_unicode"
            except Exception:
                pyautogui.write(text, interval=interval)
                method = "pyautogui_fallback"
        if press_enter:
            pyautogui.press("enter")
        return {"ok": True, "typed_chars": len(text), "press_enter": press_enter, "method": method}

    def gui_hotkey(keys: list[str]) -> dict[str, Any]:
        import pyautogui

        ensure_dpi_aware()
        pyautogui.FAILSAFE = True
        pyautogui.hotkey(*keys)
        return {"ok": True, "hotkey": keys}

    def gui_scroll(amount: int) -> dict[str, Any]:
        import pyautogui

        ensure_dpi_aware()
        pyautogui.scroll(amount)
        return {"ok": True, "scrolled": amount}

    def screen_read_text(
        monitor: int = 1,
        x: int | None = None,
        y: int | None = None,
        width: int | None = None,
        height: int | None = None,
        lang: str = "tr",
    ) -> dict[str, Any]:
        """Read all visible text from the screen or a cropped region using zero-dependency Windows 11 OCR."""
        region = None
        if x is not None and y is not None and width is not None and height is not None:
            region = {"x": x, "y": y, "width": width, "height": height}
        img, box = _grab_screen_image(monitor=monitor, region=region)
        ocr = run_ocr_on_image(img, lang_hint=lang)
        if not ocr.get("ok"):
            return ocr

        compact_lines = [
            {
                "text": line.get("text", ""),
                "x": box["left"] + int(line.get("x", 0)),
                "y": box["top"] + int(line.get("y", 0)),
                "w": int(line.get("w", 0)),
                "h": int(line.get("h", 0)),
            }
            for line in ocr.get("lines", [])[:80]
        ]
        return {
            "ok": True,
            "engine": ocr.get("engine"),
            "language": ocr.get("language"),
            "active_window": get_active_window_title(),
            "region": box,
            "text": (ocr.get("text") or "")[:6000],
            "lines": compact_lines,
            "line_count": len(ocr.get("lines", [])),
        }

    def screen_ocr_find_text(
        query: str,
        click_match: bool = False,
        monitor: int = 1,
        lang: str = "tr",
    ) -> dict[str, Any]:
        """Find word or multi-word Turkish/English text on screen via native Windows OCR and optionally click it."""
        img, mon = _grab_screen_image(monitor=monitor)
        ocr = run_ocr_on_image(img, lang_hint=lang)
        if not ocr.get("ok"):
            return ocr

        matches = _find_ocr_matches(ocr, query, offset_x=mon["left"], offset_y=mon["top"])
        if click_match and matches:
            import pyautogui

            ensure_dpi_aware()
            pyautogui.FAILSAFE = True
            pyautogui.click(x=matches[0]["x"], y=matches[0]["y"])
            return {
                "ok": True,
                "engine": ocr.get("engine"),
                "clicked": matches[0],
                "total_matches": len(matches),
            }

        return {
            "ok": True,
            "engine": ocr.get("engine"),
            "language": ocr.get("language"),
            "query": query,
            "matches": matches[:20],
            "total_matches": len(matches),
        }

    registry.register(
        name="take_screenshot",
        description="Windows masaüstünün ekran görüntüsünü alır. Çözünürlük, ölçek (scale_x/scale_y) ve aktif pencere bilgisini döndürür.",
        parameters={
            "type": "object",
            "properties": {
                "monitor": {"type": "integer", "default": 1, "description": "Monitör numarası (varsayılan 1)"},
                "max_width": {"type": "integer", "default": 1280},
            },
        },
        handler=take_screenshot,
    )

    registry.register(
        name="get_screen_size",
        description="DPI duyarlı ekran çözünürlüğünü, fare imleci konumunu ve aktif pencere başlığını döndürür.",
        parameters={"type": "object", "properties": {}},
        handler=get_screen_size,
    )

    registry.register(
        name="gui_click",
        description=(
            "Ekrandaki belirtilen (x, y) koordinatına DPI duyarlı fare ile tıklar. "
            "Varsayılan coord_space='normalized_1000' (0–1000 ızgarasıyla birebir uyumlu) olarak çalışır."
        ),
        parameters={
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "clicks": {"type": "integer", "default": 1},
                "coord_space": {
                    "type": "string",
                    "enum": ["normalized_1000", "physical"],
                    "default": "normalized_1000",
                },
                "monitor": {"type": "integer", "default": 1},
            },
            "required": ["x", "y"],
        },
        handler=gui_click,
    )

    registry.register(
        name="gui_type",
        description="Aktif pencereye klavye ile metin yazar (Türkçe karakterler ve emoji dahil Unicode destekli).",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "interval": {"type": "number", "default": 0.02},
                "press_enter": {"type": "boolean", "default": False},
            },
            "required": ["text"],
        },
        handler=gui_type,
    )

    registry.register(
        name="gui_hotkey",
        description="Klavye kısayol tuşlarına basar (ör. ['ctrl', 'c'], ['alt', 'tab'], ['win', 'd']).",
        parameters={
            "type": "object",
            "properties": {
                "keys": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["keys"],
        },
        handler=gui_hotkey,
    )

    registry.register(
        name="gui_scroll",
        description="Fare tekerleğini yukarı (pozitif) veya aşağı (negatif) kaydırır.",
        parameters={
            "type": "object",
            "properties": {
                "amount": {"type": "integer", "description": "Örn: -400 aşağı, 400 yukarı"},
            },
            "required": ["amount"],
        },
        handler=gui_scroll,
    )

    registry.register(
        name="screen_read_text",
        description="Ekrandaki (veya belirtilen bölgedeki) tüm yazıları Windows 11 yerleşik OCR ile ücretsiz okur ve koordinatlı satırlar döndürür.",
        parameters={
            "type": "object",
            "properties": {
                "monitor": {"type": "integer", "default": 1},
                "x": {"type": "integer", "description": "İsteğe bağlı bölge sol koordinatı"},
                "y": {"type": "integer", "description": "İsteğe bağlı bölge üst koordinatı"},
                "width": {"type": "integer", "description": "İsteğe bağlı bölge genişliği"},
                "height": {"type": "integer", "description": "İsteğe bağlı bölge yüksekliği"},
                "lang": {"type": "string", "default": "tr", "description": "Dil ipucu (tr, en)"},
            },
        },
        handler=screen_read_text,
    )

    registry.register(
        name="screen_ocr_find_text",
        description="Ekrandaki tek veya çok kelimeli yazıları (Türkçe karakter duyarlı) yerel OCR ile bulur ve istenirse koordinatına tıklar.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Ekranda aranacak kelime veya ifade."},
                "click_match": {"type": "boolean", "default": False, "description": "İlk eşleşmeye otomatik tıkla."},
                "monitor": {"type": "integer", "default": 1},
                "lang": {"type": "string", "default": "tr"},
            },
            "required": ["query"],
        },
        handler=screen_ocr_find_text,
    )
