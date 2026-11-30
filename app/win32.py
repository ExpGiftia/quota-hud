"""Thin Win32 helpers (ctypes only) used by the HUD.

- global hotkey registration
- foreground-window fullscreen detection (so the HUD gets out of the way of games / videos)
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
DWMWA_CLOAKED = 14
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38
MONITOR_DEFAULTTONEAREST = 2

WCA_ACCENT_POLICY = 19
ACCENT_DISABLED = 0
ACCENT_ENABLE_BLURBEHIND = 3
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4
ACCENT_ENABLE_HOSTBACKDROP = 5


class ACCENTPOLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int),
        ("AccentFlags", ctypes.c_int),
        ("GradientColor", ctypes.c_uint),
        ("AnimationId", ctypes.c_int),
    ]


class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int),
        ("Data", ctypes.c_void_p),
        ("SizeOfData", ctypes.c_size_t),
    ]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wt.LONG),
        ("top", wt.LONG),
        ("right", wt.LONG),
        ("bottom", wt.LONG),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wt.DWORD),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wt.HWND),
        ("message", wt.UINT),
        ("wParam", wt.WPARAM),
        ("lParam", wt.LPARAM),
        ("time", wt.DWORD),
        ("pt", wt.POINT),
        ("lPrivate", wt.DWORD),
    ]


user32.GetForegroundWindow.restype = wt.HWND
user32.GetDesktopWindow.restype = wt.HWND
user32.GetShellWindow.restype = wt.HWND
user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
user32.MonitorFromWindow.restype = wt.HANDLE
user32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wt.BOOL
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindowVisible.restype = wt.BOOL
user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
user32.RegisterHotKey.restype = wt.BOOL
user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wt.BOOL


def register_hotkey(hwnd: int, kid: int, mods: int, vk: int) -> bool:
    return bool(user32.RegisterHotKey(hwnd, kid, mods | MOD_NOREPEAT, vk))


def unregister_hotkey(hwnd: int, kid: int) -> None:
    user32.UnregisterHotKey(hwnd, kid)


# --------------------------------------------------------------- glass / acrylic


def _set_accent(hwnd: int, state: int, tint: int = 0) -> bool:
    fn = getattr(user32, "SetWindowCompositionAttribute", None)
    if fn is None:
        return False
    fn.argtypes = [wt.HWND, ctypes.POINTER(WINDOWCOMPOSITIONATTRIBDATA)]
    fn.restype = wt.BOOL
    accent = ACCENTPOLICY(state, 2, tint, 0)
    data = WINDOWCOMPOSITIONATTRIBDATA(
        WCA_ACCENT_POLICY, ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p), ctypes.sizeof(accent)
    )
    try:
        return bool(fn(wt.HWND(hwnd), ctypes.byref(data)))
    except OSError:
        return False


def enable_acrylic(hwnd: int, tint_abgr: int = 0x4A0B0D12) -> bool:
    """Real blur-behind (acrylic). tint is 0xAABBGGRR."""
    return _set_accent(hwnd, ACCENT_ENABLE_ACRYLICBLURBEHIND, tint_abgr)


def enable_blur(hwnd: int) -> bool:
    return _set_accent(hwnd, ACCENT_ENABLE_BLURBEHIND)


def disable_glass(hwnd: int) -> None:
    _set_accent(hwnd, ACCENT_DISABLED)


def round_corners(hwnd: int, mode: int = 2) -> bool:
    """DWMWCP_ROUND so DWM clips the (rectangular) blur layer to our radius."""
    value = ctypes.c_int(mode)
    try:
        res = dwmapi.DwmSetWindowAttribute(
            wt.HWND(hwnd), DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(value), ctypes.sizeof(value)
        )
        return res == 0
    except OSError:
        return False


gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
gdi32.CreateRoundRectRgn.restype = wt.HRGN
user32.SetWindowRgn.argtypes = [wt.HWND, wt.HRGN, wt.BOOL]
user32.SetWindowRgn.restype = ctypes.c_int


def set_round_region(hwnd: int, x: int, y: int, w: int, h: int, radius: int) -> bool:
    """Clip the whole window (including the blur layer) to a rounded rect."""
    rgn = gdi32.CreateRoundRectRgn(x, y, x + w + 1, y + h + 1, radius * 2, radius * 2)
    if not rgn:
        return False
    return bool(user32.SetWindowRgn(wt.HWND(hwnd), rgn, True))


def clear_region(hwnd: int) -> None:
    user32.SetWindowRgn(wt.HWND(hwnd), None, True)


gdi32.CreatePolygonRgn.argtypes = [ctypes.POINTER(wt.POINT), ctypes.c_int, ctypes.c_int]
gdi32.CreatePolygonRgn.restype = wt.HRGN
gdi32.CombineRgn.argtypes = [wt.HRGN, wt.HRGN, wt.HRGN, ctypes.c_int]
gdi32.CombineRgn.restype = ctypes.c_int
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteObject.restype = wt.BOOL
user32.GetWindowRgn.argtypes = [wt.HWND, wt.HRGN]
user32.GetWindowRgn.restype = ctypes.c_int
user32.GetWindowRgnBox.argtypes = [wt.HRGN, ctypes.POINTER(RECT)]
user32.GetWindowRgnBox.restype = ctypes.c_int

RGN_OR = 2
RGN_COPY = 5


def polygon_region(points: list[tuple[int, int]]) -> int:
    """GDI region from an even-odd polygon (Qt fill points of a rounded path)."""
    if len(points) < 3:
        return 0
    buf = (wt.POINT * len(points))(*[wt.POINT(int(x), int(y)) for x, y in points])
    return int(gdi32.CreatePolygonRgn(buf, len(points), 1))


def apply_region(hwnd: int, region: int) -> bool:
    """Hand a region to the window; on success Windows owns it (do not delete)."""
    if not region:
        return False
    ok = bool(user32.SetWindowRgn(wt.HWND(hwnd), wt.HRGN(region), True))
    if not ok:
        gdi32.DeleteObject(wt.HGDIOBJ(region))
    return ok


def window_region_box(hwnd: int) -> tuple[int, int, int, int] | None:
    """Bounding box of the window region (window coordinates), or None if unset."""
    rgn = user32.GetWindowRgn(wt.HWND(hwnd), None)
    if not rgn:
        return None
    rect = RECT()
    kind = user32.GetWindowRgnBox(wt.HRGN(rgn), ctypes.byref(rect))
    if kind in (0, 1):  # ERROR / NULLREGION
        return None
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def region_covers(hwnd: int, x: int, y: int, w: int, h: int) -> bool:
    box = window_region_box(hwnd)
    return box is not None and box[0] <= x and box[1] <= y and box[0] + box[2] >= x + w and box[1] + box[3] >= y + h


def union_regions(parts: list[int]) -> int:
    """OR several polygons into one region (multiple sub-regions allowed)."""
    total = 0
    for pts in parts:
        piece = polygon_region(pts)
        if not piece:
            continue
        if not total:
            total = piece
            continue
        merged = int(gdi32.CreateRectRgn(0, 0, 0, 0))
        if gdi32.CombineRgn(wt.HRGN(merged), wt.HRGN(total), wt.HRGN(piece), RGN_OR) == 0:
            gdi32.DeleteObject(wt.HGDIOBJ(merged))
            gdi32.DeleteObject(wt.HGDIOBJ(piece))
            continue
        gdi32.DeleteObject(wt.HGDIOBJ(total))
        gdi32.DeleteObject(wt.HGDIOBJ(piece))
        total = merged
    return total


# ------------------------------------------------------------------ drag / OS ui


def is_composition_enabled() -> bool:
    """True when DWM compositing is on (translucency actually works)."""
    dwmapi.DwmIsCompositionEnabled.argtypes = [ctypes.POINTER(wt.BOOL)]
    dwmapi.DwmIsCompositionEnabled.restype = ctypes.c_long
    enabled = wt.BOOL(0)
    try:
        return dwmapi.DwmIsCompositionEnabled(ctypes.byref(enabled)) == 0 and bool(enabled.value)
    except OSError:
        return False


def alpha_blend_allowed() -> bool:
    """Windows "Transparency effects" setting (SystemParametersInfo SPI_GETCLIENTAREAANIMATION)."""
    enabled = wt.BOOL(1)
    try:
        ok = user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
    except OSError:
        return True
    return bool(enabled.value) if ok else True


user32.ReleaseCapture.argtypes = []
user32.ReleaseCapture.restype = wt.BOOL
user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.GetKeyState.argtypes = [ctypes.c_int]
user32.GetKeyState.restype = ctypes.c_short

WM_NCLBUTTONDOWN = 0x00A1
HTCAPTION = 2
VK_LBUTTON = 0x01


def begin_drag(hwnd: int) -> None:
    """Let Windows move the window (snappy, takes part in the OS drag loop)."""
    user32.ReleaseCapture()
    user32.SendMessageW(wt.HWND(hwnd), WM_NCLBUTTONDOWN, HTCAPTION, 0)


def left_button_down() -> bool:
    return bool(user32.GetKeyState(VK_LBUTTON) & 0x8000)

def _cloaked(hwnd: int) -> bool:
    value = ctypes.c_int(0)
    res = dwmapi.DwmGetWindowAttribute(
        wt.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value)
    )
    return res == 0 and value.value != 0


def _class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _monitor_bounds(hwnd: int) -> tuple[int, int, int, int]:
    mon = user32.MonitorFromWindow(wt.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
        return (0, 0, 0, 0)
    r = info.rcMonitor
    return (r.right - r.left, r.bottom - r.top, r.left, r.top)


_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def fullscreen_foreground(exclude: set[int] | None = None) -> int:
    """Return the HWND of a foreground window that covers its whole monitor.

    Returns 0 when the foreground window is the desktop, the taskbar, a cloaked
    window or one of the windows in ``exclude`` (our own HUD).
    """
    exclude = exclude or set()
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 0
    hwnd = int(hwnd)
    if hwnd in exclude or hwnd in (int(user32.GetDesktopWindow()), int(user32.GetShellWindow())):
        return 0
    if not user32.IsWindowVisible(wt.HWND(hwnd)) or _cloaked(hwnd):
        return 0
    if _class_name(hwnd) in _SHELL_CLASSES:
        return 0

    rect = RECT()
    if not user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(rect)):
        return 0
    mon_w, mon_h, mon_x, mon_y = _monitor_bounds(hwnd)
    if mon_w <= 0 or mon_h <= 0:
        return 0

    w = rect.right - rect.left
    h = rect.bottom - rect.top
    covers = w >= mon_w - 2 and h >= mon_h - 2
    aligned = rect.left <= mon_x + 2 and rect.top <= mon_y + 2
    return hwnd if (covers and aligned) else 0
