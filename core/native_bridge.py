"""K.A.I.R.O. Native Bridge — Python ↔ Rust Core ↔ C++20 Vision.

Automatically uses compiled native binaries when available:
- Rust: `native/rust-core/target/release/kairo-rust-core.exe` (JSON-line IPC)
- C++ : `native/cpp-vision/build/Release/kairo_vision.dll` (ctypes C ABI)

Falls back cleanly and transparently to Python if the binaries have not been
built yet on this machine.
"""

from __future__ import annotations

import ctypes
import json
import logging
import subprocess
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger("kairo.native")

BASE_DIR = Path(__file__).resolve().parent.parent
RUST_BIN_CANDIDATES = [
    BASE_DIR / "native" / "rust-core" / "target" / "release" / "kairo-rust-core.exe",
    BASE_DIR / "native" / "rust-core" / "target" / "debug" / "kairo-rust-core.exe",
]
CPP_DLL_CANDIDATES = [
    BASE_DIR / "native" / "cpp-vision" / "build" / "Release" / "kairo_vision.dll",
    BASE_DIR / "native" / "cpp-vision" / "build" / "kairo_vision.dll",
    BASE_DIR / "native" / "cpp-vision" / "kairo_vision.dll",
]


class NativeBridge:
    """Thread-safe facade over optional Rust and C++ native modules."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rust_path: Path | None = self._find_first(RUST_BIN_CANDIDATES)
        self._cpp_path: Path | None = self._find_first(CPP_DLL_CANDIDATES)
        self._rust_proc: subprocess.Popen[str] | None = None
        self._cpp_lib: Any = None
        self._load_cpp()

    @staticmethod
    def _find_first(paths: list[Path]) -> Path | None:
        for path in paths:
            if path.exists():
                return path
        return None

    def _load_cpp(self) -> None:
        if not self._cpp_path:
            return
        try:
            lib = ctypes.CDLL(str(self._cpp_path))
            fn = lib.kairo_frame_diff_pct
            fn.argtypes = [
                ctypes.c_char_p,
                ctypes.c_char_p,
                ctypes.c_size_t,
                ctypes.c_uint8,
            ]
            fn.restype = ctypes.c_double
            self._cpp_lib = lib
            logger.info("C++20 vision kernel yüklendi: %s", self._cpp_path.name)
        except Exception as exc:
            logger.warning("C++ DLL yüklenemedi (%s): %s", self._cpp_path, exc)
            self._cpp_lib = None

    def _ensure_rust(self) -> subprocess.Popen[str] | None:
        if not self._rust_path:
            return None
        if self._rust_proc and self._rust_proc.poll() is None:
            return self._rust_proc
        try:
            self._rust_proc = subprocess.Popen(
                [str(self._rust_path)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
            logger.info("Rust core köprüsü başlatıldı: %s", self._rust_path.name)
            return self._rust_proc
        except Exception as exc:
            logger.warning("Rust core başlatılamadı: %s", exc)
            self._rust_proc = None
            return None

    def _rust_call(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            proc = self._ensure_rust()
            if not proc or not proc.stdin or not proc.stdout:
                return None
            try:
                proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
                if not line:
                    return None
                return json.loads(line)
            except Exception as exc:
                logger.warning("Rust IPC hatası: %s", exc)
                self.close()
                return None

    def get_cursor_pos(self) -> tuple[int, int]:
        resp = self._rust_call({"cmd": "cursor_pos"})
        if resp and resp.get("ok") and resp.get("x") is not None and resp.get("y") is not None:
            return int(resp["x"]), int(resp["y"])
        # Python fallback (Win32 ctypes)
        try:
            class _POINT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

            pt = _POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            return int(pt.x), int(pt.y)
        except Exception:
            return 0, 0

    def move_cursor(self, x: int, y: int) -> bool:
        resp = self._rust_call({"cmd": "move", "x": int(x), "y": int(y)})
        if resp and resp.get("ok"):
            return True
        try:
            ctypes.windll.user32.SetCursorPos(int(x), int(y))
            return True
        except Exception:
            return False

    def mouse_click(self, button: str = "left") -> bool:
        resp = self._rust_call({"cmd": "click", "button": button})
        if resp and resp.get("ok"):
            return True
        return False

    def get_foreground_window_title(self) -> str:
        resp = self._rust_call({"cmd": "active_window"})
        if resp and resp.get("ok") and resp.get("note"):
            return str(resp["note"])
        try:
            hwnd = ctypes.windll.user32.GetForegroundWindow()
            length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return ""
            buf = ctypes.create_unicode_buffer(length + 1)
            ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
            return buf.value
        except Exception:
            return ""

    def frame_diff_pct(self, prev_gray: bytes, curr_gray: bytes, threshold: int = 18) -> float:
        size = min(len(prev_gray), len(curr_gray))
        if size == 0:
            return 100.0
        if self._cpp_lib is not None:
            return float(
                self._cpp_lib.kairo_frame_diff_pct(
                    prev_gray,
                    curr_gray,
                    ctypes.c_size_t(size),
                    ctypes.c_uint8(max(0, min(255, threshold))),
                )
            )
        # Python fallback (fast byte sampling for large frames)
        step = max(1, size // 16384)
        changed = 0
        total = 0
        for i in range(0, size, step):
            if abs(curr_gray[i] - prev_gray[i]) > threshold:
                changed += 1
            total += 1
        return (changed * 100.0) / max(1, total)

    def runtime_info(self) -> dict[str, Any]:
        return {
            "python": {
                "active": True,
                "mode": "primary",
                "detail": "FastAPI + Ajan + RAM Canlı Ekran",
            },
            "typescript": {
                "active": (BASE_DIR / "ui-ts" / "dist" / "index.html").exists(),
                "mode": "dist" if (BASE_DIR / "ui-ts" / "dist" / "index.html").exists() else "fallback_web",
                "detail": "React + Vite + TS (built)" if (BASE_DIR / "ui-ts" / "dist" / "index.html").exists() else "web/index.html aktif (ui-ts derlenmedi)",
            },
            "rust": {
                "active": self._rust_path is not None,
                "mode": "native" if self._rust_path else "python_fallback",
                "detail": str(self._rust_path.name) if self._rust_path else "İskelet hazır (cargo/rustup bekleniyor)",
            },
            "cpp": {
                "active": self._cpp_lib is not None,
                "mode": "native_dll" if self._cpp_lib else "python_fallback",
                "detail": str(self._cpp_path.name) if self._cpp_path else "İskelet hazır (CMake/MSVC bekleniyor)",
            },
        }

    def close(self) -> None:
        proc = self._rust_proc
        self._rust_proc = None
        if proc and proc.poll() is None:
            try:
                if proc.stdin:
                    proc.stdin.write('{"cmd":"exit"}\n')
                    proc.stdin.flush()
                proc.terminate()
            except Exception:
                pass


_bridge_instance: NativeBridge | None = None


def get_native_bridge() -> NativeBridge:
    global _bridge_instance
    if _bridge_instance is None:
        _bridge_instance = NativeBridge()
    return _bridge_instance
