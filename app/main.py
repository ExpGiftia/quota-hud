"""Quota HUD — always-on-top floating monitor for DeepSeek balance and Codex quota.

Hotkey (default Ctrl+Alt+Q) drops the window down / brings it back. It also
gets out of the way automatically while a fullscreen app is in front.
"""
from __future__ import annotations

import ctypes
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import (  # noqa: E402
    QAbstractNativeEventFilter,
    QObject,
    QRunnable,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QCursor, QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication, QSystemTrayIcon  # noqa: E402

import sources  # noqa: E402
import ui  # noqa: E402
import win32  # noqa: E402

HOTKEY_ID = 0xB10C
MUTEX_NAME = "Local\\QuotaHUD-singleton"

KEYMAP = {
    "Q": 0x51, "W": 0x57, "E": 0x45, "R": 0x52, "T": 0x54, "Y": 0x59, "U": 0x55, "I": 0x49,
    "O": 0x4F, "P": 0x50, "A": 0x41, "S": 0x53, "D": 0x44, "F": 0x46, "G": 0x47, "H": 0x48,
    "J": 0x4A, "K": 0x4B, "L": 0x4C, "Z": 0x5A, "X": 0x58, "C": 0x43, "V": 0x56, "B": 0x42,
    "N": 0x4E, "M": 0x4D, "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73, "F5": 0x74,
    "F6": 0x75, "F7": 0x76, "F8": 0x77, "F9": 0x78, "F10": 0x79, "F11": 0x7A, "F12": 0x7B,
    "SPACE": 0x20, "`": 0xC0,
}


def parse_hotkey(text: str) -> tuple[int, int] | None:
    mods = 0
    key = None
    for part in (text or "").split("+"):
        token = part.strip().upper()
        if token in ("CTRL", "CONTROL"):
            mods |= win32.MOD_CONTROL
        elif token == "ALT":
            mods |= win32.MOD_ALT
        elif token == "SHIFT":
            mods |= win32.MOD_SHIFT
        elif token in ("WIN", "META"):
            mods |= win32.MOD_WIN
        elif token in KEYMAP:
            key = KEYMAP[token]
    if key is None or not mods:
        return None
    return mods, key


# ------------------------------------------------------------------ worker thread


class WorkerSignals(QObject):
    done = Signal(dict)


class FetchTask(QRunnable):
    def __init__(self, cfg: sources.Config, signals: WorkerSignals):
        super().__init__()
        self.cfg = cfg
        self.signals = signals

    def run(self) -> None:
        snapshot = sources.collect(self.cfg)
        self.signals.done.emit(snapshot)


# ------------------------------------------------------------------------ hotkey


class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, event_type, message):
        try:
            if bytes(event_type) == b"windows_generic_MSG":
                msg = win32.MSG.from_address(int(message))
                if msg.message == win32.WM_HOTKEY and int(msg.wParam) == HOTKEY_ID:
                    self.callback()
                    return True, 0
        except Exception:
            pass
        return False, 0


# ---------------------------------------------------------------------- controller


