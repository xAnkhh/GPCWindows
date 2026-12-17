"""Custom title bar: app icon, the menus, the window title and the caption buttons, drawn in the app theme.

On Windows the window stays a normal resizable window underneath (WS_CAPTION | WS_THICKFRAME on a
frameless Qt window), so Aero snap, Snap Layouts on the maximize button, the minimize/maximize animations,
the system menu (Alt+Space) and the DWM shadow and rounded corners keep working. We only hand the whole
window to the client area (WM_NCCALCSIZE) and answer hit-testing ourselves (WM_NCHITTEST).
Elsewhere the native title bar stays and this bar only holds the menus.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QCursor, QIcon
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenuBar, QSizePolicy, QToolButton, QWidget

from . import winstyle

IS_WIN = sys.platform == "win32"
HEIGHT = 34
EDGE = 6                    # resize border inside the window, logical px

WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_NCMOUSEMOVE = 0x00A0
WM_NCLBUTTONDOWN = 0x00A1
WM_NCLBUTTONUP = 0x00A2
WM_NCLBUTTONDBLCLK = 0x00A3
HTCAPTION, HTMAXBUTTON = 2, 9
HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT, HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT = 10, 11, 12, 13, 14, 15, 16, 17
GWL_STYLE = -16
WS_FRAME = 0x00C00000 | 0x00040000 | 0x00080000 | 0x00020000 | 0x00010000   # CAPTION THICKFRAME SYSMENU MIN MAX
SM_CXSIZEFRAME, SM_CYSIZEFRAME, SM_CXPADDEDBORDER = 32, 33, 92
SWP_FLAGS = 0x0020 | 0x0002 | 0x0001 | 0x0004 | 0x0010   # FRAMECHANGED NOMOVE NOSIZE NOZORDER NOACTIVATE


class _MARGINS(ctypes.Structure):
    _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int), ("top", ctypes.c_int), ("bottom", ctypes.c_int)]


class _NCCALCSIZE_PARAMS(ctypes.Structure):
    _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]


class TitleBar(QWidget):
    def __init__(self, win, t: dict):
        super().__init__(win)
        self.win = win
        self.setObjectName("titlebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(HEIGHT)
        self.custom = IS_WIN                       # we draw the caption buttons and handle hit-testing

        self.logo = QLabel()
        self.logo.setFixedSize(40, HEIGHT)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo.setPixmap(win.windowIcon().pixmap(18, 18) if not win.windowIcon().isNull()
                            else QIcon(str(winstyle.ICON)).pixmap(18, 18))
        self.menubar = QMenuBar(self)
        self.menubar.setNativeMenuBar(False)
        self.menubar.setFixedHeight(28)
        self.menubar.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)   # empty bar = drag area
        self.title = QLabel(self)                  # centered over the whole bar, see resizeEvent
        self.title.setObjectName("wintitle")
        self.title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.logo)
        lay.addWidget(self.menubar, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addStretch(1)
        self.btn_min = self._button("winmin", lambda: win.showMinimized())
        self.btn_max = self._button("winmax", self.toggle_max)
        self.btn_close = self._button("winclose", win.close)
        for b in (self.btn_min, self.btn_max, self.btn_close):
            b.setVisible(self.custom)
            lay.addWidget(b)

        self._hot_timer = QTimer(self)             # the maximize button gets no Qt mouse events (Snap Layouts)
        self._hot_timer.setInterval(50)
        self._hot_timer.timeout.connect(self._check_hot)
        win.windowTitleChanged.connect(self._set_title)
        self._set_title(win.windowTitle())
        self.set_theme(t)

    def _button(self, name, slot):
        b = QToolButton(self)
        b.setObjectName(name)
        b.setFixedSize(46, HEIGHT)
        b.setIconSize(QSize(10, 10))
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(slot)
        return b

    def set_theme(self, t: dict):
        self.t = t
        g = winstyle.GLYPHS
        self.btn_min.setIcon(winstyle.glyph_icon(g["minimize"], t["text"], size=12))
        self.btn_close.setIcon(winstyle.glyph_icon(g["close"], t["text"], size=12, active="#ffffff"))
        self.sync_state()

    def sync_state(self):
        g = winstyle.GLYPHS
        maxed = self.win.isMaximized()
        self.btn_max.setIcon(winstyle.glyph_icon(g["restore" if maxed else "maximize"], self.t["text"], size=12))
        self.btn_max.setToolTip("Restore down" if maxed else "Maximize")
        self.btn_min.setToolTip("Minimize")
        self.btn_close.setToolTip("Close")

    def toggle_max(self):
        self.win.showNormal() if self.win.isMaximized() else self.win.showMaximized()

    def _set_title(self, text):
        self.title.setText(text)
        self._place_title()

    def _place_title(self):
        w = self.title.fontMetrics().horizontalAdvance(self.title.text()) + 24
        left = self.menubar.geometry().right() + 12
        right = (self.btn_min.geometry().left() if self.custom else self.width()) - 12
        x = max(left, (self.width() - w) // 2)
        self.title.setGeometry(x, 0, max(0, min(w, right - x)), HEIGHT)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_title()

    def showEvent(self, e):
        super().showEvent(e)
        self._place_title()

    def mouseDoubleClickEvent(self, e):              # non-Windows fallback; Windows handles HTCAPTION itself
        if not self.custom and e.button() == Qt.MouseButton.LeftButton:
            self.toggle_max()

    # --- Snap Layouts hover on the maximize button ------------------------------------------------

    def set_hot(self, on: bool):
        if self.btn_max.property("hot") == on:
            return
        self.btn_max.setProperty("hot", on)
        self.btn_max.style().unpolish(self.btn_max)
        self.btn_max.style().polish(self.btn_max)
        if on:
            self._hot_timer.start()
        else:
            self._hot_timer.stop()
            self.btn_max.setDown(False)

    def _check_hot(self):
        r = self.btn_max.rect().translated(self.btn_max.mapToGlobal(self.btn_max.rect().topLeft()))
        if not r.contains(QCursor.pos()):
            self.set_hot(False)

    def hit(self, local) -> int | None:
        """Hit-test code for a point in this bar, or None when it belongs to a widget (menus, buttons)."""
        if not self.rect().contains(local):
            return None
        if self.btn_max.isVisible() and self.btn_max.geometry().contains(local):
            self.set_hot(True)
            return HTMAXBUTTON
        self.set_hot(False)
        child = self.childAt(local)
        if child is None or child in (self.logo, self.title):
            return HTCAPTION
        if child is self.menubar:
            p = self.menubar.mapFrom(self, local)
            if not any(self.menubar.actionGeometry(a).contains(p) for a in self.menubar.actions()):
                return HTCAPTION
        return None


# --- native window handling (Windows) ------------------------------------------------------------

def make_frameless(win):
    """Before the first show: Qt draws no frame; restyle() gives the real window its frame styles back."""
    if IS_WIN:
        win.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)


def restyle(win):
    """Caption + thick frame styles on the frameless window, and a DWM frame for the shadow (each show)."""
    if not IS_WIN:
        return
    try:
        user32 = ctypes.windll.user32
        hwnd = wintypes.HWND(int(win.winId()))
        get = user32.GetWindowLongPtrW
        get.restype = ctypes.c_ssize_t
        get.argtypes = [wintypes.HWND, ctypes.c_int]
        put = user32.SetWindowLongPtrW
        put.restype = ctypes.c_ssize_t
        put.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        style = get(hwnd, GWL_STYLE)
        if style & WS_FRAME != WS_FRAME:
            put(hwnd, GWL_STYLE, style | WS_FRAME)
            user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_FLAGS)
        m = _MARGINS(0, 0, 1, 0)
        ctypes.windll.dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(m))
    except (OSError, AttributeError):
        pass


def _frame(hwnd) -> tuple[int, int]:
    """Resize-frame thickness in physical px for this window's monitor DPI."""
    user32 = ctypes.windll.user32
    try:
        dpi = user32.GetDpiForWindow(hwnd)
        m = lambda i: user32.GetSystemMetricsForDpi(i, dpi)   # noqa: E731
    except AttributeError:
        m = user32.GetSystemMetrics
    pad = m(SM_CXPADDEDBORDER)
    return m(SM_CXSIZEFRAME) + pad, m(SM_CYSIZEFRAME) + pad


