"""Windows polish for the GUI. Every function is a no-op on other platforms (except glyph_icon).

- init_app(): Fusion style (fully themed by theme.py), Segoe UI Variable, taskbar identity and app icon.
- style_window(): native title bar / border colors of dialogs follow the theme (DWM, Windows 11).
- style_all_windows(): does that for every dialog as it opens.
- glyph_icon() / apply_icons(): Segoe Fluent Icons glyphs, recolored with the theme.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QStyleFactory, QToolButton

IS_WIN = sys.platform == "win32"
APP_ID = "GPCWindows.GPCWindows"
ICON = Path(__file__).with_name("data") / "gpcwindows.png"

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36

# Segoe Fluent Icons / Segoe MDL2 Assets code points
GLYPHS = {"new": "", "open": "", "save": "", "compile": "", "run": "",
          "stop": "",
          # icon rail
          "controller": "", "devices": "", "monitor": "", "recorder": "",
          "quickref": "", "picker": "", "settings": "",
          # caption buttons and panel headers
          "minimize": "", "maximize": "", "restore": "", "close": "", "collapse": ""}


def init_app(app: QApplication):
    # Fusion draws only what the palette + stylesheet say, so the app looks the same on every PC
    if "Fusion" in QStyleFactory.keys():
        app.setStyle("Fusion")
    if not IS_WIN:
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)   # own taskbar group + icon
    except (OSError, AttributeError):
        pass
    families = set(QFontDatabase.families())
    for fam in ("Segoe UI Variable Text", "Segoe UI"):
        if fam in families:
            f = QFont(fam)
            f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
            app.setFont(f)
            break
    if ICON.exists():
        app.setWindowIcon(QIcon(str(ICON)))


def _colorref(hex_color: str) -> int:
    c = QColor(hex_color)
    return c.red() | (c.green() << 8) | (c.blue() << 16)


def style_window(w, t: dict):
    """Dark title bar plus caption and border colors that match the theme (Windows 11)."""
    if not IS_WIN:
        return
    try:
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        hwnd = wintypes.HWND(int(w.winId()))
        for attr, value in ((DWMWA_USE_IMMERSIVE_DARK_MODE, 1),
                            (DWMWA_CAPTION_COLOR, _colorref(t["bg"])),
                            (DWMWA_TEXT_COLOR, _colorref(t["text"])),
                            (DWMWA_BORDER_COLOR, _colorref(t["brand"]))):
            v = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))   # older Windows: ignored
    except (OSError, AttributeError):
        pass


class _WindowStyler(QObject):
    """Styles each top-level window (dialogs, message boxes) the first time it is shown."""

    def __init__(self, t: dict):
        super().__init__()
        self.t = t

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Show and obj.isWidgetType() and obj.isWindow():
            flags = obj.windowType()
            if flags in (Qt.WindowType.Dialog, Qt.WindowType.Window, Qt.WindowType.Tool) \
                    and not obj.windowFlags() & Qt.WindowType.FramelessWindowHint:
                style_window(obj, self.t)
        return False


_styler: _WindowStyler | None = None


def style_all_windows(app: QApplication, t: dict):
    global _styler
    if not IS_WIN:
        return
    if _styler is None:
        _styler = _WindowStyler(t)
        app.installEventFilter(_styler)
    _styler.t = t


def glyph_icon(glyph: str, normal: str, disabled: str | None = None, on: str | None = None, size: int = 18,
               active: str | None = None) -> QIcon:
    """An icon drawn from a Segoe Fluent Icons glyph. `on` colors the checked state, `active` the hovered one."""
    families = QFontDatabase.families()
    fam = "Segoe Fluent Icons" if "Segoe Fluent Icons" in families else "Segoe MDL2 Assets"
    icon = QIcon()
    dpr = 2.0
    states = [(QIcon.Mode.Normal, QIcon.State.Off, normal)]
    if disabled:
        states.append((QIcon.Mode.Disabled, QIcon.State.Off, disabled))
    if active:
        states.append((QIcon.Mode.Active, QIcon.State.Off, active))
    if on:
        states += [(QIcon.Mode.Normal, QIcon.State.On, on), (QIcon.Mode.Active, QIcon.State.On, on)]
    for mode, state, color in states:
        pm = QPixmap(int(size * dpr), int(size * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        f = QFont(fam)
        f.setPixelSize(size - 2)
        p.setFont(f)
        p.setPen(QColor(color))
        p.drawText(QRectF(0, 0, size, size), int(Qt.AlignmentFlag.AlignCenter), glyph)
        p.end()
        icon.addPixmap(pm, mode, state)
    return icon


def apply_icons(win, t: dict):
    """Toolbar icons (new/open/save/compile/run/stop) drawn in the theme's colors."""
    for key, name in (("new", "a_new"), ("open", "a_open"), ("save", "a_save"), ("compile", "a_compile"),
                      ("run", "a_run"), ("stop", "a_stop")):
        act = getattr(win, name, None)
        if act is None:
            continue
        normal = {"run": t["accent_text"], "stop": t["error"]}.get(key, t["text"])
        act.setIcon(glyph_icon(GLYPHS[key], normal, t["muted"], size=16))
    tb = getattr(win, "main_toolbar", None)
    if tb is not None:
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        for btn in tb.findChildren(QToolButton):
            btn.setAutoRaise(False)
