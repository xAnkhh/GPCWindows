"""Insert function, identifier picker, convert identifiers and settings (8.1.5, 8.6)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                               QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from . import langservice as LS
from .padview import PadView
from .editor import setting_int


class InsertFunctionDialog(QDialog):
    """Searchable by category, with a parameter form that builds the call."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Insert function")
        self.resize(720, 460)
        ref = LS.reference()
        self.fns = [f for f in ref.data["functions"] if f["kind"] != "operator"]
        self.cat = QComboBox()
        self.cat.addItem("All categories", "")
        for c in sorted({f["category"] for f in self.fns}):
            self.cat.addItem(c, c)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.list = QListWidget()
        self.doc = QLabel()
        self.doc.setWordWrap(True)
        self.doc.setTextFormat(Qt.TextFormat.RichText)
        self.doc.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.form_box = QWidget()
        self.form = QFormLayout(self.form_box)
        self.preview = QLineEdit()
        self.preview.setReadOnly(True)
        self.args: list[QLineEdit] = []
        left = QVBoxLayout()
        left.addWidget(self.cat)
        left.addWidget(self.search)
        left.addWidget(self.list, 1)
        right = QVBoxLayout()
        right.addWidget(self.doc)
        right.addWidget(self.form_box)
        right.addStretch(1)
        right.addWidget(QLabel("Code"))
        right.addWidget(self.preview)
        body = QHBoxLayout()
        body.addLayout(left, 2)
        body.addLayout(right, 3)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.ok = bb.addButton("Insert", QDialogButtonBox.ButtonRole.AcceptRole)
        self.ok.setObjectName("primary")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(body, 1)
        lay.addWidget(bb)
        self.cat.currentIndexChanged.connect(self._fill)
        self.search.textChanged.connect(self._fill)
        self.list.currentItemChanged.connect(self._pick)
        self.list.itemDoubleClicked.connect(lambda _: self.accept())
        self._fill()

    def _fill(self, *_):
        cat = self.cat.currentData()
        q = self.search.text().lower()
        self.list.clear()
        for f in self.fns:
            if cat and f["category"] != cat:
                continue
            if q and q not in f["name"].lower() and q not in f["summary"].lower():
                continue
            it = QListWidgetItem(f["name"])
            it.setData(Qt.ItemDataRole.UserRole, f["name"])
            it.setToolTip(f["summary"])
            self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _pick(self, item, _prev=None):
        while self.form.rowCount():
            self.form.removeRow(0)
        self.args = []
        if item is None:
            self.fn = None
            self.preview.clear()
            self.doc.clear()                     # no match: no stale description (Phase 10 GUI #12)
            return
        self.fn = LS.reference().functions[item.data(Qt.ItemDataRole.UserRole)]
        self.doc.setText(f"<b><code>{LS.function_signature(self.fn)}</code></b><br>{self.fn['summary']}")
        for p in self.fn["params"]:
            e = QLineEdit()
            e.setPlaceholderText(p["range"][:60] or p["name"])
            e.setToolTip(f"{p['description']}\n{p['range']}")
            e.textChanged.connect(self._update)
            self.form.addRow(p["name"], e)
            self.args.append(e)
        self._update()

    def _update(self, *_):
        if self.fn:
            self.preview.setText(self.code())

    def code(self) -> str:
        return LS.insert_call(self.fn["name"], [a.text() for a in self.args]) if self.fn else ""


class IdentifierPicker(QWidget):
    """Mini controller: click a button to insert its identifier (8.1.5)."""
    insert = Signal(str)

    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self.fam = QComboBox()
        for f, label in (("xb1", "Xbox One (XB1_)"), ("ps4", "PS4 (PS4_)"), ("ps5", "PS5 (PS5_)")):
            self.fam.addItem(label, f)
        self.pad = PadView(theme, "xb1", picker=True)
        self.pad.setMinimumSize(240, 160)
        self.fam.currentIndexChanged.connect(lambda _: self.pad.set_family(self.fam.currentData()))
        self.pad.clicked.connect(self._clicked)
        self.last = QLabel("Click a button to insert its identifier.")
        self.last.setObjectName("muted")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(self.fam)
        lay.addWidget(self.pad, 1)
        lay.addWidget(self.last)

    def name_for(self, idx: int) -> str | None:
        return LS.reference().name_for(idx, self.fam.currentData())

    def _clicked(self, idx):
        name = self.name_for(idx)
        if name:
            self.last.setText(LS.identifier_line(name))
            self.insert.emit(name)


class ConvertDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Convert identifiers")
        self.target = QComboBox()
        for f, label in (("xb1", "Xbox One (XB1_)"), ("ps4", "PlayStation 4 (PS4_)"), ("ps5", "PlayStation 5 (PS5_)")):
            self.target.addItem(label, f)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Rewrite every controller identifier in this script to:"))
        lay.addWidget(self.target)
        lay.addWidget(QLabel("Undo (Ctrl+Z) in the editor reverts it."))
        lay.addWidget(bb)


# Monaco's own editing keys (built in, not QActions); only ones checked in the bundled Monaco.
EDITOR_KEYS = [("Suggest completions", "Ctrl+Space"), ("Toggle line comment", "Ctrl+/"),
               ("Select next match", "Ctrl+D"), ("Move line up / down", "Alt+Up, Alt+Down"),
               ("Go to line", "Ctrl+G"), ("Next / previous problem", "F8, Shift+F8"),
               ("Command palette", "F1"), ("Undo / redo", "Ctrl+Z, Ctrl+Y")]


