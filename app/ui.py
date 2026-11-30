"""Floating HUD: a sheet of iOS-style liquid glass with live quota read-outs."""
from __future__ import annotations

import os
import time
from datetime import datetime

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import material
import win32

FONT = "Source Han Sans CN"
FONT_STACK = [FONT, "Source Han Sans SC", "Microsoft YaHei UI", "Segoe UI"]
TEXT = "#F2F4F8"
SUB = "#C4CBD8"
MUTED = "#AAB3C3"
DS_BLUE = "#5B7CFA"
CX_GREEN = "#19C37D"
WARN = "#F0B429"
DANGER = "#FF6B6B"

BODY_W = 152
BODY_H = 152
BODY_SIDE_PAD = 12
BALANCE_SIZE = 23
RING_SIZE = 32
RING_GAP = 6
SHADOW = 7
SURFACE_RADIUS = 23.0
GLASS_RADIUS = SURFACE_RADIUS
DIALOG_RADIUS = 17.0
MENU_RADIUS = 9.0

# collapsed: the square thins out sideways into a vertical strip on the right edge
STRIP_W = 28
STRIP_H = BODY_H
STRIP_RADIUS = 11.0
STRIP_ARROW = 16  # chevron centre, measured from the top
STRIP_TAIL = 15


# --------------------------------------------------------------------------- utils


def qfont(size: int, weight: int = QFont.Normal, spacing: float = 0.0) -> QFont:
    f = QFont()
    f.setFamilies(FONT_STACK)
    f.setPixelSize(size)
    f.setWeight(QFont.Weight(weight))
    if spacing:
        f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


def make_label(
    text: str = "",
    size: int = 11,
    color: str = SUB,
    weight: int = QFont.Normal,
    spacing: float = 0.0,
) -> QLabel:
    lb = QLabel(text)
    lb.setFont(qfont(size, weight, spacing))
    lb.setStyleSheet(f"color:{color};background:transparent;")
    lb.setAttribute(Qt.WA_TransparentForMouseEvents)
    return lb


