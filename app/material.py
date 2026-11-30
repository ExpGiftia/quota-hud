"""Palette for the liquid-glass HUD, derived from the desktop.

The panel is a sheet of iOS-style "liquid glass": a translucent, wallpaper-tinted
layer, a light-to-dark specular sheen, a bright top edge, a thin double rim and
high-contrast text.  The wallpaper average is sampled once per change and used
to tint the glass so it belongs to the desktop without turning into a flat
opaque card.

Falls back to the Windows solid desktop colour, then to a neutral scheme.
"""
from __future__ import annotations

import ctypes
import winreg
from ctypes import wintypes as wt
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage

SPI_GETDESKWALLPAPER = 0x0073
_SAMPLE_CACHE: dict[str, tuple[int, QColor]] = {}


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def _hsl(h: float, s: float, l: float, a: int = 255) -> QColor:
    c = QColor()
    c.setHslF((h % 360.0) / 360.0, _clamp(s), _clamp(l), _clamp(a / 255.0))
    return c


def css(c: QColor) -> str:
    return f"rgba({c.red()},{c.green()},{c.blue()},{c.alpha()})"


def blend(a: QColor, b: QColor, t: float) -> QColor:
    t = _clamp(t)
    return QColor(
        round(a.red() * (1 - t) + b.red() * t),
        round(a.green() * (1 - t) + b.green() * t),
        round(a.blue() * (1 - t) + b.blue() * t),
        round(a.alpha() * (1 - t) + b.alpha() * t),
    )


def luminance(c: QColor) -> float:
    def ch(v: int) -> float:
        v /= 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())


# --------------------------------------------------------------------- desktop


def _wallpaper_path() -> Path | None:
    buf = ctypes.create_unicode_buffer(32768)
    try:
        ok = ctypes.windll.user32.SystemParametersInfoW(SPI_GETDESKWALLPAPER, len(buf), buf, 0)
    except OSError:
        return None
    if not ok or not buf.value:
        return None
    path = Path(buf.value)
    return path if path.is_file() else None


def _solid_desktop() -> QColor | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Colors") as key:
            value, _ = winreg.QueryValueEx(key, "Background")
        parts = [int(p) for p in str(value).split()]
        if len(parts) == 3:
            return QColor(*parts)
    except (OSError, ValueError):
        pass
    return None


