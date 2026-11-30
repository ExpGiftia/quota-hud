"""Offscreen layout self-test: renders the HUD with fake data and prints geometry.

Run: .venv\\Scripts\\python.exe tools\\selftest.py

The test composites the translucent HUD over a stand-in desktop and checks
label geometry, the settings form and the shape of the collapsed strip.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QRadialGradient  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import sources  # noqa: E402
import ui  # noqa: E402

OUT = ROOT / "build"


def desktop(w: int, h: int) -> QImage:
    """Stand-in for the user's desktop: a flat #161616 with faint colour blobs."""
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.fillRect(0, 0, w, h, QColor("#161616"))
    g = QLinearGradient(0, 0, w, h)
    g.setColorAt(0.0, QColor(40, 48, 78, 90))
    g.setColorAt(1.0, QColor(16, 18, 24, 0))
    p.fillRect(0, 0, w, h, g)
    for cx, cy, r, col in (
        (w * 0.24, h * 0.26, w * 0.30, "#2c3d6b"),
        (w * 0.78, h * 0.74, w * 0.26, "#1d4a3a"),
    ):
        rg = QRadialGradient(QPointF(cx, cy), r)
        c = QColor(col)
        c.setAlpha(120)
        rg.setColorAt(0.0, c)
        c2 = QColor(col)
        c2.setAlpha(0)
        rg.setColorAt(1.0, c2)
        p.fillRect(0, 0, w, h, rg)
    p.end()
    return img


NAMES = (
    "body",
    "pill",
    "ds_name",
    "ds_value",
    "ds_delta",
    "divider",
    "cx_name",
    "cx_reset",
    "cap_primary",
    "bar_primary",
    "lb_primary",
    "cap_secondary",
    "bar_secondary",
    "lb_secondary",
)


def dump(label: str, w) -> int:
    print(f"--- {label}: {w.width()}x{w.height()}  (body {w.body.width()}x{w.body.height()})")
    clipped = 0
    for name in NAMES:
        child = getattr(w, name, None)
        if child is None:
            continue
        g = child.geometry()
        hint = child.sizeHint()
        flag = ""
        if not child.isVisible():
            flag = " (hidden)"
        elif g.width() < hint.width() - 2 or g.height() < hint.height() - 2:
            flag = f" !! clipped hint={hint.width()}x{hint.height()}"
            clipped += 1
        text = getattr(child, "text", lambda: "")()
        print(
            f"  {name:<14} {g.x():>4},{g.y():>4} {g.width():>4}x{g.height():<4}"
            f"{flag}  text={text!r}"
        )
    return clipped


def main() -> int:
    app = QApplication(sys.argv)
    cfg = sources.Config()
    errors = 0

    for collapsed in (False, True):
        w = ui.HudWindow(cfg)
        w.collapsed = collapsed
        w._apply_collapsed_state(animate=False)
        w.show()
        app.processEvents()

        now = time.time()
        snap = {
            "ts": now,
            "deepseek": {"ok": True, "currency": "CNY", "total": 128.4, "granted": 10.0, "topped": 118.4},
            "codex": {
                "ok": True,
                "mode": "oauth",
                "primary": {"used": 32, "reset_at": now + 3600 * 2.3, "window_seconds": 18000},
                "secondary": {"used": 71, "reset_at": now + 86400 * 3.2, "window_seconds": 604800},
                "plan": "pro",
                "credits": "553",
                "local": {"tokens": 1234567, "sessions": 3},
            },
        }
        history = sources.History()
        start = {**snap, "deepseek": {**snap["deepseek"], "total": 200.0}}
        w.set_snapshot(snap, history, cached=True)
        w._apply_palette()
        if w.ds_ring.percent_text() != "—":
            print("  !! cached balance initialized the DeepSeek ring")
            errors += 1
        w.set_snapshot(start, history)
        if w.ds_ring.percent_text() != "100%":
            print("  !! expected the first live balance to show 100%")
            errors += 1
        w.set_snapshot(snap, history)
        if w.ds_ring.percent_text() != "64%":
            print(f"  !! expected 64% in DeepSeek ring, got {w.ds_ring.percent_text()}")
            errors += 1
        higher = {**snap, "deepseek": {**snap["deepseek"], "total": 250.0}}
        w.set_snapshot(higher, history)
        if w.ds_ring.percent_text() != "100%":
            print("  !! expected the new peak to show 100%")
            errors += 1
        w.set_snapshot(snap, history)
        if w.ds_ring.percent_text() != "51%":
            print(f"  !! expected 51% against the new peak, got {w.ds_ring.percent_text()}")
            errors += 1
        rebound = {**snap, "deepseek": {**snap["deepseek"], "total": 160.0}}
        w.set_snapshot(rebound, history)
        if w.ds_ring.percent_text() != "100%":
            print("  !! expected a rise below the previous peak to reset the ring")
            errors += 1
        w.set_snapshot(snap, history)
        if w.ds_ring.percent_text() != "80%":
            print(f"  !! expected 80% against the reset reference, got {w.ds_ring.percent_text()}")
            errors += 1
        app.processEvents()
        clipped = dump("collapsed" if collapsed else "expanded", w)
        errors += clipped

        OUT.mkdir(exist_ok=True)
        path = OUT / ("hud_collapsed.png" if collapsed else "hud_expanded.png")
        grab = w.grab()
        grab.save(str(path))

        preview = OUT / ("preview_collapsed.png" if collapsed else "preview_desktop.png")
        pad = 26
        base = desktop(w.width() + pad * 2, w.height() + pad * 2)
        p = QPainter(base)
        p.drawPixmap(pad, pad, grab)
        p.end()
        base.save(str(preview))

        img = grab.toImage()
        cx, cy = img.width() // 2, ui.SHADOW + 4
        surface = img.pixelColor(cx, cy)
        corner = img.pixelColor(1, 1)
        if not collapsed:
            # The highlight must stay inside the curve at the top left.
            scale = grab.devicePixelRatio()
            corner_x = ui.SHADOW + ui.SURFACE_RADIUS / 2
            outside_rim = img.pixelColor(round(corner_x * scale), round((ui.SHADOW + 1) * scale))
            if outside_rim.alpha() >= 70:
                print("  !! highlight extends beyond the top-left corner")
                errors += 1
        print(
            f"  surface rgba={surface.red()},{surface.green()},{surface.blue()},{surface.alpha()}"
            f"  corner alpha={corner.alpha()}  clipped={clipped}"
        )
        print(f"  -> {path.relative_to(ROOT)}  +  {preview.relative_to(ROOT)}")

    errors += check_dialog() + check_tab()
    return int(errors != 0)


