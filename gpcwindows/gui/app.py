"""GPCWindows main window (directions Phase 8)."""
from __future__ import annotations

import os

from PySide6.QtCore import QEvent, QObject, QRunnable, QSettings, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (QApplication, QDockWidget, QTabWidget, QWidget, QLabel, QMainWindow, QMessageBox, QPushButton, QToolButton,
                               QFileDialog)

from . import globalkeys as GK
from . import langservice as LS
from . import theme as TH
from . import titlebar as TB
from . import winstyle
from .client import DaemonClient
from .dialogs import ConvertDialog, IdentifierPicker, InsertFunctionDialog, SettingsDialog, ShortcutsDialog
from .editor import EditorWidget, setting_int
from .padview import STYLES
from .sidebar import PanelHeader, Rail
from .startup import StartupGuide
from .panels import (OUTPUTS, DevicesPanel, LogPanel, MonitorPanel, ProblemsPanel, QuickRefPanel, RecorderPanel,
                     VisualizerPanel, family_for)
from ..gpc import compile_source

STATUS_POLL_MS = 1000
DEVICES_POLL_MS = 2000
LAYOUT_VERSION = 2                       # saved dock layout format; 2 = icon rail + one side panel at a time
RECORD_RATE_HZ = 120
OUTPUT_NAMES = {"xbox360": "Xbox 360", "ds4": "DualShock 4", "dualsense": "DualSense"}


class _AppKeys(QObject):
    """Keeps the window's shortcuts from being claimed by the editor page.

    Chromium answers ShortcutOverride for its editing keys (Ctrl+B is "bold"), so the QAction never
    fires and the page handles the key late. Leaving ShortcutOverride unaccepted for our own key
    sequences, when it's aimed inside the editor view, lets Qt's shortcut map take them."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.keys = set()

    def refresh(self):
        self.keys = {k.toCombined() for a in self.win.findChildren(QAction) for s in a.shortcuts()
                     if s.count() == 1 for k in (s[0],)}

    def watch(self, view):
        """Filter the view and every child widget it gets (the render widget can be replaced).
        Only these objects: an application-wide Python filter crashes on WebEngine's own objects."""
        view.installEventFilter(self)
        for w in view.findChildren(QWidget):
            w.installEventFilter(self)

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.Type.ChildAdded and ev.child().isWidgetType():
            ev.child().installEventFilter(self)
        elif t == QEvent.Type.ShortcutOverride and ev.keyCombination().toCombined() in self.keys:
            return True                         # not accepted: the shortcut map handles it
        return False


# standard keys that are unbound on some platforms (offscreen, some desktops)
_FALLBACK_KEYS = {QKeySequence.StandardKey.Quit: ("Ctrl+Q",), QKeySequence.StandardKey.Preferences: ("Ctrl+,",)}


def _modal(dlg):
    """exec() a dialog and free it afterwards (they're parented to the window)."""
    try:
        return dlg.exec()
    finally:
        dlg.deleteLater()


class _TaskSignals(QObject):
    done = Signal(object, object)          # callback, (ok, value or exception)


class _Task(QRunnable):
    """A slow pure-Python job (compile, convert) off the GUI thread; the callback runs back on it."""

    def __init__(self, fn, cb, sig):
        super().__init__()
        self.fn, self.cb, self.sig = fn, cb, sig

    def run(self):
        try:
            out = (True, self.fn())
        except Exception as ex:           # reported by the callback, never lost in the worker
            out = (False, ex)
        self.sig.done.emit(self.cb, out)