def _average(path: Path) -> QColor | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    key = str(path)
    cached = _SAMPLE_CACHE.get(key)
    if cached and cached[0] == stat.st_mtime_ns:
        return cached[1]

    img = QImage(str(path))
    if img.isNull():
        return None
    img = img.convertToFormat(QImage.Format_RGB32).scaled(
        32, 32, Qt.IgnoreAspectRatio, Qt.SmoothTransformation
    )
    r = g = b = n = 0
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            r += c.red()
            g += c.green()
            b += c.blue()
            n += 1
    if not n:
        return None
    seed = QColor(r // n, g // n, b // n)
    _SAMPLE_CACHE[key] = (stat.st_mtime_ns, seed)
    return seed


def desktop_seed() -> QColor | None:
    """Average colour of the wallpaper, or the solid desktop colour."""
    path = _wallpaper_path()
    if path is not None:
        seed = _average(path)
        if seed is not None:
            return seed
    return _solid_desktop()


def desktop_signature() -> tuple:
    """Cheap value that changes when the wallpaper or desktop colour changes."""
    path = _wallpaper_path()
    if path is not None:
        try:
            return ("wallpaper", str(path), path.stat().st_mtime_ns)
        except OSError:
            return ("wallpaper", str(path), 0)
    solid = _solid_desktop()
    return ("solid", solid.name() if solid is not None else "")


def system_is_dark() -> bool:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            light, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return int(light) == 0
    except (OSError, ValueError):
        return True


# --------------------------------------------------------------------- palette


def palette(adaptive: bool = True, dark: bool | None = None) -> dict:
    seed = desktop_seed() if adaptive else None
    if dark is None:
        dark = (system_is_dark() if seed is None else luminance(seed) < 0.42)

    h, s, l, _a = seed.getHslF() if seed is not None else (-1.0, 0.0, 0.2, 1.0)
    hue = (h % 1.0) * 360.0 if h >= 0 else 0.0
    sat = s if hue else 0.0

    if dark:
        surface = _hsl(hue, min(sat * 0.35, 0.16), 0.10 + 0.10 * l)
        on = _hsl(hue, min(sat * 0.25, 0.05), 0.93)
        outline = QColor(on)
        outline.setAlpha(30)
        track = blend(surface, on, 0.15)
        blue = _hsl(224, 0.85, 0.78)
        green = _hsl(158, 0.62, 0.74)
        warn = _hsl(38, 0.92, 0.77)
        danger = _hsl(4, 1.00, 0.91)
    else:
        surface = _hsl(hue, min(sat * 0.30, 0.14), 0.945)
        on = _hsl(hue, min(sat * 0.40, 0.22), 0.13)
        outline = QColor(on)
        outline.setAlpha(34)
        track = blend(surface, on, 0.12)
        blue = _hsl(224, 0.72, 0.40)
        green = _hsl(158, 0.78, 0.16)
        warn = _hsl(38, 0.95, 0.18)
        danger = _hsl(4, 0.75, 0.29)

    # Secondary text alpha is tuned per theme so it stays >= 4.5:1 even when the
    # glass sits on the brightest or darkest wallpaper (see tools/contrast.py).
    variant = QColor(on)
    variant.setAlpha(238 if dark else 225)
    muted = QColor(on)
    muted.setAlpha(210 if dark else 205)
    chip = blend(surface, on, 0.08)

    # ---- liquid glass -------------------------------------------------------
    # The paint stack is, bottom to top:
    #   wallpaper (blurred by Win32 when available)
    #   tint with alpha       -> desktop colour comes through
    #   specular sheen        -> light top-left, shadow bottom-right
    #   bright top edge rim   -> "glass thickness"
    #   inner hairline        -> second refraction line
    #   outer 1px rim         -> separation from the desktop
    if dark:
        tint = _hsl(hue, min(sat * 0.55, 0.42), 0.085, 190)
        tint_deep = _hsl(hue, min(sat * 0.55, 0.42), 0.035, 212)
        sheen = 18
        top_rim = 108
        inner = 26
        outer = 70
        track_alpha = 58
        glow = _hsl(hue, 0.35, 0.60, 42)
    else:
        tint = _hsl(hue, min(sat * 0.55, 0.36), 0.975, 186)
        tint_deep = _hsl(hue, min(sat * 0.55, 0.36), 0.90, 214)
        sheen = 64
        top_rim = 170
        inner = 70
        outer = 110
        track_alpha = 70
        glow = _hsl(hue, 0.30, 0.98, 120)

    glass = {
        # what the system blur (if any) is tinted with, and what we paint on top
        "accent_tint": _hsl(hue, min(sat * 0.5, 0.40), 0.10 if dark else 0.94, 1),
        "tint": tint,
        "tint_deep": tint_deep,
        "sheen": sheen,
        "top_rim": QColor(255, 255, 255, top_rim),
        "inner": QColor(255, 255, 255, inner),
        "outer": QColor(on.red(), on.green(), on.blue(), outer),
        "track": QColor(on.red(), on.green(), on.blue(), track_alpha),
        "glow": glow,
        "shadow": 120 if dark else 95,
    }

    return {
        "dark": dark,
        "seed": seed,
        "surface": surface,
        "on": on,
        "variant": variant,
        "muted": muted,
        "outline": outline,
        "track": track,
        "chip": chip,
        "blue": blue,
        "green": green,
        "warn": warn,
        "danger": danger,
        "glass": glass,
    }


def glass_accent_abgr(pal: dict) -> int:
    """0xAABBGGRR tint for SetWindowCompositionAttribute acrylic."""
    c = pal["glass"]["accent_tint"]
    alpha = 0x99 if pal["dark"] else 0xCC
    return (alpha << 24) | (c.blue() << 16) | (c.green() << 8) | c.red()


def over(fg: QColor, bg: QColor) -> QColor:
    """Composite ``fg`` (with alpha) over opaque ``bg`` — used to model glass on a desktop."""
    a = fg.alphaF()
    return QColor(
        round(fg.red() * a + bg.red() * (1 - a)),
        round(fg.green() * a + bg.green() * (1 - a)),
        round(fg.blue() * a + bg.blue() * (1 - a)),
    )