def rounded(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def tab_path(rect: QRectF, left_r: float, right_r: float = 0.0) -> QPainterPath:
    """Rounded on the left, square on the right — a tab growing out of a screen edge."""
    left_r = max(0.0, min(left_r, rect.height() / 2))
    right_r = max(0.0, min(right_r, rect.height() / 2))
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    path = QPainterPath()
    path.moveTo(x + left_r, y)
    path.lineTo(x + w - right_r, y)
    if right_r:
        path.arcTo(QRectF(x + w - 2 * right_r, y, 2 * right_r, 2 * right_r), 90, -90)
    path.lineTo(x + w, y + h - right_r)
    if right_r:
        path.arcTo(QRectF(x + w - 2 * right_r, y + h - 2 * right_r, 2 * right_r, 2 * right_r), 0, -90)
    path.lineTo(x + left_r, y + h)
    path.arcTo(QRectF(x, y + h - 2 * left_r, 2 * left_r, 2 * left_r), 270, -90)
    path.lineTo(x, y + left_r)
    path.arcTo(QRectF(x, y, 2 * left_r, 2 * left_r), 180, -90)
    path.closeSubpath()
    return path


def faded(c: QColor, alpha: int) -> QColor:
    out = QColor(c)
    out.setAlpha(alpha)
    return out


def lighten(c: QColor, t: float) -> QColor:
    """Lift a colour toward white — used for the glossy top of the fills."""
    return QColor(
        round(c.red() + (255 - c.red()) * t),
        round(c.green() + (255 - c.green()) * t),
        round(c.blue() + (255 - c.blue()) * t),
        c.alpha(),
    )


def _paint_shadow(p: QPainter, bounds: QRectF, strength: int, collapsed: bool) -> None:
    shape = tab_path if collapsed else rounded
    radius = STRIP_RADIUS if collapsed else SURFACE_RADIUS
    p.setBrush(Qt.NoBrush)
    for spread in range(SHADOW - 1, 0, -1):
        alpha = round(strength * (1.0 - spread / SHADOW) ** 2 / 3)
        rect = bounds.adjusted(-spread, -spread, spread, spread)
        p.setPen(QPen(QColor(0, 0, 0, alpha), 1))
        p.drawPath(shape(rect, radius + spread))


def glass_alphas(pal: dict) -> tuple[int, int]:
    glass = pal["glass"]
    return glass["tint"].alpha(), glass["tint_deep"].alpha()


def chrome_palette(dark: bool) -> dict:
    pal = material.palette(adaptive=False, dark=dark)
    colors = (
        ("#222733", "#181c26", "#414a5b", "#293040", "#343e51", "#394c6f", "#a4c4ff", "#172237")
        if dark else
        ("#ffffff", "#f2f5fa", "#c7d0de", "#ffffff", "#edf3ff", "#e6eeff", "#345eb5", "#ffffff")
    )
    keys = ("panel", "panel_end", "border", "field", "field_hover", "selection", "accent", "accent_text")
    pal.update(zip(keys, map(QColor, colors)))
    return pal


def paint_chrome(widget: QWidget, pal: dict, radius: float, margin: int = 0) -> None:
    p = QPainter(widget)
    p.setRenderHint(QPainter.Antialiasing)
    inset = margin + 0.5
    rect = QRectF(widget.rect()).adjusted(inset, inset, -inset, -inset)
    fill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    fill.setColorAt(0.0, pal["panel"])
    fill.setColorAt(1.0, pal["panel_end"])
    p.setBrush(QBrush(fill))
    p.setPen(QPen(pal["border"], 1.0))
    p.drawRoundedRect(rect, radius, radius)
    p.end()


def menu_qss(pal: dict) -> str:
    c = material.css
    return f"""
    QMenu {{
        font: 10px "{FONT}";
        background: transparent;
        border: 1px solid transparent;
        padding: 3px;
    }}
    QMenu::item {{
        color: {c(pal["on"])}; padding: 2px 9px 2px 16px; border-radius: 5px;
        background: transparent;
    }}
    QMenu::item:selected {{ background: {c(pal["selection"])}; }}
    QMenu::item:disabled {{ color: {c(pal["muted"])}; }}
    QMenu::separator {{ height: 1px; background: {c(pal["border"])}; margin: 2px 5px; }}
    """


class SystemMenu(QMenu):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlag(Qt.FramelessWindowHint)
        self.setWindowFlag(Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self._pal = None
        self.aboutToShow.connect(self._sync_theme)
        self._sync_theme()

    def _sync_theme(self) -> None:
        dark = material.system_is_dark()
        if self._pal is None or self._pal["dark"] != dark:
            self._pal = chrome_palette(dark)
            self.setStyleSheet(menu_qss(self._pal))
            self.update()

    def paintEvent(self, event) -> None:
        paint_chrome(self, self._pal, MENU_RADIUS)
        super().paintEvent(event)


class BalanceRing(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(RING_SIZE, RING_SIZE)
        self.fraction = None
        self.set_palette(material.palette(adaptive=False))

    def set_palette(self, pal: dict) -> None:
        self.track = pal["glass"]["track"]
        self.accent = pal["green"]
        self.text = pal["on"]
        self.update()

    def set_fraction(self, fraction: float | None) -> None:
        self.fraction = fraction
        self.setAccessibleName("DeepSeek 剩余比例 " + self.percent_text())
        self.update()

    def percent_text(self) -> str:
        return "—" if self.fraction is None else f"{self.fraction:.0%}"

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5)
        p.setPen(QPen(self.track, 2.5))
        p.drawEllipse(rect)
        if self.fraction:
            p.setPen(QPen(self.accent, 2.5, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(rect, 90 * 16, -round(360 * 16 * self.fraction))
        p.setPen(self.text)
        p.setFont(qfont(8, QFont.DemiBold))
        p.drawText(self.rect(), Qt.AlignCenter, self.percent_text())


def severity_color(used: float) -> str:
    if used >= 85:
        return DANGER
    if used >= 60:
        return WARN
    return CX_GREEN


def human_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1000:
        return f"{n / 1000:.1f}K"
    return str(n)


def fmt_countdown(ts: float) -> str:
    left = max(0, int(ts - time.time()))
    if left >= 86400:
        return f"{left // 86400}d {(left % 86400) // 3600}h"
    if left >= 3600:
        return f"{left // 3600}h {(left % 3600) // 60}m"
    return f"{left // 60}m"


def fmt_reset(ts: float) -> str:
    if not ts:
        return "—"
    dt = datetime.fromtimestamp(ts)
    now = datetime.now()
    if dt.date() == now.date():
        return dt.strftime("%H:%M")
    if (dt - now).days < 7:
        return "周" + "一二三四五六日"[dt.weekday()] + " " + dt.strftime("%H:%M")
    return dt.strftime("%m/%d %H:%M")


# ---------------------------------------------------------------------- animations


class Tween(QObject):
    """Animates a number and pushes formatted text into a label."""

    def __init__(self, label: QLabel, fmt, parent=None):
        super().__init__(parent)
        self.label = label
        self.fmt = fmt
        self.value = 0.0
        self.primed = False
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(520)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self._on_value)

    def set_format(self, fmt) -> None:
        self.fmt = fmt
        self.label.setText(self.fmt(self.value))

    def _on_value(self, v) -> None:
        self.value = float(v)
        self.label.setText(self.fmt(self.value))

    def to(self, value: float, animate: bool = True) -> None:
        value = float(value)
        if not self.primed:
            self.primed = True
            self.value = value
            self.label.setText(self.fmt(value))
            return
        if not animate or abs(value - self.value) < 1e-9:
            self.value = value
            self.label.setText(self.fmt(value))
            return
        self.anim.stop()
        self.anim.setStartValue(self.value)
        self.anim.setEndValue(value)
        self.anim.start()


# ------------------------------------------------------------------------- widgets


class Bar(QWidget):
    """Thin capsule gauge: a frosted track with a glossy, tinted fill."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(8)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._value: float | None = None
        self._track = QColor(255, 255, 255, 34)
        self._accent = QColor(CX_GREEN)
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(460)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self._tick)

    def set_colors(self, track: QColor, accent: QColor) -> None:
        self._track = QColor(track)
        self._accent = QColor(accent)
        self.update()

    def _tick(self, v) -> None:
        self._value = float(v)
        self.update()

    def set_value(self, used: float | None, color: QColor | None = None, animate: bool = True) -> None:
        if color is not None:
            self._accent = QColor(color)
        if used is None:
            self.anim.stop()
            self._value = None
            self.update()
            return
        used = max(0.0, min(100.0, float(used)))
        if not animate:
            self.anim.stop()
            self._value = used
            self.update()
            return
        self.anim.stop()
        self.anim.setStartValue(self._value or 0.0)
        self.anim.setEndValue(used)
        self.anim.start()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = 5.0
        rect = QRectF(0, (self.height() - h) / 2, self.width(), h)
        p.setPen(QPen(faded(self._track, 90), 1))
        p.setBrush(self._track)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), h / 2, h / 2)
        if self._value is None or self._value <= 0.3:
            return
        w = max(h, rect.width() * self._value / 100.0)
        fill = QRectF(rect.left(), rect.top(), w, h)
        grad = QLinearGradient(fill.topLeft(), fill.topRight())
        grad.setColorAt(0.0, QColor(self._accent))
        grad.setColorAt(1.0, lighten(self._accent, 0.28))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(fill, h / 2, h / 2)
        # specular line across the upper half makes the fill read as a glass tube
        p.setPen(QPen(QColor(255, 255, 255, 92), 1.0))
        p.drawLine(QPointF(fill.left() + h / 2, fill.top() + 1.2), QPointF(fill.right() - h / 2, fill.top() + 1.2))


class Divider(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(1)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.color = QColor(255, 255, 255, 34)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        grad = QLinearGradient(0, 0, self.width(), 0)
        c = QColor(self.color)
        edge = QColor(c)
        edge.setAlpha(0)
        mid = c
        c.setAlpha(min(255, int(c.alpha() * 0.55)))
        grad.setColorAt(0.0, edge)
        grad.setColorAt(0.25, c)
        grad.setColorAt(0.75, c)
        grad.setColorAt(1.0, edge)
        p.fillRect(self.rect(), QBrush(grad))
        p.fillRect(self.rect().adjusted(6, 0, -6, 0), QColor(mid.red(), mid.green(), mid.blue(), max(0, mid.alpha() - 18)))


class IconButton(QWidget):
    def __init__(self, kind: str, parent=None, size: int = 22, tooltip: str = ""):
        super().__init__(parent)
        self.kind = kind
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tooltip)
        self._hover = False
        self._pressed = False
        self._on = QColor("#EDEFF5")
        self._muted = QColor("#A6ADBC")
        self._pill = QColor(255, 255, 255, 34)
        self.clicked = None  # assigned by owner

    def set_colors(self, on: QColor, muted: QColor) -> None:
        self._on = QColor(on)
        self._muted = QColor(muted)
        self._pill = QColor(255, 255, 255, 40) if self._on.lightness() > 110 else QColor(0, 0, 0, 30)
        self.update()

    def enterEvent(self, _e) -> None:
        self._hover = True
        self.update()

    def leaveEvent(self, _e) -> None:
        self._hover = False
        self.update()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._pressed = True
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self._pressed:
            self._pressed = False
            self.update()
            if self.rect().contains(e.position().toPoint()) and self.clicked:
                self.clicked()
        elif e.button() == Qt.RightButton:
            e.ignore()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        if self._hover:
            bg = QColor(self._pill)
            bg.setAlpha(min(255, bg.alpha() + (16 if self._pressed else 0)))
            p.setPen(QPen(QColor(255, 255, 255, max(0, bg.alpha() // 2)), 1))
            p.setBrush(bg)
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 7, 7)

        color = QColor(self._on if self._hover else self._muted)
        p.setPen(QPen(color, 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        c = r.center()

        if self.kind == "collapse":
            p.drawPolyline([QPointF(c.x() - 3.4, c.y() - 1.6), QPointF(c.x(), c.y() + 2.0), QPointF(c.x() + 3.4, c.y() - 1.6)])
        elif self.kind == "close":
            p.drawLine(QPointF(c.x() - 3.2, c.y() - 3.2), QPointF(c.x() + 3.2, c.y() + 3.2))
            p.drawLine(QPointF(c.x() + 3.2, c.y() - 3.2), QPointF(c.x() - 3.2, c.y() + 3.2))


# ---------------------------------------------------------------------- main window


class HudWindow(QWidget):
    settings_requested = Signal()
    hide_requested = Signal()
    refresh_requested = Signal()
    quit_requested = Signal()
    topmost_changed = Signal(bool)
    collapsed_changed = Signal(bool)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.topmost = bool(cfg.get("topmost", True))
        self.collapsed = bool(cfg.get("collapsed", False))
        self.adaptive = bool(cfg.get("adaptive_color", True))
        self._palette = material.palette(self.adaptive)
        self._desktop_sig = material.desktop_signature()
        self._last_snapshot = None
        self._ds_reference: tuple[float, str] | None = None
        self._ds_previous: tuple[float, str] | None = None
        self._status = ""
        self._drag_from: QPoint | None = None
        self._hover = False
        self._expand_pos: tuple[int, int] | None = None
        self._geom_anim: QVariantAnimation | None = None
        self._press_expand = False
        self._expanded_at = 0.0

        self.setWindowTitle("额度监控")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setMouseTracking(True)

        self._apply_flags()
        self._build_ui()
        self._apply_palette()
        self._restore_geometry()
        self._apply_collapsed_state(animate=False)

        # wallpaper changes are picked up without restarting
        self._wall_timer = QTimer(self)
        self._wall_timer.setInterval(45000)
        self._wall_timer.timeout.connect(self._poll_desktop)
        self._wall_timer.start()

    # ---------------------------------------------------------------- flags/geom

    def _apply_flags(self) -> None:
        flags = Qt.FramelessWindowHint | Qt.Tool | Qt.NoDropShadowWindowHint
        if self.topmost:
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)

    def set_topmost(self, enabled: bool) -> None:
        if enabled == self.topmost:
            return
        self.topmost = enabled
        self.cfg.set("topmost", enabled)
        self._apply_flags()
        self.show()

    def _restore_geometry(self) -> None:
        screen = self.screen() or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        pos = self.cfg.get("pos")
        if isinstance(pos, list) and len(pos) == 2:
            x, y = int(pos[0]), int(pos[1])
        elif avail:
            x = avail.right() - BODY_W - SHADOW * 2 - 24
            y = avail.bottom() - BODY_H - SHADOW * 2 - 80
        else:
            x, y = 0, 0
        if avail:
            x = min(max(x, avail.left() - 40), avail.right() - 160)
            y = min(max(y, avail.top() - 10), avail.bottom() - 80)
        self._expand_pos = (x, y)
        self.move(x, y)

    def save_position(self) -> None:
        if self.collapsed:
            return  # the docked tab is not a position the user chose
        self._expand_pos = (self.x(), self.y())
        self.cfg.set("pos", [self.x(), self.y()])
        self.cfg.save()

    # -------------------------------------------------------------- collapsible

    def _avail(self):
        screen = self.screen() or QGuiApplication.primaryScreen()
        return screen.availableGeometry() if screen else None

    def _strip_font(self) -> QFont:
        """Largest pill font whose text still fits between the arrow and the tail."""
        room = STRIP_H - STRIP_ARROW - 10 - STRIP_TAIL
        f = QFont(self.pill.font())
        for size in (10, 9, 8):
            f.setPixelSize(size)
            if QFontMetrics(f).horizontalAdvance(self.pill.text()) <= room:
                break
        return f

    def _target_size(self) -> tuple[int, int]:
        if self.collapsed:
            return STRIP_W + SHADOW * 2, STRIP_H + SHADOW * 2
        return BODY_W + SHADOW * 2, BODY_H + SHADOW * 2

    def _docked_pos(self, width: int, height: int) -> QPoint:
        """Push the strip's right edge flush against the screen edge."""
        avail = self._avail()
        y = self.y()
        if avail is None:
            return QPoint(self.x(), y)
        x = avail.right() + 1 - (width - SHADOW)
        y = min(max(y, avail.top() - SHADOW), avail.bottom() - height + SHADOW)
        return QPoint(x, y)

    def _sync_dock(self) -> None:
        """Keep the strip glued to the edge after the text (and so the font) changes."""
        if not self.collapsed:
            return
        w, h = self._target_size()
        if self.width() != w or self.height() != h:
            self.setFixedSize(w, h)
        target = self._docked_pos(self.width(), self.height())
        if target != self.pos():
            self.move(target)
        self.update()

    def _apply_metrics(self, animate: bool) -> None:
        w, h = self._target_size()
        if self.collapsed:
            target = self._docked_pos(w, h)
        else:
            ex, ey = self._expand_pos or (self.x(), self.y())
            target = QPoint(int(ex), int(ey))

        anim = self._geom_anim
        if anim is not None:
            anim.stop()
            self._geom_anim = None

        if not animate:
            self.setFixedSize(w, h)
            self.move(target)
            return

        start = (self.width(), self.height(), self.x(), self.y())
        anim = QVariantAnimation(self)
        anim.setDuration(240)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.valueChanged.connect(
            lambda t: self._step_geom(start, (w, h, target.x(), target.y()), t)
        )
        self._geom_anim = anim
        anim.start()

    def _step_geom(self, start: tuple, end: tuple, t: float) -> None:
        sw, sh, sx, sy = start
        ew, eh, ex, ey = end
        self.setFixedSize(max(1, int(sw + (ew - sw) * t)), max(1, int(sh + (eh - sh) * t)))
        self.move(int(sx + (ex - sx) * t), int(sy + (ey - sy) * t))

    # --------------------------------------------------------------------- UI

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        self._root = root
        root.setContentsMargins(SHADOW, SHADOW, SHADOW, SHADOW)
        root.setSpacing(0)

        # ---------------------------------------------------------- expanded
        self.body = QWidget()
        self.body.setAttribute(Qt.WA_TransparentForMouseEvents)
        body = QVBoxLayout(self.body)
        body.setContentsMargins(BODY_SIDE_PAD, 9, BODY_SIDE_PAD, 8)
        body.setSpacing(0)

        self.ds_name = make_label("DEEPSEEK", 9, SUB, QFont.DemiBold, 1.3)
        self.ds_name.setFixedHeight(14)
        body.addWidget(self.ds_name)

        balance = QHBoxLayout()
        balance.setSpacing(RING_GAP)
        self.ds_value = make_label("—", BALANCE_SIZE, TEXT, QFont.DemiBold)
        self.ds_value.setFixedHeight(34)
        self.ds_value.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.ds_ring = BalanceRing()
        balance.addWidget(self.ds_value, 1)
        balance.addWidget(self.ds_ring, 0, Qt.AlignVCenter)
        body.addLayout(balance)

        self.ds_delta = make_label("", 10, MUTED)
        self.ds_delta.setFixedHeight(14)
        body.addWidget(self.ds_delta)
        body.addSpacing(2)
        self.divider = Divider()
        body.addWidget(self.divider)
        body.addSpacing(4)

        self.cx_name = make_label("CHATGPT", 9, SUB, QFont.DemiBold, 1.3)
        self.cx_name.setFixedHeight(14)
        body.addWidget(self.cx_name)
        self.cx_reset = make_label("", 9, MUTED)
        self.cx_reset.setFixedHeight(14)
        body.addWidget(self.cx_reset)

        body.addSpacing(2)
        self.row_primary = self._meter_row("5h", "bar_primary", "lb_primary")
        body.addWidget(self.row_primary)
        body.addSpacing(2)
        self.row_secondary = self._meter_row("周", "bar_secondary", "lb_secondary")
        body.addWidget(self.row_secondary)
        body.addStretch(1)

        root.addWidget(self.body)

        # --------------------------------------------------------- collapsed
        # plain text store: the strip paints it rotated, so the label stays hidden
        self.pill = make_label("", 10, TEXT, QFont.DemiBold)
        self.pill.hide()

        self.tween = Tween(self.ds_value, lambda v: f"¥{v:,.2f}")
        self.ds_value.setText("—")

    def _meter_row(self, caption: str, bar_attr: str, pct_attr: str) -> QWidget:
        row = QWidget()
        row.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.setFixedHeight(15)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        cap = make_label(caption, 9, MUTED, QFont.DemiBold)
        cap.setFixedWidth(18)
        bar = Bar()
        pct = make_label("—", 10, TEXT, QFont.DemiBold)
        pct.setFixedWidth(30)
        pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        lay.addWidget(cap, 0, Qt.AlignVCenter)
        lay.addWidget(bar, 1, Qt.AlignVCenter)
        lay.addWidget(pct, 0, Qt.AlignVCenter)
        setattr(self, bar_attr, bar)
        setattr(self, pct_attr, pct)
        setattr(self, bar_attr.replace("bar_", "cap_"), cap)
        return row

    # ------------------------------------------------------------------ palette

    def _apply_palette(self, replay: bool = True) -> None:
        pal = self._palette
        on = material.css(pal["on"])
        variant = material.css(pal["variant"])
        muted = material.css(pal["muted"])

        self.ds_name.setStyleSheet(f"color:{variant};background:transparent;")
        self.cx_name.setStyleSheet(f"color:{variant};background:transparent;")
        self.ds_delta.setStyleSheet(f"color:{muted};background:transparent;")
        self.cx_reset.setStyleSheet(f"color:{muted};background:transparent;")
        self.ds_value.setStyleSheet(f"color:{on};background:transparent;")
        self.pill.setStyleSheet(f"color:{on};background:transparent;")
        for lb in (self.lb_primary, self.lb_secondary):
            lb.setStyleSheet(f"color:{muted};background:transparent;")

        gl = pal["glass"]
        self.ds_ring.set_palette(pal)
        self.divider.color = QColor(gl["inner"])
        self.divider.update()
        self.bar_primary.set_colors(gl["track"], pal["blue"])
        self.bar_secondary.set_colors(gl["track"], pal["green"])

        if replay and self._last_snapshot:
            snap, history = self._last_snapshot
            self._update_deepseek(snap.get("deepseek") or {}, history)
            self._update_codex(snap.get("codex") or {})
            self._update_pill(snap.get("deepseek") or {}, snap.get("codex") or {})
        self.update()

    def _fit_value(self, text: str) -> None:
        """Fit the balance in the column beside the ring."""
        f = QFont(self.ds_value.font())
        width = BODY_W - 2 * BODY_SIDE_PAD - RING_SIZE - RING_GAP
        for size in range(BALANCE_SIZE, 10, -1):
            f.setPixelSize(size)
            if QFontMetrics(f).horizontalAdvance(text) <= width:
                break
        self.ds_value.setFont(f)

    def _pct_color(self, used) -> QColor:
        if used is None:
            return QColor(self._palette["muted"])
        if used >= 85:
            return QColor(self._palette["danger"])
        if used >= 60:
            return QColor(self._palette["warn"])
        return QColor(self._palette["green"])

    # ------------------------------------------------------------------ updates

    def set_status(self, text: str, color: str = MUTED) -> None:
        """There is no header any more; keep the status as a hidden tooltip."""
        self._status = text
        self.setToolTip(text)

    def set_snapshot(self, snap: dict, history, *, cached: bool = False) -> None:
        ts = snap.get("ts") or time.time()
        ds = snap.get("deepseek") or {}
        cx = snap.get("codex") or {}
        if not cached and ds.get("ok"):
            total = float(ds.get("total", 0.0))
            currency = ds.get("currency", "CNY")
            previous = self._ds_previous
            if total > 0 and (previous is None or currency != previous[1] or total > previous[0]):
                self._ds_reference = (total, currency)
            self._ds_previous = (total, currency)
        self._last_snapshot = (snap, history)
        self._update_deepseek(ds, history)
        self._update_codex(cx)
        self._update_pill(ds, cx)
        when = datetime.fromtimestamp(ts).strftime("%H:%M:%S")
        bad = (not ds.get("ok")) or (not cx.get("ok"))
        self._status = f"更新于 {when}"
        self.setToolTip(self._tooltip(ds, cx) + "\n" + self._status + ("  ·  部分数据异常" if bad else ""))

    def _tooltip(self, ds: dict, cx: dict) -> str:
        lines = []
        if ds.get("ok"):
            sym = "¥" if ds.get("currency", "CNY") == "CNY" else "$"
            lines.append(f"DeepSeek 余额 {sym}{ds.get('total', 0.0):,.2f}")
            if self.ds_ring.fraction is not None and self._ds_reference is not None:
                reference, _ = self._ds_reference
                lines.append(f"剩余 {self.ds_ring.percent_text()} · 当前基准 {sym}{reference:,.2f}")
            elif self._ds_reference is None:
                lines.append("等待本次启动后的首笔有效正余额")
            if ds.get("granted"):
                lines.append(f"赠金 {sym}{ds['granted']:,.2f}")
        else:
            reason = "未配置 API Key" if ds.get("need_key") else (ds.get("error") or "无数据")
            lines.append(f"DeepSeek · {reason}")

        mode = cx.get("mode")
        if cx.get("ok") and mode == "oauth":
            plan = (cx.get("plan") or "").upper()
            lines.append("ChatGPT" + (f" {plan}" if plan else ""))
            primary = cx.get("primary") or {}
            secondary = cx.get("secondary") or {}
            if primary.get("used") is not None:
                lines.append(
                    f"5 小时已用 {primary['used']:.0f}%  ·  重置 {fmt_reset(primary.get('reset_at'))}"
                )
            if secondary.get("used") is not None:
                lines.append(
                    f"本周已用 {secondary['used']:.0f}%  ·  重置 {fmt_reset(secondary.get('reset_at'))}"
                )
            if cx.get("credits"):
                lines.append(f"剩余积分 {cx['credits']}")
        elif cx.get("ok") and mode == "admin":
            spend = float(cx.get("spend") or 0)
            budget = float(cx.get("budget") or 0)
            lines.append(f"OpenAI 本月花费 ${spend:,.2f}" + (f" / ${budget:,.0f}" if budget else ""))
        else:
            lines.append("ChatGPT · " + (cx.get("hint") or cx.get("error") or "未连接，右键 → 设置"))

        local = cx.get("local") or {}
        if local.get("tokens"):
            lines.append(f"本地今日 {human_tokens(local['tokens'])} tokens")
        return "\n".join(lines)

    def _update_deepseek(self, ds: dict, history) -> None:
        pal = self._palette
        on = material.css(pal["on"])
        muted = material.css(pal["muted"])
        if ds.get("ok"):
            cur = ds.get("currency", "CNY")
            sym = "¥" if cur == "CNY" else "$"
            total = float(ds.get("total", 0.0))
            fraction = None
            if self._ds_reference is not None:
                reference, currency = self._ds_reference
                if cur == currency:
                    fraction = max(0.0, min(1.0, total / reference))
            self.ds_ring.set_fraction(fraction)
            self.tween.set_format(lambda v, s=sym: f"{s}{v:,.2f}")
            self.tween.to(total)
            self._fit_value(f"{sym}{total:,.2f}")
            self.ds_value.setStyleSheet(f"color:{on};background:transparent;")
            start = history.day_start_value("ds")
            if start is not None and abs(start - total) >= 0.005:
                delta = total - start
                self.ds_delta.setText(f"今日 {delta:+.2f}")
                self.ds_delta.setStyleSheet(
                    f"color:{material.css(pal['warn'] if delta < 0 else pal['green'])};background:transparent;"
                )
            else:
                self.ds_delta.setText("今日 0.00")
                self.ds_delta.setStyleSheet(f"color:{muted};background:transparent;")
        else:
            self.ds_ring.set_fraction(None)
            self.ds_value.setText("—")
            self.ds_value.setStyleSheet(f"color:{muted};background:transparent;")
            self.ds_delta.setText("未配置" if ds.get("need_key") else "读取失败")
            self.ds_delta.setStyleSheet(
                f"color:{material.css(pal['danger'])};background:transparent;"
            )

    def _update_codex(self, cx: dict) -> None:
        mode = cx.get("mode")
        local = cx.get("local") or {}
        muted = material.css(self._palette["muted"])
        self.row_secondary.setVisible(True)
        self.cap_primary.setText("5h")
        self.cap_secondary.setText("周")

        if cx.get("ok") and mode == "oauth":
            primary = cx.get("primary") or {}
            secondary = cx.get("secondary") or {}
            p_used = primary.get("used")
            s_used = secondary.get("used")
            for bar, lb, used in (
                (self.bar_primary, self.lb_primary, p_used),
                (self.bar_secondary, self.lb_secondary, s_used),
            ):
                color = self._pct_color(used)
                bar.set_value(used, color)
                lb.setText(f"{used:.0f}%" if used is not None else "—")
                lb.setStyleSheet(f"color:{material.css(color)};background:transparent;")
            plan = (cx.get("plan") or "").upper()
            self.cx_name.setText("CHATGPT")
            reset = primary.get("reset_at")
            bits = [plan] if plan else []
            if reset:
                bits.append(fmt_countdown(reset))
            self.cx_reset.setText(" · ".join(bits))
            self.cx_reset.setStyleSheet(f"color:{muted};background:transparent;")
            return

        if cx.get("ok") and mode == "admin":
            spend = float(cx.get("spend") or 0)
            budget = float(cx.get("budget") or 0)
            pct = (spend / budget * 100) if budget > 0 else None
            color = self._pct_color(pct)
            self.bar_primary.set_value(pct, color)
            self.lb_primary.setText(f"{pct:.0f}%" if pct is not None else "—")
            self.lb_primary.setStyleSheet(f"color:{material.css(color)};background:transparent;")
            self.cap_primary.setText("本月")
            self.row_secondary.setVisible(False)
            self.cx_name.setText("OPENAI")
            self.cx_reset.setText(f"已用 ${spend:,.0f}")
            self.cx_reset.setStyleSheet(f"color:{muted};background:transparent;")
            return

        # not connected: keep the row useful with local activity
        for bar, lb in ((self.bar_primary, self.lb_primary), (self.bar_secondary, self.lb_secondary)):
            bar.set_value(None)
            lb.setText("—")
            lb.setStyleSheet(f"color:{muted};background:transparent;")
        self.cx_name.setText("CHATGPT")
        tokens = local.get("tokens", 0)
        self.cx_reset.setText(f"今日 {human_tokens(tokens)}" if tokens else "未连接")
        self.cx_reset.setStyleSheet(f"color:{muted};background:transparent;")

    def _update_pill(self, ds: dict, cx: dict) -> None:
        parts = []
        if ds.get("ok"):
            symbol = "¥" if ds.get("currency", "CNY") == "CNY" else "$"
            parts.append(f"{symbol}{ds.get('total', 0):,.2f}")
        if cx.get("ok") and cx.get("primary") and cx.get("secondary"):
            p = cx["primary"].get("used")
            s = cx["secondary"].get("used")
            if p is not None and s is not None:
                parts.append(f"{p:.0f}% / {s:.0f}%")
        self.pill.setText("  ·  ".join(parts) if parts else "额度监控")
        self._sync_dock()

    # ---------------------------------------------------------------- collapse

    def toggle_collapsed(self) -> None:
        self.set_collapsed(not self.collapsed)

    def set_collapsed(self, value: bool) -> None:
        if value and not self.collapsed:
            self._expand_pos = (self.x(), self.y())
            self.cfg.set("pos", [self.x(), self.y()])
        elif not value:
            self._expanded_at = time.monotonic()
        self.collapsed = value
        self.cfg.set("collapsed", value)
        self.cfg.save()
        self._apply_collapsed_state(animate=True)
        self.collapsed_changed.emit(value)

    def _apply_collapsed_state(self, animate: bool) -> None:
        self.body.setVisible(not self.collapsed)
        self._apply_metrics(animate)
        self.update()

    # ----------------------------------------------------------------- painting

    def refresh_palette(self) -> None:
        """Re-sample the desktop and rebuild the liquid-glass colour scheme."""
        self.adaptive = bool(self.cfg.get("adaptive_color", True))
        self._desktop_sig = material.desktop_signature()
        self._palette = material.palette(self.adaptive)
        self._apply_palette()

    def _poll_desktop(self) -> None:
        if not self.adaptive:
            return
        sig = material.desktop_signature()
        if sig != self._desktop_sig:
            self.refresh_palette()

    def set_adaptive(self, enabled: bool) -> None:
        self.cfg.set("adaptive_color", bool(enabled))
        self.cfg.save()
        self.refresh_palette()

    def apply_shape(self) -> None:
        """Drop any leftover window region so the painted shape is the shape."""
        win32.clear_region(int(self.winId()))
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        body = QRectF(self.rect()).adjusted(SHADOW, SHADOW, -SHADOW, -SHADOW)
        pal = self._palette
        gl = pal["glass"]
        shape = tab_path if self.collapsed else rounded
        radius = STRIP_RADIUS if self.collapsed else SURFACE_RADIUS
        path = shape(body, radius)

        # soft float shadow under the sheet of glass
        _paint_shadow(p, body, gl["shadow"], self.collapsed)

        # wallpaper-tinted glass: light at the top-left, denser towards the bottom
        tint, deep = glass_alphas(pal)
        fill = QLinearGradient(body.topLeft(), body.bottomRight())
        fill.setColorAt(0.0, faded(gl["tint"], min(255, tint + 8)))
        fill.setColorAt(0.55, faded(gl["tint"], tint))
        fill.setColorAt(1.0, faded(gl["tint_deep"], deep))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(fill))
        p.drawPath(path)

        # specular bloom — the iOS "wet" top-left reflection
        sheen = QRadialGradient(QPointF(body.left() + body.width() * 0.18, body.top() + 2), body.width() * 1.05)
        white = QColor(255, 255, 255, gl["sheen"])
        clear_white = QColor(255, 255, 255, 0)
        sheen.setColorAt(0.0, white)
        sheen.setColorAt(0.45, faded(white, max(0, gl["sheen"] // 3)))
        sheen.setColorAt(1.0, clear_white)
        p.setBrush(QBrush(sheen))
        p.drawPath(path)

        # faint counter-light along the bottom edge, like a second pane behind the first
        under = QLinearGradient(body.bottomLeft(), body.topLeft())
        under.setColorAt(0.0, faded(white, 14 if pal["dark"] else 26))
        under.setColorAt(0.35, clear_white)
        p.setBrush(QBrush(under))
        p.drawPath(path)

        if self._hover:
            p.setBrush(QColor(255, 255, 255, 10 if pal["dark"] else 22))
            p.drawPath(path)

        # The reflection follows the same curve as the rim.
        rim = QLinearGradient(body.topLeft(), body.bottomRight())
        rim.setColorAt(0.0, gl["top_rim"])
        rim.setColorAt(0.48, gl["outer"])
        rim.setColorAt(1.0, gl["inner"])
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QBrush(rim), 1.0))
        p.drawPath(shape(body.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5))

        if self.collapsed:
            self._paint_arrow(p, body, pal)
            self._paint_strip_text(p, body, pal)

    def _paint_arrow(self, p: QPainter, body: QRectF, pal: dict) -> None:
        """Chevron at the top of the strip: it pulls out to the left."""
        col = QColor(pal["on"] if self._hover else pal["variant"])
        p.setPen(QPen(col, 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        cx = body.center().x()
        cy = body.top() + STRIP_ARROW
        p.drawPolyline(
            [
                QPointF(cx + 2.6, cy - 4.3),
                QPointF(cx - 2.2, cy),
                QPointF(cx + 2.6, cy + 4.3),
            ]
        )

    def _paint_strip_text(self, p: QPainter, body: QRectF, pal: dict) -> None:
        """The one-line summary, rotated so it reads bottom-to-top."""
        text = self.pill.text()
        if not text:
            return
        f = self._strip_font()
        fm = QFontMetrics(f)
        length = fm.horizontalAdvance(text)
        top = body.top() + STRIP_ARROW + 10
        bottom = body.bottom() - STRIP_TAIL
        start_y = (top + bottom) / 2 + min(length, bottom - top) / 2

        p.save()
        p.setFont(f)
        p.setPen(QColor(pal["on"]))
        p.translate(body.center().x(), start_y)
        p.rotate(-90)
        p.drawText(QPointF(0, (fm.ascent() - fm.descent()) / 2), text)
        p.restore()

    # ------------------------------------------------------------------- events

    def enterEvent(self, e) -> None:
        self._hover = True
        self.update()

    def leaveEvent(self, e) -> None:
        self._hover = False
        self.update()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            if self.collapsed:
                self._press_expand = True
                return
            self._drag_from = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e) -> None:
        if self._drag_from is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag_from)

    def mouseReleaseEvent(self, e) -> None:
        if self._press_expand:
            self._press_expand = False
            if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
                self.set_collapsed(False)
            return
        if self._drag_from is not None:
            self._drag_from = None
            self.save_position()

    def mouseDoubleClickEvent(self, e) -> None:
        if e.button() != Qt.LeftButton:
            return
        if not self.collapsed and time.monotonic() - self._expanded_at < 0.6:
            return  # this is just the second half of the click that expanded the tab
        self.toggle_collapsed()

    def contextMenuEvent(self, e) -> None:
        menu = SystemMenu(self)
        act_refresh = menu.addAction("立即刷新")
        act_top = menu.addAction("窗口置顶")
        act_top.setCheckable(True)
        act_top.setChecked(self.topmost)
        act_auto = menu.addAction("全屏应用时自动隐藏")
        act_auto.setCheckable(True)
        act_auto.setChecked(bool(self.cfg.get("auto_hide_fullscreen", True)))
        act_adaptive = menu.addAction("跟随壁纸取色")
        act_adaptive.setCheckable(True)
        act_adaptive.setChecked(self.adaptive)
        act_recolor = menu.addAction("重新取色")
        menu.addSeparator()
        act_collapse = menu.addAction("展开" if self.collapsed else "收起")
        act_settings = menu.addAction("设置…")
        act_hide = menu.addAction("隐藏到托盘")
        menu.addSeparator()
        act_quit = menu.addAction("退出")

        chosen = menu.exec(e.globalPos())
        if chosen == act_refresh:
            self.refresh_requested.emit()
        elif chosen == act_top:
            self.topmost_changed.emit(not self.topmost)
        elif chosen == act_auto:
            self.cfg.set("auto_hide_fullscreen", act_auto.isChecked())
            self.cfg.save()
        elif chosen == act_adaptive:
            self.set_adaptive(act_adaptive.isChecked())
        elif chosen == act_recolor:
            self.refresh_palette()
        elif chosen == act_collapse:
            self.toggle_collapsed()
        elif chosen == act_settings:
            self.settings_requested.emit()
        elif chosen == act_hide:
            self.hide_requested.emit()
        elif chosen == act_quit:
            self.quit_requested.emit()


# ------------------------------------------------------------------- tray icon


def make_tray_icon(size: int = 64) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    rect = QRectF(2, 2, size - 4, size - 4)
    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0, QColor("#232838"))
    grad.setColorAt(1, QColor("#101218"))
    p.setPen(QPen(QColor(255, 255, 255, 60), 2))
    p.setBrush(grad)
    p.drawRoundedRect(rect, size * 0.26, size * 0.26)

    box = rect.adjusted(size * 0.20, size * 0.20, -size * 0.20, -size * 0.20)
    p.setPen(QPen(QColor(DS_BLUE), size * 0.075, Qt.SolidLine, Qt.RoundCap))
    p.drawArc(box, 90 * 16, -270 * 16)
    inner = box.adjusted(size * 0.12, size * 0.12, -size * 0.12, -size * 0.12)
    p.setPen(QPen(QColor(CX_GREEN), size * 0.065, Qt.SolidLine, Qt.RoundCap))
    p.drawArc(inner, -90 * 16, -200 * 16)
    p.end()
    return QIcon(pm)


# --------------------------------------------------------------- settings dialog


def qss(pal: dict) -> str:
    """iOS-style settings sheet: frosted inputs, pill buttons, tinted text."""
    on = pal["on"]
    muted = pal["muted"]
    sub = pal["variant"]
    accent = pal["accent"]
    accent_text = pal["accent_text"]
    field = pal["field"]
    field_hover = pal["field_hover"]
    field_border = pal["border"]
    popup = pal["panel"]
    c = material.css
    return f"""
    QDialog {{ background: transparent; }}
    QWidget {{ background: transparent; font-family: "{FONT}"; }}
    QLabel {{ color: {c(sub)}; background: transparent; font-size: 12px; }}
    QLabel#h1 {{ color: {c(on)}; font-size: 16px; font-weight: 600; }}
    QLabel#sec {{ color: {c(muted)}; font-size: 10px; font-weight: 600; letter-spacing: 1.4px; }}
    QLabel#hint {{ color: {c(muted)}; font-size: 11px; }}
    QLineEdit, QDoubleSpinBox, QComboBox {{
        background: {c(field)}; border: 1px solid {c(field_border)};
        border-radius: 9px; padding: 4px 9px; color: {c(on)};
        font-size: 13px;
        selection-background-color: {c(accent)}; selection-color: {c(accent_text)};
        min-height: 16px;
    }}
    QLineEdit:hover, QDoubleSpinBox:hover, QComboBox:hover {{ background: {c(field_hover)}; }}
    QLineEdit:focus, QDoubleSpinBox:focus, QComboBox:focus {{
        border: 1px solid {c(accent)}; background: {c(field_hover)};
    }}
    QComboBox::drop-down {{ border: none; width: 20px; }}
    QComboBox QAbstractItemView {{
        background: {c(popup)}; color: {c(on)}; border: 1px solid {c(field_border)};
        border-radius: 10px; padding: 4px; selection-background-color: {c(pal["selection"])};
        selection-color: {c(on)}; outline: none;
    }}
    QCheckBox {{ color: {c(on)}; font-size: 12px; spacing: 8px; background: transparent; }}
    QCheckBox::indicator {{
        width: 15px; height: 15px; border-radius: 7px;
        border: 1px solid {c(field_border)}; background: {c(field)};
    }}
    QCheckBox::indicator:checked {{ background: {c(accent)}; border-color: {c(accent)}; }}
    QPushButton#primary {{
        background: {c(accent)}; color: {c(accent_text)}; border: none; border-radius: 16px;
        padding: 6px 18px; font-size: 12px; font-weight: 600; min-width: 44px;
    }}
    QPushButton#primary:hover {{ background: {c(accent.lighter(108))}; }}
    QPushButton#primary:pressed {{ background: {c(accent.darker(110))}; }}
    QPushButton#ghost {{
        background: {c(field)}; color: {c(on)}; border: 1px solid {c(field_border)};
        border-radius: 12px; padding: 6px 16px; font-size: 12px; min-width: 44px;
    }}
    QPushButton#ghost:hover {{ background: {c(field_hover)}; }}
    QScrollBar:vertical {{ width: 6px; background: transparent; }}
    QScrollBar::handle:vertical {{ background: {c(field_border)}; border-radius: 3px; min-height: 24px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
    """


class SettingsDialog(QDialog):
    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._drag = None
        self._pal = None
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowTitle("额度监控 · 设置")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self._build()
        self._sync_theme()
        self._load()
        self._fit_to_content()
        self._theme_timer = QTimer(self)
        self._theme_timer.setInterval(750)
        self._theme_timer.timeout.connect(self._sync_theme)

    def _sync_theme(self) -> None:
        dark = material.system_is_dark()
        if self._pal is None or self._pal["dark"] != dark:
            self._pal = chrome_palette(dark)
            self.setStyleSheet(qss(self._pal))
            self.btn_x.set_colors(self._pal["on"], self._pal["muted"])
            self.update()

    def showEvent(self, event) -> None:
        self._sync_theme()
        self._theme_timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self._theme_timer.stop()
        super().hideEvent(event)

    def _fit_to_content(self) -> None:
        """Grow to whatever the form actually needs — never squeeze the inputs."""
        lay = self.layout()
        lay.activate()
        hint = lay.sizeHint()
        screen = self.screen() or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        max_h = (avail.height() - 80) if avail else 900
        self.setFixedSize(max(398, hint.width()), min(hint.height() + 2, max_h))

    def paintEvent(self, _e) -> None:
        paint_chrome(self, self._pal, DIALOG_RADIUS, margin=8)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e) -> None:
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _e) -> None:
        self._drag = None

    def _row(self, title: str, widget: QWidget, hint: str = "") -> QVBoxLayout:
        box = QVBoxLayout()
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(3)
        box.addWidget(QLabel(title))
        box.addWidget(widget)
        if hint:
            label = QLabel(hint)
            label.setObjectName("hint")
            box.addWidget(label)
        return box

    def _section(self, text: str) -> QLabel:
        lb = QLabel(text)
        lb.setObjectName("sec")
        return lb

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("设置")
        title.setObjectName("h1")
        head.addWidget(title)
        head.addStretch(1)
        self.btn_x = IconButton("close", size=22)
        self.btn_x.clicked = self.reject
        head.addWidget(self.btn_x)
        root.addLayout(head)

        root.addWidget(self._section("DEEPSEEK"))
        self.ed_ds = QLineEdit()
        self.ed_ds.setEchoMode(QLineEdit.Password)
        self.ed_ds.setPlaceholderText("sk-…")
        root.addLayout(self._row("API Key", self.ed_ds, "API Key 仅保存在本机。余额上涨时，圆环重设为 100%。"))

        root.addWidget(self._section("CHATGPT / CODEX"))
        self.ed_token = QLineEdit()
        self.ed_token.setEchoMode(QLineEdit.Password)
        self.ed_token.setPlaceholderText("留空 = 自动读取 ~/.codex/auth.json")
        root.addLayout(self._row("Access Token（可选）", self.ed_token))
        self.ed_acct = QLineEdit()
        self.ed_acct.setPlaceholderText("chatgpt-account-id（可选）")
        root.addLayout(self._row("Account ID（可选）", self.ed_acct, "在 Codex 客户端登录 ChatGPT 后无需填写"))

        root.addWidget(self._section("OPENAI API（可选）"))
        self.ed_admin = QLineEdit()
        self.ed_admin.setEchoMode(QLineEdit.Password)
        self.ed_admin.setPlaceholderText("组织 Admin Key，用于按量计费账单")
        root.addLayout(self._row("Admin Key", self.ed_admin))
        self.sp_budget = QDoubleSpinBox()
        self.sp_budget.setRange(0, 100000)
        self.sp_budget.setPrefix("$ ")
        self.sp_budget.setDecimals(2)
        root.addLayout(self._row("每月预算", self.sp_budget))

        root.addWidget(self._section("外观与行为"))
        grid = QHBoxLayout()
        grid.setSpacing(10)
        self.cb_top = QCheckBox("窗口置顶")
        self.cb_auto = QCheckBox("全屏应用时自动隐藏")
        self.cb_boot = QCheckBox("开机自启")
        grid.addWidget(self.cb_top)
        grid.addWidget(self.cb_auto)
        grid.addWidget(self.cb_boot)
        grid.addStretch(1)
        root.addLayout(grid)

        body_row = QHBoxLayout()
        body_row.setSpacing(12)
        self.cb_interval = QComboBox()
        for label, secs in (("1 分钟", 60), ("2 分钟", 120), ("5 分钟", 300), ("10 分钟", 600), ("30 分钟", 1800)):
            self.cb_interval.addItem(label, secs)
        col1 = QVBoxLayout()
        col1.setSpacing(4)
        col1.addWidget(QLabel("刷新间隔"))
        col1.addWidget(self.cb_interval)
        body_row.addLayout(col1, 1)

        col2 = QVBoxLayout()
        col2.setSpacing(4)
        col2.addWidget(QLabel("配色"))
        holder = QWidget()
        holder.setFixedHeight(30)
        hold = QHBoxLayout(holder)
        hold.setContentsMargins(0, 0, 0, 0)
        hold.setSpacing(0)
        self.cb_adaptive = QCheckBox("跟随壁纸自动取色")
        hold.addWidget(self.cb_adaptive, 0, Qt.AlignVCenter)
        hold.addStretch(1)
        col2.addWidget(holder)
        body_row.addLayout(col2, 1)
        root.addLayout(body_row)

        root.addStretch(1)

        foot = QHBoxLayout()
        foot.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("ghost")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("保存")
        ok.setObjectName("primary")
        ok.clicked.connect(self._save)
        ok.setDefault(True)
        foot.addWidget(cancel)
        foot.addWidget(ok)
        root.addLayout(foot)

    def _load(self) -> None:
        cfg = self.cfg
        self.ed_ds.setText(cfg.get("deepseek_key") or "")
        self.ed_token.setText(cfg.get("codex_access_token") or "")
        self.ed_acct.setText(cfg.get("codex_account_id") or "")
        self.ed_admin.setText(cfg.get("openai_admin_key") or "")
        self.sp_budget.setValue(float(cfg.get("openai_budget_usd") or 0))
        self.cb_top.setChecked(bool(cfg.get("topmost", True)))
        self.cb_auto.setChecked(bool(cfg.get("auto_hide_fullscreen", True)))
        self.cb_boot.setChecked(bool(cfg.get("autostart", False)))
        self.cb_adaptive.setChecked(bool(cfg.get("adaptive_color", True)))
        secs = int(cfg.get("refresh_seconds") or 300)
        idx = self.cb_interval.findData(secs)
        self.cb_interval.setCurrentIndex(idx if idx >= 0 else 2)

    def _save(self) -> None:
        cfg = self.cfg
        cfg.set("deepseek_key", self.ed_ds.text().strip())
        cfg.set("codex_access_token", self.ed_token.text().strip())
        cfg.set("codex_account_id", self.ed_acct.text().strip())
        cfg.set("openai_admin_key", self.ed_admin.text().strip())
        cfg.set("openai_budget_usd", float(self.sp_budget.value()))
        cfg.set("topmost", self.cb_top.isChecked())
        cfg.set("auto_hide_fullscreen", self.cb_auto.isChecked())
        cfg.set("autostart", self.cb_boot.isChecked())
        cfg.set("refresh_seconds", int(self.cb_interval.currentData() or 300))
        cfg.set("adaptive_color", self.cb_adaptive.isChecked())
        cfg.save()
        self.accept()
