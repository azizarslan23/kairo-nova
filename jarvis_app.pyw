"""Windowless Windows 11 launcher for J.A.R.V.I.S. Desktop App (runs via pythonw.exe)."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = DATA_DIR / "jarvis.log"

# Redirect stdout/stderr safely when launched with pythonw.exe (no console)
if sys.stdout is None:
    sys.stdout = open(LOG_FILE, "a", encoding="utf-8")  # noqa: SIM115
if sys.stderr is None:
    sys.stderr = sys.stdout

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    handlers=[RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=2, encoding="utf-8")],
)

from interfaces.desktop_app import JarvisDesktopApp  # noqa: E402


if __name__ == "__main__":
    app = JarvisDesktopApp()
    app.run()
