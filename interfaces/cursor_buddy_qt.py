"""K.A.I.R.O. Smooth GPU-Antialiased Cursor Companion (PyQt6).

- Zero Tkinter thread-safety issues or Windows DWM freezes.
- True click-through overlay (never steals focus or blocks game/app clicks).
- Displays `assets/kairo_buddy.png` with smooth scaling when available,
  otherwise draws a sleek anti-aliased radial-glow mini robot vector orb.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import QApplication, QWidget

BASE_DIR = Path(__file__).resolve().parent.parent
BUDDY_PNG = BASE_DIR / "assets" / "kairo_buddy.png"


class KairoCursorBuddy(QWidget):
    """Lightweight 72x72 floating click-through companion following the cursor."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._size = 76
        self.resize(self._size, self._size)

        self._pixmap: QPixmap | None = None
        if BUDDY_PNG.exists():
            pm = QPixmap(str(BUDDY_PNG))
            if not pm.isNull():
                self._pixmap = pm.scaled(
                    self._size - 10,
                    self._size - 10,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )

        pos = QCursor.pos()
        self._x = float(pos.x() + 22)
        self._y = float(pos.y() - 62)
        self._phase = 0.0
        self.move(int(self._x), int(self._y))

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)  # ~60 FPS silky spring easing

    def _tick(self) -> None:
        pos = QCursor.pos()
        tx = float(pos.x() + 22)
        ty = float(pos.y() - 62)
        self._x += (tx - self._x) * 0.22
        self._y += (ty - self._y) * 0.22
        self._phase += 0.09
        bob = math.sin(self._phase) * 3.0
        self.move(int(self._x), int(self._y + bob))
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        cx = self._size / 2.0
        cy = self._size / 2.0

        # Soft ambient neon glow aura
        glow = QRadialGradient(cx, cy, self._size / 2.0)
        glow.setColorAt(0.0, QColor(56, 189, 248, 95))
        glow.setColorAt(0.55, QColor(56, 189, 248, 28))
        glow.setColorAt(1.0, QColor(56, 189, 248, 0))
        p.setBrush(glow)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(0, 0, self._size, self._size)

        if self._pixmap is not None:
            ox = int((self._size - self._pixmap.width()) / 2)
            oy = int((self._size - self._pixmap.height()) / 2)
            p.drawPixmap(ox, oy, self._pixmap)
            p.end()
            return

        # Sleek anti-aliased obsidian glass mini-robot vector fallback
        body_r = 21.0
        grad = QRadialGradient(cx - 6, cy - 8, body_r * 1.4)
        grad.setColorAt(0.0, QColor(30, 41, 59, 245))
        grad.setColorAt(0.7, QColor(11, 15, 25, 248))
        grad.setColorAt(1.0, QColor(5, 8, 16, 250))

        # Cat-like tech ears
        for sign in (-1, 1):
            ear = QPainterPath()
            ear.moveTo(cx + sign * 15, cy - 10)
            ear.quadTo(cx + sign * 22, cy - 26, cx + sign * 6, cy - 19)
            ear.closeSubpath()
            p.setBrush(QColor(15, 23, 42, 245))
            p.setPen(QPen(QColor("#38BDF8"), 2.0))
            p.drawPath(ear)

        # Rounded body with glowing rim
        p.setBrush(grad)
        p.setPen(QPen(QColor("#38BDF8"), 2.2))
        p.drawEllipse(int(cx - body_r), int(cy - body_r), int(body_r * 2), int(body_r * 2))

        # Rosy glowing cheeks
        for sign in (-1, 1):
            ck = QRadialGradient(cx + sign * 11, cy + 5, 5.5)
            ck.setColorAt(0.0, QColor(251, 113, 133, 175))
            ck.setColorAt(1.0, QColor(251, 113, 133, 0))
            p.setBrush(ck)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(int(cx + sign * 11 - 5), int(cy + 5 - 5), 10, 10)

        # Big happy glowing cyan eyes
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#7DD3FC"), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for sign in (-1, 1):
            ex = cx + sign * 7.5
            p.drawArc(int(ex - 4.5), int(cy - 6.5), 9, 9, 0, 180 * 16)

        # Soft happy smile
        p.setPen(QPen(QColor("#7DD3FC"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(int(cx - 5), int(cy + 1), 10, 7, 200 * 16, 140 * 16)
        p.end()


def main() -> None:
    app = QApplication(sys.argv)
    buddy = KairoCursorBuddy()
    buddy.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
