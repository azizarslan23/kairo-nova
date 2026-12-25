"""K.A.I.R.O. Standalone Desktop App Window Launcher.

Replaces opening a normal browser tab with a true app window:
1. Waits until the FastAPI backend (`http://localhost:8765/api/status`) is ready.
2. Uses PyQt6 `QWebEngineView` if available (embedded native app window).
3. Falls back cleanly to Microsoft Edge or Google Chrome `--app=` mode
   (frameless standalone window: no tabs, no address bar, no bookmarks).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

APP_URL = os.getenv("KAIRO_APP_URL", "http://localhost:8765")
STATUS_URL = f"{APP_URL}/api/status"


def wait_for_backend(timeout_s: float = 35.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(STATUS_URL, timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(0.4)
    return False


def try_pyqt_webengine() -> bool:
    try:
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QColor
        from PyQt6.QtWebEngineWidgets import QWebEngineView
        from PyQt6.QtWidgets import QApplication, QMainWindow
    except Exception:
        return False

    app = QApplication(sys.argv)
    app.setApplicationName("K.A.I.R.O.")
    win = QMainWindow()
    win.setWindowTitle("K.A.I.R.O. — Kontrol Merkezi")
    win.resize(1280, 820)
    win.setStyleSheet("background-color: #050911;")

    view = QWebEngineView(win)
    view.page().setBackgroundColor(QColor("#050911"))
    view.load(QUrl(APP_URL))
    win.setCentralWidget(view)
    win.show()
    app.exec()
    return True


def find_app_browser() -> str | None:
    candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return None


def launch_browser_app_window() -> bool:
    exe = find_app_browser()
    if not exe:
        return False
    subprocess.Popen(
        [
            exe,
            f"--app={APP_URL}",
            "--window-size=1280,820",
            "--disable-features=Translate",
            "--no-first-run",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return True


def main() -> int:
    ready = wait_for_backend(timeout_s=35.0)
    if not ready:
        # Still try to open so user can see diagnostics if backend failed
        pass

    if try_pyqt_webengine():
        return 0
    if launch_browser_app_window():
        return 0

    import webbrowser
    webbrowser.open(APP_URL)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
