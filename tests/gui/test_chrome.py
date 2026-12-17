"""Window chrome: custom title bar, icon rail, one side panel at a time, the single theme (no daemon, no devices)."""
import ctypes
import sys
from ctypes import wintypes

import pytest

from tests.gui.test_session_guide import APP, FakeClient  # noqa: F401  (sets up the offscreen app)
from PySide6.QtCore import QByteArray, QPoint, QSettings  # noqa: E402
from PySide6.QtGui import QCursor  # noqa: E402

from gpcwindows.gui import theme as TH  # noqa: E402
from gpcwindows.gui import titlebar as TB  # noqa: E402
from gpcwindows.gui.app import MainWindow  # noqa: E402


@pytest.fixture
def win(tmp_path):
    w = MainWindow(settings=QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), client=FakeClient())
    w.resize(1200, 800)
    w.show()
    APP.processEvents()
    yield w
    w._closing = True
    w.close()
    w.editor.release_web()


def test_menus_live_in_the_title_bar(win):
    titles = [a.text().replace("&", "") for a in win.titlebar.menubar.actions()]
    assert titles == ["File", "Edit", "Script", "Controller", "View", "Help"]
    assert win.menuWidget() is win.titlebar
    assert any(row[1] == "Run" for row in win.shortcut_table())


def test_title_follows_the_window_title(win):
    win.setWindowTitle("x.gpc — GPCWindows")
    assert win.titlebar.title.text() == "x.gpc — GPCWindows"


def test_rail_shows_one_side_panel_at_a_time(win):
    acts = {a.text(): a for a, _ in win.rail.items}
    assert not win.d_visual.isHidden() and acts["Controller"].isChecked()
    acts["Devices"].trigger()
    assert not win.d_devices.isHidden() and win.d_visual.isHidden()
    assert acts["Devices"].isChecked() and not acts["Controller"].isChecked()
    acts["Devices"].trigger()                       # clicking the open panel collapses it
    assert all(d.isHidden() for d in win.side_docks)
    win.toggle_panel(win.d_monitor)                 # the View menu keys follow the same rule
    assert [d for d in win.side_docks if not d.isHidden()] == [win.d_monitor]
    assert acts["Monitor"].isChecked()


def test_bottom_panels_are_not_side_panels(win):
    win.toggle_panel(win.d_log)
    assert not win.d_log.isHidden() and not win.d_visual.isHidden()


def test_one_theme_everywhere():
    t = TH.resolve("light")                         # old setting values are ignored
    assert t["brand"] == "#56040a" and t["name"] == "dark"
    m = TH.monaco_theme(t)
    assert m["base"] == "vs-dark" and m["colors"]["editor.background"] == t["ed_bg"]
    assert "#56040a" in TH.stylesheet(t)


def _msg(message, wparam=0, lparam=0):
    m = wintypes.MSG()
    m.message, m.wParam, m.lParam = message, wparam, lparam
    return m


def _native(win, m):
    return TB.native_event(win, win.titlebar, QByteArray(b"windows_generic_MSG"), ctypes.addressof(m))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows hit-testing")
def test_hit_testing(win, monkeypatch):
    bar = win.titlebar
    at = lambda p: monkeypatch.setattr(QCursor, "pos", staticmethod(lambda: win.mapToGlobal(p)))   # noqa: E731
    at(QPoint((bar.menubar.geometry().right() + bar.btn_min.x()) // 2, 20))   # empty title bar: drag the window
    assert _native(win, _msg(TB.WM_NCHITTEST)) == (True, TB.HTCAPTION)
    at(bar.btn_max.geometry().center())             # maximize button: Snap Layouts
    assert _native(win, _msg(TB.WM_NCHITTEST)) == (True, TB.HTMAXBUTTON)
    at(bar.menubar.actionGeometry(bar.menubar.actions()[0]).center() + bar.menubar.pos())
    assert _native(win, _msg(TB.WM_NCHITTEST)) is None      # a menu: Qt handles the click
    at(QPoint(2, win.height() // 2))                # left edge: resize
    assert _native(win, _msg(TB.WM_NCHITTEST)) == (True, TB.HTLEFT)
    at(QPoint(win.width() // 2, win.height() // 2))   # editor: client
    assert _native(win, _msg(TB.WM_NCHITTEST)) is None
    assert _native(win, _msg(TB.WM_NCCALCSIZE)) == (True, 0)
    assert _native(win, _msg(0x0100, 9)) is None    # WM_KEYDOWN Tab: wParam 9 must not look like HTMAXBUTTON