def native_event(win, bar: TitleBar, event_type, message):
    """MainWindow.nativeEvent body. Returns (handled, result) or None to let Qt carry on."""
    if not IS_WIN or bytes(event_type) != b"windows_generic_MSG":
        return None
    msg = wintypes.MSG.from_address(int(message))
    m = msg.message
    if m == WM_NCCALCSIZE:
        if msg.wParam and ctypes.windll.user32.IsZoomed(msg.hWnd):
            # a maximized window hangs its frame off the screen edges; keep the content on screen
            fx, fy = _frame(msg.hWnd)
            r = _NCCALCSIZE_PARAMS.from_address(msg.lParam).rgrc[0]
            r.left += fx
            r.top += fy
            r.right -= fx
            r.bottom -= fy
        return True, 0                                  # no non-client area: the client is the whole window
    if m == WM_NCHITTEST:
        pos = win.mapFromGlobal(QCursor.pos())
        x, y, w, h = pos.x(), pos.y(), win.width(), win.height()
        if not (win.isMaximized() or win.isFullScreen()):
            left, right, top, bottom = x < EDGE, x >= w - EDGE, y < EDGE, y >= h - EDGE
            for hit, code in (((top and left), HTTOPLEFT), ((top and right), HTTOPRIGHT),
                              ((bottom and left), HTBOTTOMLEFT), ((bottom and right), HTBOTTOMRIGHT),
                              (left, HTLEFT), (right, HTRIGHT), (top, HTTOP), (bottom, HTBOTTOM)):
                if hit:
                    bar.set_hot(False)
                    return True, code
        code = bar.hit(bar.mapFrom(win, pos)) if bar.isVisible() else None
        if code is None:
            bar.set_hot(False)
            return None
        return True, code
    if msg.wParam == HTMAXBUTTON:
        if m in (WM_NCLBUTTONDOWN, WM_NCLBUTTONDBLCLK):
            bar.btn_max.setDown(True)
            return True, 0
        if m == WM_NCLBUTTONUP:
            bar.btn_max.setDown(False)
            bar.toggle_max()
            return True, 0
    elif m == WM_NCMOUSEMOVE:
        bar.set_hot(False)
    return None