def check_tab() -> int:
    """The strip must be a tall thin tab: flush right, square right edge, round left, arrow on top."""
    cfg = sources.Config()
    cfg.set("collapsed", True)
    w = ui.HudWindow(cfg)
    w.show()
    QApplication.processEvents()
    avail = w.screen().availableGeometry()
    flush = w.x() + w.width() - ui.SHADOW == avail.right() + 1
    tall = w.height() == ui.STRIP_H + ui.SHADOW * 2
    thin = w.width() == ui.STRIP_W + ui.SHADOW * 2

    img = w.grab().toImage()
    arrow_y = ui.SHADOW + ui.STRIP_ARROW
    surface = img.pixelColor(img.width() - ui.SHADOW - 4, arrow_y).lightness()
    arrow_contrast = max(
        abs(img.pixelColor(x, arrow_y).lightness() - surface)
        for x in range(ui.SHADOW + 6, img.width() - ui.SHADOW - 4)
    )
    right = img.pixelColor(img.width() - ui.SHADOW - 1, ui.SHADOW + 1).alpha()
    left = img.pixelColor(ui.SHADOW + 1, ui.SHADOW + 1).alpha()

    ok = flush and tall and thin and arrow_contrast > 40 and right - left > 100
    print(
        f"--- strip {w.width()}x{w.height()}  flush={flush}  thin={thin} tall={tall}"
        f"  arrow contrast={arrow_contrast}  right-corner alpha={right}  left-corner alpha={left}"
    )
    print("  " + ("ok" if ok else "!! strip is not docked/painted as expected"))
    w.close()
    return 0 if ok else 1


def check_dialog() -> int:
    """The settings form must never squeeze its inputs (the old 430x610 did)."""
    dlg = ui.SettingsDialog(sources.Config())
    dlg.show()
    QApplication.processEvents()
    QApplication.processEvents()
    lay = dlg.layout()
    hint = lay.sizeHint()
    squeezed = []
    for name in ("ed_ds", "ed_token", "ed_acct", "ed_admin", "sp_budget", "cb_interval"):
        w = getattr(dlg, name)
        g, h = w.geometry(), w.sizeHint()
        if g.height() < h.height() - 1 or g.width() < h.width() - 1:
            squeezed.append(f"{name} {g.width()}x{g.height()} < {h.width()}x{h.height()}")

    fits = dlg.width() >= hint.width() and dlg.height() >= hint.height()
    print(f"--- settings: {dlg.width()}x{dlg.height()}  needs {hint.width()}x{hint.height()}  fits={fits}")
    for item in squeezed:
        print(f"  !! squeezed {item}")
    if not fits:
        print("  !! dialog smaller than its layout")
    dlg.grab().save(str(OUT / "dialog.png"))
    dlg.close()
    return len(squeezed) + int(not fits)


if __name__ == "__main__":
    raise SystemExit(main())
