"""Measure HUD text colors against the rendered glass on black and white.

Run: .venv\\Scripts\\python.exe tools\\contrast.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import material  # noqa: E402
import sources  # noqa: E402
import ui  # noqa: E402


def lum(c: QColor) -> float:
    def ch(v: float) -> float:
        v /= 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())


def contrast(a: QColor, b: QColor) -> float:
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def flatten(fg: QColor, bg: QColor) -> QColor:
    a = fg.alphaF()
    return QColor(
        round(fg.red() * a + bg.red() * (1 - a)),
        round(fg.green() * a + bg.green() * (1 - a)),
        round(fg.blue() * a + bg.blue() * (1 - a)),
    )


def hexc(c: QColor) -> str:
    return f"#{c.red():02x}{c.green():02x}{c.blue():02x}"


def report(hud: ui.HudWindow, name: str, pal: dict) -> bool:
    hud._palette = pal
    hud._apply_palette()
    pixmap = hud.grab()
    passed = True
    for backdrop in ("black", "white"):
        image = QImage(pixmap.size(), QImage.Format_RGB32)
        image.fill(QColor(backdrop))
        painter = QPainter(image)
        painter.drawPixmap(0, 0, pixmap)
        painter.end()
        # Labels sit inside the rounded corners and clear of the edge highlights.
        inset = ui.SHADOW + 16
        samples = [
            image.pixelColor(x, y)
            for x in range(inset, image.width() - inset, 4)
            for y in range(inset, image.height() - inset, 4)
        ]
        print(f"--- {name} on {backdrop}")
        for label in ("on", "variant", "muted", "green", "warn", "danger"):
            ratio = min(contrast(flatten(pal[label], bg), bg) for bg in samples)
            passed &= ratio >= 4.5
            print(f"  {label:<8} {ratio:5.2f}:1  {'ok' if ratio >= 4.5 else 'low'}")
    return passed


def main() -> int:
    app = QApplication(sys.argv)
    hud = ui.HudWindow(sources.Config())
    hud.collapsed = False
    hud._apply_collapsed_state(animate=False)
    hud.body.hide()
    app.processEvents()
    live = material.palette(adaptive=True)
    seed = live.get("seed")
    label = f"live desktop (seed {hexc(seed)})" if seed is not None else "live desktop (no wallpaper)"
    results = [
        report(hud, "dark", material.palette(adaptive=False, dark=True)),
        report(hud, "light", material.palette(adaptive=False, dark=False)),
        report(hud, label, live),
    ]
    return int(not all(results))


if __name__ == "__main__":
    raise SystemExit(main())