class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None, client: DaemonClient | None = None):
        super().__init__()
        self.settings = settings or QSettings()
        self.setWindowTitle("GPCWindows")
        self.resize(1280, 800)
        self.theme = TH.resolve()
        TB.make_frameless(self)
        self.titlebar = TB.TitleBar(self, self.theme)
        self.setMenuWidget(self.titlebar)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)   # no dock/toolbar toggle menu
        STYLES.bind(self.settings)             # pad art colours and per-pad looks (D-055)
        self.status_data: dict = {}
        self.devices: list = []
        self.recording = False
        self._dock_acts: list = []               # (View action, dock) to re-sync after restoreState
        self._closing = False
        self._close_pending = False            # Quit asked, unsaved-changes flow running
        self._busy: set[str] = set()          # compile/convert/run in flight (Gate 8)
        self._gen = 0                          # Run/Replay/Stop presses (last press wins)
        self._queued = None                    # (gen, doc, send): newest run/replay waiting for the one in flight
        self._auto_skip: set[str] = set()      # pads auto-use leaves alone until unplugged (D-044)
        self._family_src = None                # (pad id, family) the name-family combos last followed
        STYLES.changed.connect(self._apply_look)
        self._auto_busy = False                # an auto-use select is in flight
        self._auto_pending = None              # the pad that select is for
        self._auto_failed: set[str] = set()    # auto select failed; retried after an output change or reconnect
        self.tasks = QThreadPool(self)
        self.tasks.setMaxThreadCount(1)
        self._tsig = _TaskSignals()
        self._tsig.done.connect(lambda cb, out: cb(*out))
        self._last_streams = None
        self._autoload = None                  # path of the last-run script reopened at start, to load once
        self._autoload_done = False
        self.guide = None                      # StartupGuide while it is open

        self.client = client or DaemonClient(autostart=self._autostart())
        self.client.setParent(self)
        self.client.connected.connect(self._on_connected)
        self.client.disconnected.connect(self._on_disconnected)
        self.client.event.connect(self._on_event)
        self.client.frame.connect(self._on_frame)
        self.client.log.connect(self.log)

        self.editor = EditorWidget(self.settings)
        self.setCentralWidget(self.editor)
        self.editor.message.connect(self.log)
        self.editor.diagnosticsChanged.connect(self._on_diagnostics)
        self.editor.currentChanged.connect(self._on_current)
        self.editor.documentsChanged.connect(self._update_title)
        self.editor.cursorMoved.connect(lambda l, c: self.sb_cursor.setText(f"Ln {l}, Col {c}"))
        self.editor.shortcut.connect(self._shortcut)

        self._make_docks()
        self._make_actions()
        self._keys = _AppKeys(self)
        self._keys.refresh()
        self.editor.pageReady.connect(lambda: self.editor.view and self._keys.watch(self.editor.view))
        self._make_status()
        self.apply_theme()

        self.poll = QTimer(self)
        self.poll.setInterval(STATUS_POLL_MS)
        self.poll.timeout.connect(self.refresh_status)
        self.dev_poll = QTimer(self)
        self.dev_poll.setInterval(DEVICES_POLL_MS)
        self.dev_poll.timeout.connect(self.refresh_devices)

        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        state = self.settings.value("window_state")
        if state is not None:
            self.restoreState(state, LAYOUT_VERSION)   # an older layout is ignored once
        for a, dock in self._dock_acts:          # restoreState doesn't fire toggled (Phase 10 GUI #10)
            a.setChecked(not dock.isHidden())
        self.log("info", "GPCWindows started")
        self.gkeys = None
        self.apply_global_keys()

    # --- global keys + recording feedback (D-052) ---------------------------------------------------

    def send_options(self):
        """Held-button behavior on Stop and on a controller/output switch (D-053)."""
        def on(key):
            return str(self.settings.value(key, "keep")) == "release"
        self.client.request("options", None, stop_release_first=on("stop_held"), switch_release_first=on("switch_held"))

    def _global_keys_on(self) -> bool:
        return str(self.settings.value("global_keys", "true")).lower() == "true" and not GK._quiet()

    def apply_global_keys(self):
        """Register or drop the system-wide keys to match the setting."""
        if self._global_keys_on() and self.gkeys is None:
            gk = GK.GlobalKeys(parent=self)
            if gk.start():
                gk.activated.connect(self._on_global_key)
                self.gkeys = gk
                self.log("info", f"global keys (work while a game has focus): {gk.describe()}")
            else:
                self.log("warn", f"global keys not available: {gk.error}")
        elif not self._global_keys_on() and self.gkeys is not None:
            self.gkeys.stop()
            self.gkeys = None

    def _on_global_key(self, aid):
        {"record": self.toggle_recording,
         "replay": lambda: self._recorder_button(self.recorder.play),
         "clear": lambda: self._recorder_button(self.recorder.clr),
         "run": self.run, "stop": self.stop}.get(aid, lambda: None)()

    def _recording_feedback(self, on):
        mode = str(self.settings.value("rec_feedback", "both"))
        if mode in ("both", "sound"):
            GK.play(GK.START_SOUND if on else GK.STOP_SOUND)
        if mode in ("both", "popup"):
            GK.notify("Recording started" if on else "Recording stopped",
                      "" if on else f"{len(self.recorder.rec.trimmed())} steps recorded")

    def _autostart(self) -> bool:
        return str(self.settings.value("autostart", "true")).lower() == "true"

    def _auto_use_on(self) -> bool:
        return str(self.settings.value("auto_use", "true")).lower() == "true"

    # --- layout ------------------------------------------------------------------------

    def _dock(self, title, widget, area, name):
        d = QDockWidget(title, self)
        d.setObjectName(name)
        d.setWidget(widget)
        d.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable)
        # side panels get a header strip; the bottom panels are named by their tabs
        side = area != Qt.DockWidgetArea.BottomDockWidgetArea
        d.setTitleBarWidget(PanelHeader(d) if side else QWidget())
        if side and widget.layout() is not None:
            widget.layout().setContentsMargins(10, 8, 10, 10)      # breathing room under the header
        self.addDockWidget(area, d)
        d.visibilityChanged.connect(lambda _: QTimer.singleShot(0, self, self.update_streams))   # dies with the window
        return d

    def _make_docks(self):
        B, L = Qt.DockWidgetArea.BottomDockWidgetArea, Qt.DockWidgetArea.LeftDockWidgetArea
        self.problems = ProblemsPanel()
        self.problems.jump.connect(lambda uri, l, c: self.editor.reveal(l, c, uri))
        self.logp = LogPanel()
        self.visual = VisualizerPanel(self.theme)
        self.monitor = MonitorPanel(self.theme)
        self.devpanel = DevicesPanel(self.theme)
        self.devpanel.set_output_pref(self.settings.value("output", "xbox360"))
        self.devpanel.select.connect(self.select_controller)
        self.devpanel.release.connect(self.release_controller)
        self.devpanel.output.connect(self.set_output)
        self.devpanel.refresh.connect(self.refresh_devices)
        self.recorder = RecorderPanel()
        self.recorder.recording.connect(self._on_recording)
        self.recorder.insert.connect(lambda text: self.editor.insert(text))
        self.recorder.replay.connect(self.replay)
        self.quickref = QuickRefPanel()
        self.quickref.insert.connect(lambda text: self.editor.insert(text))
        self.picker = IdentifierPicker(self.theme)
        self.picker.insert.connect(lambda text: self.editor.insert(text))

        self.d_problems = self._dock("Problems", self.problems, B, "problems")
        self.d_log = self._dock("Log", self.logp, B, "log")
        self.tabifyDockWidget(self.d_problems, self.d_log)
        self.d_problems.raise_()
        # side panels: one at a time next to the icon rail
        self.d_visual = self._dock("Controller", self.visual, L, "visualizer")
        self.d_devices = self._dock("Devices", self.devpanel, L, "devices")
        self.d_monitor = self._dock("Monitor", self.monitor, L, "monitor")
        self.d_recorder = self._dock("Recorder", self.recorder, L, "recorder")
        self.d_quickref = self._dock("Quick reference", self.quickref, L, "quickref")
        self.d_picker = self._dock("Identifier picker", self.picker, L, "picker")
        self.side_docks = [self.d_visual, self.d_devices, self.d_monitor, self.d_recorder, self.d_quickref, self.d_picker]
        for d in self.side_docks:
            d.toggleViewAction().toggled.connect(lambda on, d=d: on and self._only_side(d))
            if d is not self.d_visual:
                d.hide()
        self.resizeDocks([self.d_visual], [460], Qt.Orientation.Horizontal)
        self.resizeDocks([self.d_problems], [170], Qt.Orientation.Vertical)
        self.setTabPosition(Qt.DockWidgetArea.BottomDockWidgetArea, QTabWidget.TabPosition.North)

    def _only_side(self, dock):
        """Showing a side panel hides the other side panels (the rail shows one at a time)."""
        for d in self.side_docks:
            if d is not dock and not d.isHidden():
                d.hide()

    def _rail_pick(self, dock):
        if dock.isHidden():
            dock.show()
            dock.raise_()
        else:
            dock.hide()

    def _act(self, menu, text, slot, shortcut=None, tip=None, repeat=False):
        a = QAction(text, self)
        a.setAutoRepeat(repeat)                 # one press = one action (a held F10 must not re-record)
        if isinstance(shortcut, QKeySequence.StandardKey):
            # every platform binding (Close is Ctrl+F4 *and* Ctrl+W); some platforms have none, then the fallback
            keys = QKeySequence.keyBindings(shortcut) or [QKeySequence(k) for k in _FALLBACK_KEYS.get(shortcut, ())]
            a.setShortcuts(keys)
        elif isinstance(shortcut, (list, tuple)):
            a.setShortcuts([QKeySequence(k) for k in shortcut])
        elif shortcut:
            a.setShortcut(QKeySequence(shortcut))
        if tip:
            a.setStatusTip(tip)
        keys = a.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
        a.setToolTip(f"{tip or text.rstrip('…')} ({keys})" if keys else (tip or text.rstrip("…")))
        a.triggered.connect(slot)
        menu.addAction(a)
        return a

    def _dock_act(self, menu, dock, key):
        """Show + focus a panel; the same key hides it again when it already has focus."""
        a = self._act(menu, dock.windowTitle(), lambda: self.toggle_panel(dock), key)
        a.setCheckable(True)
        a.setChecked(not dock.isHidden())
        dock.toggleViewAction().toggled.connect(a.setChecked)
        a.triggered.connect(lambda: a.setChecked(not dock.isHidden()))
        self._dock_acts.append((a, dock))
        return a

    def _choice(self, menu, items, slot):
        """Radio actions [(text, key, value)]; returns {value: action}."""
        g = QActionGroup(self)
        out = {}
        for text, key, value in items:
            a = self._act(menu, text, lambda _=False, v=value: slot(v), key)
            a.setCheckable(True)
            g.addAction(a)
            out[value] = a
        return out

    # Keys were checked against Monaco's own bindings (Ctrl+F/H/. stay Monaco's meaning: the actions call them).
    # Help → Keyboard shortcuts lists everything; tests/gui/test_shortcuts.py fires each one in both focus modes.
    def _make_actions(self):
        mb = self.titlebar.menubar
        f = mb.addMenu("&File")
        self.a_new = self._act(f, "New", lambda: self.editor.new_document(), QKeySequence.StandardKey.New)
        self.a_open = self._act(f, "Open…", self.open_dialog, QKeySequence.StandardKey.Open)
        self.recent_menu = f.addMenu("Open recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        self._act(f, "Open recent…", lambda: self._popup(self.recent_menu), "Ctrl+R", "Pick a recent file")
        f.addSeparator()
        self.a_save = self._act(f, "Save", lambda: self.editor.save(), QKeySequence.StandardKey.Save)
        self._act(f, "Save as…", lambda: self.editor.save(save_as=True), QKeySequence.StandardKey.SaveAs)
        self._act(f, "Save all", lambda: self.editor.save_all(), "Ctrl+Alt+S")
        f.addSeparator()
        self._act(f, "Next tab", lambda: self.editor.cycle_tab(1), "Ctrl+Tab", repeat=True)
        self._act(f, "Previous tab", lambda: self.editor.cycle_tab(-1), "Ctrl+Shift+Tab", repeat=True)
        self._act(f, "Close tab", lambda: self.editor.tabs.count() and self.editor.close_tab(self.editor.tabs.currentIndex()),
                  QKeySequence.StandardKey.Close)
        f.addSeparator()
        self._act(f, "Quit", self.close, QKeySequence.StandardKey.Quit)

        e = mb.addMenu("&Edit")
        self._act(e, "Find", lambda: self.editor.action("actions.find"), "Ctrl+F")
        self._act(e, "Replace", lambda: self.editor.action("editor.action.startFindReplaceAction"), "Ctrl+H")
        self._act(e, "Quick fix (number ⇄ name)", lambda: self.editor.action("editor.action.quickFix"), "Ctrl+.")
        self._act(e, "Focus editor", self.editor.focus_editor, "Ctrl+0")
        e.addSeparator()
        self._act(e, "Insert function…", self.insert_function, "Ctrl+Shift+I")
        self.snippet_menu = e.addMenu("Insert snippet")
        for n, (label, doc, body) in enumerate(LS.SNIPPETS, 1):
            a = self._act(self.snippet_menu, label, lambda _=False, b=body: self.editor.insert(b, snippet=True),
                          f"Alt+{n}" if n <= 9 else None, doc)
        self._act(e, "Insert snippet…", lambda: self._popup(self.snippet_menu), "Ctrl+J", "Pick a snippet")
        self._act(e, "Convert identifiers…", self.convert_identifiers, "Ctrl+Shift+C")

        s = mb.addMenu("&Script")
        self.a_compile = self._act(s, "Compile", self.compile, ["Ctrl+B", "Ctrl+Return"], "Check the script for errors")
        self.a_run = self._act(s, "Run", self.run, "F5", "Compile and load into the engine now")
        self.a_stop = self._act(s, "Stop", self.stop, "Shift+F5", "Stop the script; the pad goes back to passthrough")
        s.addSeparator()
        self._act(s, "Toggle 16/32-bit mode", self.toggle_bits, "Ctrl+Shift+B")
        self.a_load_last = self._act(s, "Load last script at start", self._toggle_load_last, None,
                                     "When GPCWindows opens, reopen the script you ran last and load it")
        self.a_load_last.setCheckable(True)
        self.a_load_last.setChecked(self._load_last_on())

        c = mb.addMenu("&Controller")
        self._act(c, "Use selected controller", self.use_controller, "F9", "Grab the controller selected in Devices")
        self._act(c, "Release controller", self.release_controller, "Shift+F9")
        self._act(c, "Refresh controllers", self.refresh_devices, "Ctrl+F9")
        om = c.addMenu("Virtual output")
        self.a_outputs = self._choice(om, [(label, f"Ctrl+Alt+{n}", k) for n, (k, label) in enumerate(OUTPUTS, 1)],
                                      self.choose_output)
        self._check_output(self.settings.value("output", "xbox360"))
        c.addSeparator()
        self._act(c, "Start/stop recording", self.toggle_recording, "F10")
        self._act(c, "Replay recording", lambda: self._recorder_button(self.recorder.play), "Ctrl+F10")
        self._act(c, "Insert recording into editor", lambda: self._recorder_button(self.recorder.ins), "Ctrl+Shift+F10")
        self._act(c, "Clear recording", lambda: self._recorder_button(self.recorder.clr), "Shift+F10")

        v = mb.addMenu("&View")
        view_keys = ((self.d_visual, "Ctrl+Shift+V"), (self.d_monitor, "Ctrl+Shift+M"), (self.d_devices, "Ctrl+Shift+D"),
                     (self.d_recorder, "Ctrl+Shift+E"), (self.d_problems, "Ctrl+Shift+P"), (self.d_log, "Ctrl+Shift+J"),
                     (self.d_quickref, "Ctrl+Shift+Q"), (self.d_picker, "Ctrl+Shift+Y"))
        for d, key in view_keys:
            self._dock_act(v, d, key)
        vm = v.addMenu("Controller view shows")
        self.a_vis = self._choice(vm, [("Input", "Ctrl+Alt+I", 0), ("Output", "Ctrl+Alt+O", 1),
                                       ("Input and output", "Ctrl+Alt+B", 2)], self.visual.mode.setCurrentIndex)
        self.a_vis[self.visual.mode.currentIndex()].setChecked(True)
        self.visual.mode.currentIndexChanged.connect(lambda k: self.a_vis[k].setChecked(True))
        v.addSeparator()
        self.a_settings = self._act(v, "Settings…", self.open_settings, QKeySequence.StandardKey.Preferences)

        h = mb.addMenu("&Help")
        self._act(h, "Keyboard shortcuts", self.show_shortcuts, "Ctrl+Shift+H")
        self._act(h, "Startup guide", self.show_guide, None, "Walk through connecting your controller")
        self._act(h, "About GPCWindows", self.about, "Shift+F1")

        tb = self.addToolBar("Main")
        tb.setObjectName("toolbar")
        self.main_toolbar = tb
        tb.setMovable(False)
        for a in (self.a_new, self.a_open, self.a_save):
            tb.addAction(a)
        tb.addSeparator()
        for a in (self.a_compile, self.a_run, self.a_stop):
            tb.addAction(a)
        run_btn = tb.widgetForAction(self.a_run)
        if run_btn is not None:
            run_btn.setObjectName("primary")

        self.rail = Rail(self)
        self.addToolBar(Qt.ToolBarArea.LeftToolBarArea, self.rail)
        keys = dict(view_keys)
        for d, glyph in ((self.d_visual, "controller"), (self.d_devices, "devices"), (self.d_monitor, "monitor"),
                         (self.d_recorder, "recorder"), (self.d_quickref, "quickref"), (self.d_picker, "picker")):
            self.rail.add_panel(d, glyph, self._rail_pick, keys[d])
        self.rail.add_bottom("Settings", "settings", self.open_settings,
                             self.a_settings.shortcut().toString(QKeySequence.SequenceFormat.NativeText))

    def _popup(self, menu):
        """Open a menu from the keyboard, at the text cursor area of the editor."""
        r = self.editor.geometry()
        menu.popup(self.editor.mapToGlobal(r.center() - r.topLeft()))

    def toggle_panel(self, dock):
        w = QApplication.focusWidget()
        if not dock.isHidden() and w is not None and dock.isAncestorOf(w):
            dock.hide()
            self.editor.focus_editor()
            return
        dock.show()
        dock.raise_()
        panel = dock.widget()
        target = next((c for c in panel.findChildren(QWidget)
                       if c.isEnabled() and c.focusPolicy() & Qt.FocusPolicy.TabFocus), panel)
        target.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def show_shortcuts(self):
        _modal(ShortcutsDialog(self.shortcut_table(), self))

    def shortcut_table(self) -> list:
        """[(menu path, action, keys)] for every menu action with a key, in menu order."""
        rows = []

        def walk(menu, path):
            for a in menu.actions():
                if a.menu():
                    walk(a.menu(), path + [a.menu().title().replace("&", "")])
                elif not a.isSeparator() and a.shortcuts():
                    keys = ", ".join(k.toString(QKeySequence.SequenceFormat.NativeText) for k in a.shortcuts())
                    rows.append((" › ".join(path), a.text().replace("&", ""), keys))
        for a in self.titlebar.menubar.actions():
            if a.menu():
                walk(a.menu(), [a.menu().title().replace("&", "")])
        return rows

    def use_controller(self):
        if self.devpanel.selected() is None:
            self.log("warn", "no controller to use: plug one in (Devices panel)")
            return
        self.devpanel.use.click()

    def choose_output(self, kind):
        self.devpanel.set_output_pref(kind)
        self.set_output(kind)

    def _check_output(self, kind):
        self.visual.set_output(kind)
        a = self.a_outputs.get(kind)
        if a is not None:
            a.setChecked(True)

    def toggle_recording(self):
        self.d_recorder.show()
        self.d_recorder.raise_()
        self.recorder.btn.click()

    def _recorder_button(self, btn):
        if btn.isEnabled():
            btn.click()

    def _make_status(self):
        sb = self.statusBar()
        self.sb_engine = QLabel("service: starting…")
        self.sb_script = QLabel("script: —")
        self.sb_pad = QLabel("controller: —")
        self.sb_output = QLabel("output: —")
        self.sb_p99 = QLabel("VM p99: —")
        self.sb_mode = QLabel("offline")
        self.sb_problems = QLabel("")
        self.sb_cursor = QLabel("")
        self.sb_bits = QToolButton()
        self.sb_bits.setAutoRaise(True)
        self.sb_bits.clicked.connect(self.toggle_bits)
        self.sb_bits.setToolTip("GPC version mode (click to switch)")
        self.sb_connect = QPushButton("Connect")
        self.sb_connect.setVisible(False)
        self.sb_connect.clicked.connect(lambda: self.client.connect_now(spawn=True))
        for w in (self.sb_engine, self.sb_connect, self.sb_script, self.sb_pad, self.sb_output, self.sb_p99,
                  self.sb_mode):
            sb.addWidget(w)
        for w in (self.sb_problems, self.sb_cursor, self.sb_bits):
            sb.addPermanentWidget(w)
        self._show_bits()

    # --- theme ---------------------------------------------------------------------------

    def apply_theme(self):
        self.theme = TH.resolve()
        app = QApplication.instance()
        app.setPalette(TH.palette(self.theme))
        app.setStyleSheet(TH.stylesheet(self.theme))
        winstyle.style_all_windows(app, self.theme)
        self.titlebar.set_theme(self.theme)
        self.rail.set_theme(self.theme)
        for d in self.side_docks:
            d.titleBarWidget().set_theme(self.theme)
        self.editor.set_theme(self.theme)
        self.visual.set_theme(self.theme)
        self.devpanel.set_theme(self.theme)
        self.monitor.model.theme = self.theme
        self.picker.pad.set_theme(self.theme)
        winstyle.apply_icons(self, self.theme)

    # --- custom title bar (titlebar.py) ---------------------------------------------------------

    def nativeEvent(self, event_type, message):
        r = TB.native_event(self, self.titlebar, event_type, message)
        return r if r is not None else super().nativeEvent(event_type, message)

    def showEvent(self, e):
        super().showEvent(e)
        TB.restyle(self)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.WindowStateChange:
            self.titlebar.sync_state()

    # --- lifecycle ---------------------------------------------------------------------------

    def start(self, files=()):
        for p in files:
            self.editor.open_path(p)
        if not files:
            self._restore_session()
        if not self.editor.docs:
            self.editor.new_document(LS.SNIPPETS[0][2].replace("${1:Script name}", "New script")
                                     .replace("${2:toggle}", "toggle").replace("${4:MyCombo}", "MyCombo")
                                     .replace("$3", "").replace("$0", ""), clean=True)
        if self._autostart():
            self.client.start()
        else:
            self.sb_engine.setText("service: not running")
            self.sb_connect.setVisible(True)
        if self._show_guide_on():
            QTimer.singleShot(0, self, self.show_guide)

    # --- session: the scripts open last time, and the last one run ------------------------------------

    def _load_last_on(self) -> bool:
        return str(self.settings.value("load_last", "true")).lower() == "true"

    def _show_guide_on(self) -> bool:
        return str(self.settings.value("startup_guide", "true")).lower() == "true"

    def _toggle_load_last(self, *_):
        self.settings.setValue("load_last", "true" if self.a_load_last.isChecked() else "false")

    def _restore_session(self):
        """Reopen the scripts that were open last time, where they still exist at the same path, and
        bring forward the script that was run last (it is loaded once the service is up)."""
        def paths(key):
            v = self.settings.value(key, [])
            v = [v] if isinstance(v, str) else list(v or [])
            return [p for p in v if isinstance(p, str) and p and os.path.isfile(p)]
        for p in paths("session_files"):
            self.editor.open_path(p)
        last = (paths("last_loaded") or [None])[0] if self._load_last_on() else None
        focus = last or (paths("session_current") or [None])[0]
        if focus:
            self.editor.open_path(focus)         # opens it if needed, and selects its tab
        self._autoload = last

    def _save_session(self):
        cur = self.editor.current()
        self.settings.setValue("session_files", self.editor.open_paths())
        self.settings.setValue("session_current", cur.path if cur is not None and cur.path else "")

    def _load_last_script(self):
        if self._autoload_done or not self._autoload:
            return
        self._autoload_done = True
        doc = next((d for d in self.editor.docs.values() if d.path == self._autoload), None)
        if doc is None:
            return
        self.editor.tabs.setCurrentIndex(self.editor._index(doc.uri))
        self.log("info", f"loading your last script, {doc.name} (Script → Load last script at start turns this off)")
        self.run()

    # --- startup guide ---------------------------------------------------------------------------------

    def show_guide(self):
        if self.guide is None:
            self.guide = StartupGuide(self, show_at_start=self._show_guide_on())
            self.guide.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self.guide.dont_show.connect(lambda on: self.settings.setValue("startup_guide", "true" if on else "false"))
            self.guide.destroyed.connect(lambda *_: setattr(self, "guide", None))
        self.guide.set_script(os.path.basename(self._autoload) if self._autoload else None)
        self._update_guide()
        self.guide.show()
        self.guide.raise_()
        self.guide.activateWindow()

    def _update_guide(self):
        if self.guide is not None:
            self.guide.update_state(self.client.is_connected, self.status_data, self.devices)

    def closeEvent(self, e):
        if self._closing:
            self._save_session()
            self.settings.setValue("geometry", self.saveGeometry())
            self.settings.setValue("window_state", self.saveState(LAYOUT_VERSION))
            self.client.close(goodbye=True)          # D-026: the daemon stops and the pad returns to default
            if self.gkeys is not None:
                self.gkeys.stop()                    # keys do nothing while GPCWindows is closed
            e.accept()
            return
        e.ignore()
        if self._close_pending:                  # a second Quit while the first one still asks
            return
        self._close_pending = True
        self.editor.sync(self._close_after_sync, lambda: setattr(self, "_close_pending", False))

    def _close_after_sync(self):
        dirty = self.editor.dirty_docs()
        if dirty:
            names = ", ".join(d.name for d in dirty[:5]) + ("…" if len(dirty) > 5 else "")
            b = QMessageBox.question(self, "Unsaved changes", f"Save changes before closing?\n{names}",
                                     QMessageBox.StandardButton.SaveAll | QMessageBox.StandardButton.Discard
                                     | QMessageBox.StandardButton.Cancel)
            if b == QMessageBox.StandardButton.Cancel:
                self._close_pending = False
                return
            if b == QMessageBox.StandardButton.SaveAll:
                self._save_then_close(list(dirty))
                return
        self._closing = True
        self.close()

    def _save_then_close(self, docs):
        if not docs:
            self._closing = True
            self.close()
            return
        doc = docs.pop(0)

        def saved(ok):
            if ok:
                self._save_then_close(docs)
            else:
                self._close_pending = False           # save cancelled or failed: the window stays
        self.editor.save(doc, callback=saved)

    # --- daemon -----------------------------------------------------------------------------------

    def log(self, level, text):
        self.logp.add(level, text)

    def _on_connected(self, hello):
        self._auto_failed.clear()
        self.sb_connect.setVisible(False)
        self.sb_engine.setText("service: connected")
        self.log("info", f"connected to gpcwindowsd (protocol {hello.get('protocol_version')})")
        self.poll.start()
        self.dev_poll.start()
        self.send_options()
        self.refresh_status(first=True)
        self.refresh_devices()
        self._last_streams = None
        self.update_streams()
        self._load_last_script()

    def _on_disconnected(self, why):
        self._auto_busy, self._auto_pending = False, None
        QTimer.singleShot(0, self, self._update_guide)
        self.poll.stop()
        self.dev_poll.stop()
        self.sb_engine.setText("service: disconnected")
        self.sb_mode.setText("offline")
        self.sb_script.setText("script: —")
        self.sb_pad.setText("controller: —")
        self.sb_output.setText("output: —")
        self.sb_p99.setText("VM p99: —")
        self.sb_p99.setToolTip("")
        self.visual.clear_live()
        self.sb_mode.setObjectName("muted")
        self.sb_mode.style().unpolish(self.sb_mode)
        self.sb_mode.style().polish(self.sb_mode)
        self.sb_connect.setVisible(not self._autostart())
        self.recorder.stop_lost("service disconnected")
        if not self._closing:
            self.log("warn", f"daemon connection: {why}")

    def refresh_status(self, first=False):
        def got(r):
            if not r.get("ok"):
                return
            self.status_data = r
            self._follow_family()
            self._update_guide()
            if first and not r.get("active"):
                pref = self.settings.value("output", "xbox360")
                if r.get("output_pref") != pref:
                    self.client.request("output", None, kind=pref)
            self._show_status()
        self.client.request("status", got)

    def _show_status(self):
        r = self.status_data
        eng = r.get("engine")
        self.sb_engine.setText("engine: " + (f"running ({eng.get('sched')})" if eng else "idle"))
        sc = r.get("script")
        self.sb_script.setText(f"script: {sc['name']} [{sc['state']}]" if sc else "script: —")
        active = r.get("active")
        label = next((d.get("label", d["id"]) for d in self.devices if d["id"] == active), active)
        self.sb_pad.setText(f"controller: {label}{' (unplugged)' if r.get('lost') else ''}" if active else "controller: none")
        out = r.get("output") or r.get("output_pref")
        self.sb_output.setText(f"output: {OUTPUT_NAMES.get(out, out or '—')}")
        running = bool(sc and sc["state"] == "running" and active and not r.get("lost"))
        self.sb_mode.setText("script active" if running else ("passthrough" if active else "idle"))
        self.sb_mode.setObjectName("ok" if running else "muted")
        self.sb_mode.style().unpolish(self.sb_mode)
        self.sb_mode.style().polish(self.sb_mode)

    def refresh_devices(self):
        def got(r):
            if r.get("ok"):
                self.devices = r["devices"]
                self.devpanel.set_devices(self.devices)
                self._update_guide()
                self._follow_family()
                self._show_status()
                self._auto_use()
        self.client.request("devices", got)

    def _follow_family(self):
        """Name families follow the pad only when the pad or its family changes (status or device
        poll, whichever sees it first), so a family the user picked in Recorder/Monitor stays until
        a different pad is used (Phase 10 GUI #2)."""
        active = self.status_data.get("active")
        fam = next((d.get("family") for d in self.devices if d["id"] == active), None)
        if fam and (active, fam) != self._family_src:
            self._family_src = (active, fam)
            f = family_for(fam)
            self._apply_look()
            self.monitor.set_family(f)
            self.recorder.set_family(f)

    def _apply_look(self):
        """The Visualizer's input pad: the art picked for the pad in use, or its family's (D-055)."""
        if self._family_src:
            active, fam = self._family_src
            self.visual.set_family(fam, STYLES.device_override(active) or None)

    def _auto_use(self):
        """User request (D-044): while no controller is in use, capture one as soon as it's there,
        plugged in now or already connected when the window opens. A pad the user released, or
        one that failed to open, is skipped until it leaves the list (unplugged)."""
        listed = {d["id"] for d in self.devices}
        self._auto_skip &= listed
        self._auto_failed &= listed
        # The devices reply itself decides (a grabbed pad = one in use); status_data can be a reply behind.
        if (not self._auto_use_on() or self._auto_busy or self.status_data.get("active")
                or any(d.get("grabbed") for d in self.devices)):
            return
        skip = self._auto_skip | self._auto_failed
        pick = next((d for d in self.devices if d["id"] not in skip), None)
        if pick is None:
            return
        cid, label = pick["id"], pick.get("label", pick["id"])
        self._auto_busy, self._auto_pending = True, cid

        def done(r):
            self._auto_busy, self._auto_pending = False, None
            if r.get("ok"):
                self.log("info", f"using {label} automatically (Controller → Release gives it back)")
            else:
                if r.get("error") != "disconnected":
                    self._auto_failed.add(cid)
                self.log("warn", f"could not use {label} automatically: {r.get('error', 'failed')}")
            self.refresh_status()
            self.refresh_devices()
        self.client.request("select", done, controller=cid, output=self.devpanel.out.currentData())

    def release_controller(self):
        # Released on purpose: leave every pad that's here now alone (also a pending auto pick);
        # only a newly plugged pad is used automatically.
        self._auto_skip |= {d["id"] for d in self.devices}
        for cid in (self.status_data.get("active"), self._auto_pending):
            if cid:
                self._auto_skip.add(cid)
        self.client.request("release", self._after_device_op)

    def _after_device_op(self, r):
        if not r.get("ok"):
            self.log("error", r.get("error", "failed"))
            QMessageBox.warning(self, "Controller", r.get("error", "failed"))
        self.refresh_status()
        self.refresh_devices()

    def select_controller(self, cid, kind):
        self.client.request("select", self._after_device_op, controller=cid, output=kind)

    def set_output(self, kind):
        self.settings.setValue("output", kind)
        self._auto_failed.clear()              # a pad that failed with the old output may work now
        self._check_output(kind)
        self.client.request("output", self._after_device_op, kind=kind)

    def _on_event(self, m):
        ev = m.get("event")
        if ev == "script":
            if m.get("state") == "error":
                self.log("error", f"script {m.get('name')} stopped: {m.get('message')}")
            else:
                self.log("info", f"script {m.get('name')}: {m.get('state')}")
        elif ev == "lost":
            self.log("warn", f"controller unplugged ({m.get('controller')}); output neutral until it's back")
            self.recorder.stop_lost("controller unplugged")
        elif ev == "engine":
            self.log("error", f"controller engine error: {m.get('reason')}")
            self.recorder.stop_lost("controller engine error")
            cid = m.get("controller")
            if isinstance(cid, str) and cid and self._auto_use_on():
                # Don't re-grab and re-run what may have killed it; replug or select to use it again.
                self._auto_skip.add(cid)
                self.log("warn", "automatic use of this controller is paused until it's replugged or selected")
        elif ev == "stall":
            self.log("warn", f"engine stalled {m.get('ms')} ms; output was set to neutral")
        else:
            self.log("info", f"event: {m}")
        self.refresh_status()
        self.refresh_devices()

    # --- streams --------------------------------------------------------------------------------------

    def _visible(self, dock):
        return dock.isVisible() and not dock.visibleRegion().isEmpty()

    def wanted_streams(self):
        s = {"vm"}
        if self._visible(self.d_visual):
            s |= {"input", "output", "oled", "led", "rumble"}
        if self._visible(self.d_monitor):
            s |= {"input", "output", "traces"}
        if self.recording:
            s |= {"input"}
        return s

    def update_streams(self):
        if self._closing:
            return
        streams = sorted(self.wanted_streams())
        rate = RECORD_RATE_HZ if self.recording else setting_int(self.settings, "refresh_hz", 60, 10, 120)
        if (streams, rate) != self._last_streams:
            self._last_streams = (streams, rate)
            self.client.subscribe(streams, rate)

    def _on_frame(self, f):
        vm = f.get("vm")
        if vm:
            p99 = vm.get("p99_us")
            self.sb_p99.setText(f"VM p99: {p99} µs" if p99 else f"VM: {vm.get('cost_us', 0)} µs")
            self.sb_p99.setToolTip(f"tick {vm.get('tick_ms')} ms · max {vm.get('max_cost_us')} µs · "
                                   f"overruns {vm.get('overruns')} · dropped frames {vm.get('dropped')}")
        if self.d_visual.isVisible():
            self.visual.on_frame(f)
        if self.d_monitor.isVisible():
            self.monitor.on_frame(f)
        if self.recording:
            self.recorder.on_frame(f)

    def _on_recording(self, on):
        self.recording = on
        self._recording_feedback(on)
        if on and not self.status_data.get("active"):
            self.log("warn", "recording, but no controller is selected (Devices panel)")
        self.update_streams()

    # --- editor actions ---------------------------------------------------------------------------------

    def _shortcut(self, name):
        {"save": lambda: self.editor.save(), "compile": self.compile, "run": self.run, "stop": self.stop}.get(
            name, lambda: None)()

    def _on_current(self, doc):
        self._update_title()
        if doc is not None:
            a = self.editor.analysis.get(doc.uri)
            self._on_diagnostics(doc.uri, a[1].diagnostics if a else [])
        else:                                    # last tab closed: nothing to show (Phase 10 GUI #4)
            self.problems.show_diagnostics("", [])
            self.sb_problems.setText("✕ 0  ▲ 0")

    def _update_title(self):
        doc = self.editor.current()
        self.setWindowTitle(f"{'● ' if doc and doc.dirty else ''}{doc.name if doc else ''} — GPCWindows" if doc else "GPCWindows")

    def _on_diagnostics(self, uri, diags):
        doc = self.editor.current()
        if doc is None or doc.uri != uri:
            return
        self.problems.show_diagnostics(uri, diags)
        e, w = self.problems.counts()
        self.sb_problems.setText(f"✕ {e}  ▲ {w}")

    def _show_bits(self):
        self.sb_bits.setText(f"GPC {self.editor.bits}-bit")

    def toggle_bits(self):
        self.editor.set_bits(16 if self.editor.bits == 32 else 32)
        self._show_bits()
        self.log("info", f"GPC mode: {self.editor.bits}-bit")

    def open_dialog(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Open scripts", self.editor.script_dir(),
                                                "GPC scripts (*.gpc);;All files (*)")
        for p in paths:
            self.editor.open_path(p)

    def _fill_recent(self):
        self.recent_menu.clear()
        rec = self.settings.value("recent", [], type=list) or []
        if isinstance(rec, str):
            rec = [rec]
        for p in rec:
            a = self.recent_menu.addAction(p)
            a.triggered.connect(lambda _=False, path=p: self.editor.open_path(path))
        if not rec:
            self.recent_menu.addAction("(none)").setEnabled(False)

    def insert_function(self):
        dlg = InsertFunctionDialog(self)
        if _modal(dlg) and dlg.code():
            self.editor.insert(dlg.code())

    def convert_identifiers(self):
        doc = self.editor.current()
        if doc is None:
            return
        dlg = ConvertDialog(self)
        if not _modal(dlg):
            return
        target = dlg.target.currentData()

        def go():
            text, bits = doc.text, self.editor.bits
            self._background("convert", lambda: LS.convert_identifiers(text, target, bits),
                             lambda ok, out: done(text, ok, out), "converting")

        def done(text, ok, out):
            if not ok:
                self.log("error", f"convert failed: {out!r}")
                return
            new, n, missing = out
            if doc.uri not in self.editor.docs:
                return
            if doc.text != text:
                self.log("warn", "convert skipped: the script changed while converting; run it again")
                return
            if n:
                self.editor.replace_all(doc, new, expect=text)   # the page refuses if keys landed since
            msg = f"converted {n} identifier(s) to {target.upper()}"
            if missing:
                msg += f"; no {target.upper()} equivalent for: {', '.join(missing)}"
            self.log("warn" if missing else "info", msg)
            self.statusBar().showMessage(msg, 6000)
        self.editor.sync(go)

    def open_settings(self):
        old_out = self.settings.value("output", "xbox360")
        if _modal(SettingsDialog(self.settings, self)):
            self.apply_theme()
            self.editor.apply_options()
            self.client.autostart = self._autostart()
            b = 16 if str(self.settings.value("bits", 32)) == "16" else 32
            self.apply_global_keys()
            self.send_options()
            out = self.settings.value("output", "xbox360")
            if out != old_out:
                self.choose_output(out)          # same as the Controller menu: the daemon too (Phase 10 GUI #11)
            else:
                self.devpanel.set_output_pref(out)
                self._check_output(out)
            if b != self.editor.bits:
                self.editor.set_bits(b)
                self._show_bits()
            self._last_streams = None
            self.update_streams()

    def about(self):
        QMessageBox.about(self, "About GPCWindows",
                          "<b>GPCWindows</b><br>A GPC IDE and controller engine for Windows.<br><br>"
                          "The editor is Monaco (MIT License, © Microsoft Corporation); its license and "
                          "third-party notices ship in gpcwindows/gui/web/monaco/.<br>"
                          "Qt for Python (PySide6) and Qt WebEngine are used under the LGPL-3.0.")

    # --- compile / run / stop (8.2) ---------------------------------------------------------------------------

    def _with_doc(self, fn):
        doc = self.editor.current()
        if doc is None:
            self.log("warn", "no script open")
            return
        self.editor.sync(lambda: doc.uri in self.editor.docs and fn(doc))

    def _background(self, key, fn, cb, what):
        """Run fn on the task thread unless a `key` job is already in flight."""
        if key in self._busy:
            self.statusBar().showMessage(f"{what} already in progress", 3000)
            return
        self._busy.add(key)
        self.statusBar().showMessage(f"{what}…")

        def finish(ok, out):
            self._busy.discard(key)
            self.statusBar().clearMessage()
            if not self._closing:
                cb(ok, out)
        self.tasks.start(_Task(fn, finish, self._tsig))

    def compile(self):
        def go(doc):
            bits, name, text = self.editor.bits, doc.path or doc.name, doc.text
            def complete(ok, res):
                if (doc.text, self.editor.bits, doc.path or doc.name) == (text, bits, name):
                    shown(doc, ok, res)
            self._background("compile", lambda: compile_source(text, file=name, bits=bits), complete, "compiling")

        def shown(doc, ok, res):
            if not ok:
                self.log("error", f"{doc.name}: compiler failed: {res!r}")
                return
            if doc.uri not in self.editor.docs:
                return
            diags = [d.to_dict() for d in res.diagnostics]
            self.problems.show_diagnostics(doc.uri, diags)
            e, w = self.problems.counts()
            self.sb_problems.setText(f"✕ {e}  ▲ {w}")
            if res.ok:
                self.log("info", f"{doc.name}: compiled OK ({w} warning(s))")
                self.statusBar().showMessage("Compiled OK", 4000)
            else:
                self.log("error", f"{doc.name}: {e} error(s)")
                self.d_problems.raise_()
        self._with_doc(go)

    # Run, Replay and Stop: the last press wins (Gate 8 final #1-#3). Each press bumps _gen; a Run whose text
    # sync lands after a later press is dropped, at most one run/replay is in flight on the daemon and the
    # newest waiting one is sent when it returns. Stop never waits for the editor page.
    def _press(self) -> int:
        self._gen += 1
        return self._gen

    def run(self):
        g = self._press()

        def go(doc):
            if g == self._gen:
                text, name, bits, path = doc.text, doc.name, self.editor.bits, doc.path
                extra = {"encoding": doc.encoding} if doc.encoding != "utf-8" else {}
                saved_path = path if not doc.dirty else None
                self._send_run(g, doc, lambda cb: self.client.script_request(
                    "run", text, name, bits, saved_path, cb, **extra), (text, bits, path))
        self._with_doc(go)

    def replay(self, script):
        g = self._press()
        self._send_run(g, None, lambda cb: self.client.request("run", cb, source=script, name="recorder-preview.gpc",
                                                                bits=self.editor.bits))

    def _send_run(self, g, doc, send, snapshot=None):
        """doc None = the recorder's preview combo."""
        if "run" in self._busy:
            self._queued = (g, doc, send, snapshot)
            return

        def done(r):
            self._busy.discard("run")
            q, self._queued = self._queued, None
            if q is not None and q[0] == self._gen and not self._closing:
                self._send_run(*q)
            if g != self._gen or self._closing:
                return
            if doc is not None and (doc.uri not in self.editor.docs or
                                    snapshot != (doc.text, self.editor.bits, doc.path)):
                self.log("warn", "Run completed for an earlier document version. Check script status.")
                self.refresh_status()
                return
            self._run_result(g, doc, r)
        self._busy.add("run")  # clients can reply synchronously
        if not send(done):
            self._busy.discard("run")

    def _run_result(self, g, doc, r):
        if doc is None:
            if g != self._gen:
                return                       # a later Run/Stop already replaced this replay: no stale message
            if not r.get("ok"):
                self.log("error", f"replay: {r.get('error', 'failed')}")
            else:
                self.log("info", "replaying the recorded combo (press Run to go back to your script)")
            self.refresh_status()
            return
        diags = r.get("diagnostics", [])
        if diags:
            self.problems.show_diagnostics(doc.uri, diags)
        if not r.get("ok"):
            self.log("error", f"run {doc.name}: {r.get('error', 'failed')}")
            self.d_problems.raise_()
            return
        self.log("info", f"{doc.name}: {r.get('state')}")
        if doc.path:
            self.settings.setValue("last_loaded", doc.path)      # reopened and loaded at the next start
        # auto-select only for the newest press: never grab the pad after a later Stop
        if r.get("state") == "loaded" and not self.status_data.get("active") and g == self._gen:
            pads = [d for d in self.devices if not d.get("grabbed")]
            if len(self.devices) == 1 and pads:
                self.select_controller(pads[0]["id"], self.devpanel.out.currentData())
            elif pads:
                self.log("info", "choose a controller in the Devices panel to start the script")
                self.d_devices.raise_()
        self.refresh_status()

    def stop(self):
        self._press()
        self._queued = None
        self.client.request("stop", lambda r: (self.log("info", "script stopped; passthrough") if r.get("ok")
                                               else self.log("error", r.get("error", "stop failed")),
                                               self.refresh_status()))