class Controller(QObject):
    def __init__(self, app: QApplication):
        super().__init__()
        self.app = app
        self.cfg = sources.Config()
        self.history = sources.History()
        self.hud = ui.HudWindow(self.cfg)
        self.signals = WorkerSignals()
        self.signals.done.connect(self._on_snapshot)
        self.pool = QThreadPool.globalInstance()
        self.busy = False
        self.user_wants_visible = True
        self.fs_active = False
        self.settings_dialog: ui.SettingsDialog | None = None
        self._registered = False

        self._build_tray()
        self._wire()
        self._register_hotkey()
        self.hotkey_filter = HotkeyFilter(self.on_hotkey)
        self.app.installNativeEventFilter(self.hotkey_filter)

        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(lambda: self.refresh(silent=True))
        self._apply_interval()

        self.fs_timer = QTimer(self)
        self.fs_timer.timeout.connect(self._check_fullscreen)
        self.fs_timer.start(700)

        last = sources.load_last_snapshot()
        if last:
            self.hud.set_snapshot(last, self.history, cached=True)
            self.hud.set_status("缓存数据 · 正在刷新…", ui.MUTED)

        self.hud.show()
        self.hud.setWindowOpacity(0.0)
        self._fade(0.0, 1.0)
        self.hud.apply_shape()
        QTimer.singleShot(500, lambda: self.refresh(silent=True))

    # ------------------------------------------------------------------ setup

    def _wire(self) -> None:
        self.hud.settings_requested.connect(self.open_settings)
        self.hud.hide_requested.connect(lambda: self.hide_hud())
        self.hud.refresh_requested.connect(lambda: self.refresh(silent=False))
        self.hud.quit_requested.connect(self.quit)
        self.hud.topmost_changed.connect(self.set_topmost)
        self.hud.collapsed_changed.connect(lambda _v: self._sync_tray_text())

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(ui.make_tray_icon())
        self.tray.setToolTip("额度监控")
        self.tray_menu = menu = ui.SystemMenu()
        self.act_toggle = menu.addAction("隐藏悬浮窗")
        self.act_toggle.triggered.connect(self.toggle_visible)
        act_refresh = menu.addAction("立即刷新")
        act_refresh.triggered.connect(lambda: self.refresh(silent=False))
        self.act_top = menu.addAction("窗口置顶")
        self.act_top.setCheckable(True)
        self.act_top.setChecked(bool(self.cfg.get("topmost", True)))
        self.act_top.triggered.connect(self.set_topmost)
        menu.addSeparator()
        act_settings = menu.addAction("设置…")
        act_settings.triggered.connect(self.open_settings, Qt.QueuedConnection)
        menu.addSeparator()
        act_quit = menu.addAction("退出")
        act_quit.triggered.connect(self.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _register_hotkey(self) -> None:
        hwnd = int(self.hud.winId())
        parsed = parse_hotkey(str(self.cfg.get("hotkey") or "Ctrl+Alt+Q"))
        candidates = [parsed] if parsed else []
        candidates += [(win32.MOD_CONTROL | win32.MOD_ALT, KEYMAP[k]) for k in ("Q", "B", "J", "F9")]
        for mods_key in candidates:
            if not mods_key:
                continue
            mods, key = mods_key
            if win32.register_hotkey(hwnd, HOTKEY_ID, mods, key):
                self._registered = True
                return
        self.hud.set_status("快捷键被占用，可用托盘菜单", ui.WARN)

    def _apply_interval(self) -> None:
        secs = max(30, int(self.cfg.get("refresh_seconds") or 300))
        self.refresh_timer.start(secs * 1000)

    # ------------------------------------------------------------------ actions

    def refresh(self, silent: bool = True) -> None:
        if self.busy:
            return
        self.busy = True
        if not silent:
            self.hud.set_status("正在刷新…", ui.MUTED)
        task = FetchTask(self.cfg, self.signals)
        self.pool.start(task)

    def _on_snapshot(self, snapshot: dict) -> None:
        self.busy = False
        self.history.add(snapshot)
        sources.save_last_snapshot(snapshot)
        self.hud.set_snapshot(snapshot, self.history)
        self._sync_tray_text()

    def _sync_tray_text(self) -> None:
        ds = self.hud.pill.text()
        status = getattr(self.hud, "_status", "")
        parts = [p for p in ("额度监控", ds, status) if p]
        self.tray.setToolTip(" · ".join(parts))

    def toggle_visible(self) -> None:
        if self.hud.isVisible():
            self.hide_hud()
        else:
            self.show_hud()

    def show_hud(self) -> None:
        self.user_wants_visible = True
        self.hud.show()
        self.hud.apply_shape()
        self._fade(0.0, 1.0)
        self.hud.raise_()
        self._sync_toggle_action()

    def hide_hud(self) -> None:
        self.user_wants_visible = False
        self._fade(float(self.hud.windowOpacity()), 0.0, on_done=self.hud.hide)
        self._sync_toggle_action()

    def _sync_toggle_action(self) -> None:
        self.act_toggle.setText("隐藏悬浮窗" if self.hud.isVisible() else "显示悬浮窗")

    def _fade(self, start: float, end: float, on_done=None) -> None:
        from PySide6.QtCore import QEasingCurve, QPropertyAnimation

        anim = QPropertyAnimation(self.hud, b"windowOpacity", self)
        anim.setDuration(180)
        anim.setStartValue(start)
        anim.setEndValue(end)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        if on_done:
            anim.finished.connect(on_done)
        self._fade_anim = anim
        anim.start()

    def on_hotkey(self) -> None:
        self.toggle_visible()

    def set_topmost(self, enabled: bool) -> None:
        self.cfg.set("topmost", bool(enabled))
        self.cfg.save()
        self.act_top.setChecked(bool(enabled))
        self.hud.set_topmost(bool(enabled))
        self.hud.apply_shape()

    def open_settings(self) -> None:
        dlg = self.settings_dialog
        if dlg is None:
            dlg = ui.SettingsDialog(self.cfg)
            dlg.setWindowFlag(Qt.WindowStaysOnTopHint, self.hud.isVisible() and self.hud.topmost)
            dlg.finished.connect(self._settings_finished)
            self.settings_dialog = dlg
            screen = QGuiApplication.screenAt(QCursor.pos()) or self.hud.screen()
            if screen is not None:
                area = screen.availableGeometry()
                dlg.move(area.center() - dlg.rect().center())
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _settings_finished(self, result: int) -> None:
        dlg = self.settings_dialog
        self.settings_dialog = None
        if dlg is not None:
            dlg.deleteLater()
        if result == ui.QDialog.Accepted:
            self.cfg.load()
            self.hud.refresh_palette()
            self.hud.apply_shape()
            self.set_topmost(bool(self.cfg.get("topmost", True)))
            self._apply_interval()
            self.apply_autostart(bool(self.cfg.get("autostart", False)))
            self.hud.set_status("正在刷新…", ui.MUTED)
            self.refresh(silent=True)

    def apply_autostart(self, enabled: bool) -> None:
        try:
            import winreg

            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as k:
                if enabled:
                    if getattr(sys, "frozen", False):
                        value = f'"{sys.executable}"'
                    else:
                        launcher = sources.ROOT / "启动.vbs"
                        value = f'wscript.exe "{launcher}"'
                    winreg.SetValueEx(k, "QuotaHUD", 0, winreg.REG_SZ, value)
                else:
                    try:
                        winreg.DeleteValue(k, "QuotaHUD")
                    except FileNotFoundError:
                        pass
        except OSError:
            pass

    # ------------------------------------------------------------- fullscreen

    def _check_fullscreen(self) -> None:
        if not self.cfg.get("auto_hide_fullscreen", True):
            self.fs_active = False
            return
        exclude = {int(self.hud.winId())}
        if self.settings_dialog and self.settings_dialog.isVisible():
            exclude.add(int(self.settings_dialog.winId()))
        hwnd = win32.fullscreen_foreground(exclude)
        active = bool(hwnd)
        if active == self.fs_active:
            if active is False and self.user_wants_visible and not self.hud.isVisible():
                self.hud.show()
            return
        self.fs_active = active
        if active:
            if self.hud.isVisible():
                self.hud.hide()
        elif self.user_wants_visible:
            self.show_hud()

    # ---------------------------------------------------------------- tray/quit

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.Trigger:
            self.toggle_visible()

    def quit(self) -> None:
        if self._registered:
            try:
                win32.unregister_hotkey(int(self.hud.winId()), HOTKEY_ID)
            except Exception:
                pass
        self.hud.save_position()
        self.cfg.save()
        self.tray.hide()
        self.app.quit()


def main() -> int:
    smoke = sys.argv[1:] == ["--smoke-test"]
    if not smoke:
        ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return 0

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    if sys.platform == "win32":
        os.environ.setdefault("QT_QPA_PLATFORM", "direct2d;windows")
    app = QApplication(sys.argv)
    app.setApplicationName("QuotaHUD")
    app.setQuitOnLastWindowClosed(False)

    if smoke:
        cfg = sources.Config()
        hud = ui.HudWindow(cfg)
        settings = ui.SettingsDialog(cfg)
        return 0 if hud.width() > 0 and settings.isEnabled() and not hud.grab().isNull() else 1

    controller = Controller(app)
    app.aboutToQuit.connect(lambda: controller.hud.save_position())
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