class ShortcutsDialog(QDialog):
    """Help → Keyboard shortcuts: every menu action with a key, plus the editor's own keys."""

    def __init__(self, rows: list, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        self.resize(640, 560)
        rows = list(rows) + [("Editor (Monaco)", text, keys) for text, keys in EDITOR_KEYS]
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter (name or key)…")
        self.search.setClearButtonEnabled(True)
        self.table = t = QTableWidget(len(rows), 3)
        t.setHorizontalHeaderLabels(["Menu", "Action", "Keys"])
        t.verticalHeader().hide()
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                t.setItem(r, c, QTableWidgetItem(v))
        t.resizeColumnToContents(0)
        t.resizeColumnToContents(2)
        self.search.textChanged.connect(self._filter)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.search)
        lay.addWidget(t, 1)
        lay.addWidget(bb)

    def _filter(self, text):
        q = text.strip().lower()
        for r in range(self.table.rowCount()):
            hit = not q or any(q in self.table.item(r, c).text().lower() for c in range(3))
            self.table.setRowHidden(r, not hit)


class SettingsDialog(QDialog):
    """Default output, 16/32-bit default, script folder, autostart, auto-use, refresh rate (8.6.2)."""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.s = settings
        self.setWindowTitle("Settings")
        self.output = QComboBox()
        for k, label in (("xbox360", "Xbox 360"), ("ds4", "DualShock 4"), ("dualsense", "DualSense")):
            self.output.addItem(label, k)
        self.bits = QComboBox()
        self.bits.addItem("32-bit (current device firmware)", 32)
        self.bits.addItem("16-bit (legacy)", 16)
        self.folder = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        frow = QHBoxLayout()
        frow.addWidget(self.folder, 1)
        frow.addWidget(browse)
        self.autostart = QCheckBox("Start the GPCWindows service when the window opens")
        self.auto_use = QCheckBox("Use a controller automatically when it's plugged in")
        self.auto_use.setToolTip("While no controller is in use, GPCWindows captures one as soon as it appears. "
                                 "A controller you release is left alone until it is replugged.")
        self.global_keys = QCheckBox("Global hotkeys: work while a game has focus (KDE Plasma)")
        self.global_keys.setToolTip("Meta+Alt+F10 record, F11 replay, F12 clear, F5 run, F6 stop. "
                                    "Change them in System Settings > Shortcuts > GPCWindows.")
        self.rec_feedback = QComboBox()
        for label, v in (("Sound and popup", "both"), ("Sound only", "sound"), ("Popup only", "popup"), ("None", "none")):
            self.rec_feedback.addItem(label, v)
        held = (("Keep them held (no extra tap)", "keep"), ("Release everything first, then press them again", "release"))
        self.stop_held = QComboBox()
        self.switch_held = QComboBox()
        for box in (self.stop_held, self.switch_held):
            for label, v in held:
                box.addItem(label, v)
        self.stop_held.setToolTip("Buttons you are physically holding when a script stops. 'Release first' is the "
                                  "Cronus-spec behavior; a game may see one extra tap. A script error always releases first.")
        self.switch_held.setToolTip("Buttons you are holding when you switch controller or virtual output.")
        self.rate = QSpinBox()
        self.rate.setRange(10, 120)
        self.rate.setSuffix(" Hz")
        self.font_size = QSpinBox()
        self.font_size.setRange(8, 32)
        form = QFormLayout()
        form.addRow("Default virtual output", self.output)
        form.addRow("Default GPC mode", self.bits)
        form.addRow("Script folder", frow)
        form.addRow("", self.autostart)
        form.addRow("", self.auto_use)
        form.addRow("", self.global_keys)
        form.addRow("When recording starts/stops", self.rec_feedback)
        form.addRow("Held buttons when a script stops", self.stop_held)
        form.addRow("Held buttons when switching pad/output", self.switch_held)
        form.addRow("GUI refresh rate", self.rate)
        form.addRow("Editor font size", self.font_size)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        note = QLabel("Controller changes never outlive GPCWindows: closing it returns the pad to default.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addWidget(bb)
        self._load()

    def _set(self, combo, value):
        k = combo.findData(value)
        combo.setCurrentIndex(max(k, 0))

    def _load(self):
        s = self.s
        self._set(self.output, s.value("output", "xbox360"))
        self._set(self.bits, 16 if str(s.value("bits", 32)) == "16" else 32)
        self.folder.setText(s.value("script_dir", ""))
        self.autostart.setChecked(str(s.value("autostart", "true")).lower() == "true")
        self.auto_use.setChecked(str(s.value("auto_use", "true")).lower() == "true")
        self.global_keys.setChecked(str(s.value("global_keys", "true")).lower() == "true")
        self._set(self.rec_feedback, s.value("rec_feedback", "both"))
        self._set(self.stop_held, s.value("stop_held", "keep"))
        self._set(self.switch_held, s.value("switch_held", "keep"))
        self.rate.setValue(setting_int(s, "refresh_hz", 60, 10, 120))
        self.font_size.setValue(setting_int(s, "font_size", 13, 8, 32))

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Script folder", self.folder.text())
        if d:
            self.folder.setText(d)

    def _save(self):
        s = self.s
        s.setValue("output", self.output.currentData())
        s.setValue("bits", self.bits.currentData())
        s.setValue("script_dir", self.folder.text())
        s.setValue("autostart", "true" if self.autostart.isChecked() else "false")
        s.setValue("auto_use", "true" if self.auto_use.isChecked() else "false")
        s.setValue("global_keys", "true" if self.global_keys.isChecked() else "false")
        s.setValue("rec_feedback", self.rec_feedback.currentData())
        s.setValue("stop_held", self.stop_held.currentData())
        s.setValue("switch_held", self.switch_held.currentData())
        s.setValue("refresh_hz", self.rate.value())
        s.setValue("font_size", self.font_size.value())
        s.sync()
        self.accept()
