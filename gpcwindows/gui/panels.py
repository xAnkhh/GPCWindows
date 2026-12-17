"""Dockable panels (directions 8.1.5 problems/quick reference, 8.3, 8.4, 8.6 log)."""
from __future__ import annotations

import base64
import html
import time

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSize, QSortFilterProxyModel, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QStandardItem, QStandardItemModel, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QGridLayout, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton,
                               QSizePolicy, QSplitter, QTableView, QTableWidget, QTableWidgetItem, QTextBrowser,
                               QTreeView, QVBoxLayout, QWidget, QCheckBox)

from gpcwindows.gpc.lexer import RESERVED

from . import langservice as LS
from . import padart as PA
from . import theme as TH
from .padview import STYLES, PadView, pad_icon

SLOTS = 51
HIGHLIGHT_S = 0.6


def family_for(pad_family: str | None) -> str:
    """Identifier family to show for a physical pad family."""
    return {"ps4": "ps4", "ps5": "ps5", "ps3": "ps4"}.get(pad_family or "", "xb1")


# --- problems ---------------------------------------------------------------------

class ProblemsPanel(QWidget):
    jump = Signal(str, int, int)        # uri, line, col

    def __init__(self, parent=None):
        super().__init__(parent)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["", "Code", "Message", "Line"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.cellActivated.connect(self._go)
        self.table.cellClicked.connect(self._go)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(self.table)
        self.uri = None
        self.rows = []

    def show_diagnostics(self, uri: str, diags: list):
        self.uri = uri
        self.rows = diags
        t = self.table
        t.setRowCount(len(diags))
        icon = {"error": "✕", "warning": "▲", "info": "ℹ", "hint": "·"}
        for r, d in enumerate(diags):
            msg = d["message"] + (f" — {d['hint']}" if d.get("hint") else "")
            items = [icon.get(d["severity"], "·"), d["code"], msg, f"{d['line']}:{d['col']}"]
            for c, text in enumerate(items):
                it = QTableWidgetItem(text)
                if c == 2:
                    it.setToolTip(msg)
                t.setItem(r, c, it)

    def counts(self) -> tuple[int, int]:
        e = sum(1 for d in self.rows if d["severity"] == "error")
        return e, sum(1 for d in self.rows if d["severity"] == "warning")

    def _go(self, row, _col):
        if 0 <= row < len(self.rows):
            d = self.rows[row]
            self.jump.emit(self.uri, d["line"], d["col"])


# --- log ----------------------------------------------------------------------------

class LogPanel(QWidget):
    MAX_LINES = 5000

    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(self.MAX_LINES)
        self.filter = QComboBox()
        self.filter.addItems(["all", "warnings and errors", "errors"])
        clear = QPushButton("Clear")
        clear.clicked.connect(self.clear)
        self.filter.currentIndexChanged.connect(lambda _: self._render())
        top = QHBoxLayout()
        top.addWidget(QLabel("Show"))
        top.addWidget(self.filter)
        top.addStretch(1)
        top.addWidget(clear)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addLayout(top)
        lay.addWidget(self.view)
        self.entries = []

    def add(self, level: str, text: str):
        entry = (time.strftime("%H:%M:%S"), level, text)
        self.entries.append(entry)
        del self.entries[:-self.MAX_LINES]
        if self._shown(level):
            self.view.appendPlainText(self._line(entry))

    def clear(self):
        self.entries.clear()
        self.view.clear()

    def _shown(self, level: str) -> bool:
        f = self.filter.currentIndex()
        return f == 0 or (f == 1 and level in ("warn", "error")) or (f == 2 and level == "error")

    @staticmethod
    def _line(entry) -> str:
        stamp, level, text = entry
        return f"{stamp}  {level.upper():5}  {text}"

    def _render(self):
        """The filter applies to every stored entry, not only new ones (Phase 10 GUI #3)."""
        self.view.setPlainText("\n".join(self._line(x) for x in self.entries if self._shown(x[1])))
        self.view.moveCursor(QTextCursor.MoveOperation.End)


# --- OLED ------------------------------------------------------------------------------

class OledView(QWidget):
    """128x64 1-bpp framebuffer, scaled by whole pixels (crisp)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.img = QImage(128, 64, QImage.Format.Format_Mono)
        self.img.setColorTable([QColor("#05070a").rgb(), QColor("#e8f1ff").rgb()])
        self.img.fill(0)
        self.setMinimumSize(128, 64)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def set_frame(self, b64: str):
        data = base64.b64decode(b64)
        if len(data) != 1024:
            return
        for y in range(64):
            row = data[y * 16:(y + 1) * 16]
            ptr = self.img.scanLine(y)
            ptr[0:16] = row                  # MSB = leftmost, as Format_Mono
        self.update()

    def heightForWidth(self, w):
        return w // 2

    def sizeHint(self):
        return self.minimumSize() * 3

    def paintEvent(self, e):
        p = QPainter(self)
        k = max(1, min(self.width() // 128, self.height() // 64))
        w, h = 128 * k, 64 * k
        x, y = (self.width() - w) // 2, (self.height() - h) // 2
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        p.drawImage(QRectF(x, y, w, h), self.img)
        p.end()


# --- device monitor table (8.3.4) -------------------------------------------------------

class MonitorModel(QAbstractTableModel):
    HEAD = ["Index", "Name", "Input", "Output"]

    def __init__(self, theme):
        super().__init__()
        self.theme = theme
        self.family = "xb1"
        self.inp = [0] * SLOTS
        self.out = [0] * SLOTS
        self.changed_at = [[0.0, 0.0] for _ in range(SLOTS)]
        ref = LS.reference()
        self.names = {}
        self.tips = {}
        for i in range(SLOTS):
            eq = ref.equivalence.get(i, {})
            self.tips[i] = "\n".join(f"{f}: {' / '.join(n)}" for f, n in sorted(eq.items()) if n) or "(no documented name)"

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else SLOTS

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 4

    def headerData(self, s, o, role=Qt.ItemDataRole.DisplayRole):
        if o == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEAD[s]
        return None

    def name(self, i):
        return LS.reference().name_for(i, self.family) or "—"

    def data(self, idx, role=Qt.ItemDataRole.DisplayRole):
        r, c = idx.row(), idx.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return [str(r), self.name(r), str(self.inp[r]), str(self.out[r])][c]
        if role == Qt.ItemDataRole.ToolTipRole and c == 1:
            return self.tips[r]
        if role == Qt.ItemDataRole.TextAlignmentRole and c != 1:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.BackgroundRole and c in (2, 3):
            age = time.monotonic() - self.changed_at[r][c - 2]
            if age < HIGHLIGHT_S:
                col = QColor(self.theme["accent"])
                col.setAlphaF(0.45 * (1 - age / HIGHLIGHT_S))
                return col
        if role == Qt.ItemDataRole.ForegroundRole and c == 3 and self.out[r] != self.inp[r]:
            return QColor(self.theme["warn"])
        return None

    def update_values(self, inp=None, out=None):
        now = time.monotonic()
        rows = set()
        for col, new, cur in ((0, inp, self.inp), (1, out, self.out)):
            if new is None:
                continue
            for i in range(min(SLOTS, len(new))):
                if new[i] != cur[i]:
                    cur[i] = new[i]
                    self.changed_at[i][col] = now
                    rows.add(i)
        # rows still fading need repaints too
        for i in range(SLOTS):
            if now - max(self.changed_at[i]) < HIGHLIGHT_S + 0.1:
                rows.add(i)
        if rows:
            self.dataChanged.emit(self.index(min(rows), 2), self.index(max(rows), 3))

    def set_family(self, fam):
        self.family = fam
        self.dataChanged.emit(self.index(0, 1), self.index(SLOTS - 1, 1))


class MonitorPanel(QWidget):
    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self.model = MonitorModel(theme)
        self.fam = QComboBox()
        for f, label in (("xb1", "Xbox names"), ("ps4", "PS4 names"), ("ps5", "PS5 names")):
            self.fam.addItem(label, f)
        self.fam.currentIndexChanged.connect(lambda _: self.model.set_family(self.fam.currentData()))
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter")
        proxy = QSortFilterProxyModel(self)
        proxy.setSourceModel(self.model)
        proxy.setFilterKeyColumn(1)
        proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.filter.textChanged.connect(proxy.setFilterFixedString)
        self.table = QTableView()
        self.table.setModel(proxy)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(22)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setAlternatingRowColors(True)
        self.traces = [QLabel("0") for _ in range(6)]
        tgrid = QGridLayout()
        for k, lab in enumerate(self.traces):
            name = QLabel(f"TRACE_{k + 1}")
            name.setObjectName("muted")
            lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            tgrid.addWidget(name, k // 3, (k % 3) * 2)
            tgrid.addWidget(lab, k // 3, (k % 3) * 2 + 1)
        top = QHBoxLayout()
        top.addWidget(self.fam)
        top.addWidget(self.filter, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)
        lay.addLayout(tgrid)

    def set_family(self, fam):
        k = self.fam.findData(fam)
        if k >= 0:
            self.fam.setCurrentIndex(k)

    def on_frame(self, f):
        self.model.update_values(f.get("input"), f.get("output"))
        if "traces" in f:
            for lab, v in zip(self.traces, f["traces"]):
                lab.setText(str(v))


# --- visualizer (8.3) ---------------------------------------------------------------------

class LedRumble(QWidget):
    """4 LED states + lightbar colour, 4 rumble motors."""

    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.leds = [-1] * 4
        self.rgb = None
        self.rumble = [0] * 4
        self.setMinimumHeight(44)

    def set_state(self, led=None, rumble=None):
        if led is not None:
            self.leds, self.rgb = led.get("leds", self.leds), led.get("rgb")
        if rumble is not None:
            self.rumble = rumble
        self.update()

    def paintEvent(self, e):
        t = self.theme
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QColor(t["muted"]))
        p.drawText(4, 14, "LED")
        led_col = [QColor("#5b9dff"), QColor("#f2686a"), QColor("#4fc98a"), QColor("#e58fd0")]
        blink = int(time.monotonic() * 4) % 2
        for i, st in enumerate(self.leds):
            c = QColor(t["pad_btn"])
            if st == 1 or (st in (2, 3) and blink):
                c = led_col[i]
            p.setBrush(c)
            p.setPen(QColor(t["border"]))
            p.drawEllipse(QRectF(40 + i * 18, 4, 12, 12))
        p.setPen(QColor(t["muted"]))
        p.drawText(122, 14, "Lightbar")
        p.setBrush(QColor(*self.rgb) if self.rgb else QColor(t["pad_btn"]))
        p.setPen(QColor(t["border"]))
        p.drawRoundedRect(QRectF(180, 3, 34, 14), 4, 4)
        p.setPen(QColor(t["muted"]))
        p.drawText(4, 36, "Rumble")
        for i, v in enumerate(self.rumble):
            x = 60 + i * 44
            p.setBrush(QColor(t["pad_btn"]))
            p.setPen(QColor(t["border"]))
            p.drawRoundedRect(QRectF(x, 26, 38, 12), 4, 4)
            if v:
                p.setBrush(QColor(t["accent"]))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(QRectF(x, 26, 38 * min(v, 100) / 100, 12), 4, 4)
        p.end()


class VisualizerPanel(QWidget):
    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self.mode = QComboBox()
        self.mode.addItems(["Input", "Output", "Input and output"])
        self.mode.setCurrentIndex(2)
        self.mode.currentIndexChanged.connect(self._mode)
        self.inp = PadView(theme)
        self.inp.title = "INPUT · physical pad"
        self.out = PadView(theme)
        self.out.title = "OUTPUT · sent to the game"
        self.extra = LedRumble(theme)
        self.oled = OledView()
        pads = QHBoxLayout()
        pads.addWidget(self.inp)
        pads.addWidget(self.out)
        top = QHBoxLayout()
        top.addWidget(QLabel("Show"))
        top.addWidget(self.mode)
        top.addStretch(1)
        self.fps = QLabel("")
        self.fps.setObjectName("muted")
        top.addWidget(self.fps)
        bottom = QHBoxLayout()
        bottom.addWidget(self.oled, 2)
        bottom.addWidget(self.extra, 3)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addLayout(top)
        lay.addLayout(pads, 3)
        lay.addLayout(bottom, 1)
        self._frames = []

    def _mode(self, k):
        self.inp.setVisible(k in (0, 2))
        self.out.setVisible(k in (1, 2))

    def set_family(self, fam, model=None):
        """The input pad: its family, and the art the user picked for it in Devices (D-055)."""
        self.inp.set_family(fam)
        self.inp.set_model(model)

    def set_output(self, kind):
        """The output pad shows the virtual pad the game sees."""
        self.out.set_model(PA.OUTPUT_MODEL.get(kind, "xb1"))

    def set_theme(self, t):
        for w in (self.inp, self.out):
            w.set_theme(t)
        self.extra.theme = t
        self.extra.update()

    def on_frame(self, f):
        now = time.monotonic()
        self._frames = [x for x in self._frames if now - x < 1.0] + [now]
        if "input" in f:
            self.inp.set_values(f["input"])
        if "output" in f:
            self.out.set_values(f["output"])
        if "oled" in f:
            self.oled.set_frame(f["oled"])
        if "led" in f or "rumble" in f:
            self.extra.set_state(f.get("led"), f.get("rumble"))
        self.fps.setText(f"{len(self._frames)} frames/s")

    def clear_live(self):
        """The daemon is gone: no frames arrive, so don't keep showing a rate (Phase 10 GUI #8)."""
        self._frames = []
        self.fps.setText("")


# --- devices (8.4) ---------------------------------------------------------------------------

OUTPUTS = [("xbox360", "Xbox 360"), ("ds4", "DualShock 4"), ("dualsense", "DualSense")]


def battery_text(b):
    if b is None:
        return "—"
    if b == 11:
        return "charging"
    return f"{b * 10}%"


class DevicesPanel(QWidget):
    select = Signal(str, str)     # controller id, output kind
    release = Signal()
    output = Signal(str)
    refresh = Signal()

    def __init__(self, theme=None, parent=None):
        super().__init__(parent)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Controller", "Type", "Connection", "Battery", "In use"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setIconSize(QSize(34, 26))
        self.table.setMinimumHeight(110)
        self.table.itemSelectionChanged.connect(self._show_notices)
        self.table.cellDoubleClicked.connect(lambda r, c: self._use())
        self.out = QComboBox()
        for k, label in OUTPUTS:
            self.out.addItem(label, k)
        self.out.activated.connect(lambda _: self.output.emit(self.out.currentData()))
        self.use = QPushButton("Use this controller")
        self.use.setObjectName("primary")
        self.use.clicked.connect(self._use)
        rel = QPushButton("Release")
        rel.clicked.connect(self.release.emit)
        ref = QPushButton("Refresh")
        ref.clicked.connect(self.refresh.emit)
        row = QHBoxLayout()
        row.addWidget(QLabel("Virtual output"))
        row.addWidget(self.out)
        row.addStretch(1)
        row.addWidget(ref)
        row.addWidget(rel)
        row.addWidget(self.use)
        self.notices = QTextBrowser()
        self.notices.setOpenExternalLinks(False)
        self.notices.setMaximumHeight(160)
        # look of the selected pad (D-055): preview, art model, black or white shell
        self.preview = PadView(theme or TH.resolve())
        self.preview.readout = False
        self.preview.setMinimumSize(200, 120)
        self.preview.setMaximumHeight(190)
        self.look = QComboBox()
        self.look.addItem("Automatic", "")
        for k, m in PA.MODELS.items():
            self.look.addItem(m.title, k)
        self.look.setToolTip("Which picture to draw for this controller")
        self.look.activated.connect(self._set_look)
        self.shell = QButtonGroup(self)
        shell_row = QHBoxLayout()
        for c in PA.COLORS:
            b = QPushButton(c.capitalize())
            b.setCheckable(True)
            b.setProperty("color", c)
            self.shell.addButton(b)
            shell_row.addWidget(b)
        self.shell.buttonClicked.connect(lambda b: self._set_color(b.property("color")))
        side = QVBoxLayout()
        side.addWidget(QLabel("Looks like"))
        side.addWidget(self.look)
        side.addWidget(QLabel("Shell"))
        side.addLayout(shell_row)
        side.addStretch(1)
        looks = QHBoxLayout()
        looks.addWidget(self.preview, 1)
        looks.addLayout(side)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(self.table, 1)
        lay.addLayout(row)
        lay.addLayout(looks)
        lay.addWidget(self.notices)
        self.devices = []
        self.table.itemSelectionChanged.connect(self._show_look)
        STYLES.changed.connect(self._restyle)
        self._show_look()

    def set_theme(self, t):
        self.preview.set_theme(t)

    def _model(self, d) -> str:
        return STYLES.model_for_device(d["id"], d.get("family"))

    def _show_look(self):
        r = self.table.currentRow()
        d = self.devices[r] if 0 <= r < len(self.devices) else None
        for w in (self.look, *self.shell.buttons()):
            w.setEnabled(d is not None)
        if d is None:
            self.preview.set_model(None)
            self.preview.set_family("xb1")
        else:
            model = self._model(d)
            self.preview.set_family(d.get("family") or "xb1")
            self.preview.set_model(model)
            k = self.look.findData(STYLES.device_override(d["id"]))
            self.look.setCurrentIndex(max(0, k))
        color = STYLES.color(self.preview.model)
        for b in self.shell.buttons():
            b.setChecked(b.property("color") == color)

    def _set_look(self, _=None):
        cid = self.selected()
        if cid:
            STYLES.set_device_model(cid, self.look.currentData() or None)

    def _set_color(self, color):
        STYLES.set_color(self.preview.model, color)

    def _restyle(self):
        for r, d in enumerate(self.devices):
            it = self.table.item(r, 0)
            if it is not None:
                m = self._model(d)
                it.setIcon(pad_icon(m, STYLES.color(m)))
        self._show_look()

    def set_output_pref(self, kind):
        k = self.out.findData(kind)
        if k >= 0:
            self.out.setCurrentIndex(k)

    def set_devices(self, devices: list):
        sel = self.selected()
        self.devices = devices
        t = self.table
        t.setRowCount(len(devices))
        for r, d in enumerate(devices):
            vals = [d.get("label", d["id"]), (d.get("family") or "?").upper(), d.get("connection", "?"),
                    battery_text(d.get("battery")), "yes" if d.get("grabbed") else ""]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 0:
                    it.setToolTip(d["id"])
                    m = self._model(d)
                    it.setIcon(pad_icon(m, STYLES.color(m)))
                t.setItem(r, c, it)
            if sel and d["id"] == sel:
                t.selectRow(r)
        if not sel and devices:
            t.selectRow(next((i for i, d in enumerate(devices) if d.get("grabbed")), 0))
        if not devices:
            self.notices.setHtml("<p>No controllers found. Plug one in; it appears here automatically.</p>")
        self._show_notices()
        self._show_look()

    def selected(self):
        r = self.table.currentRow()
        return self.devices[r]["id"] if 0 <= r < len(self.devices) else None

    def _use(self):
        cid = self.selected()
        if cid:
            self.select.emit(cid, self.out.currentData())

    def _show_notices(self):
        r = self.table.currentRow()
        if not (0 <= r < len(self.devices)):
            return
        ns = self.devices[r].get("notices") or []
        if not ns:
            self.notices.setHtml("<p>No double-input problems found for this controller.</p>")
            return
        parts = []
        for n in ns:
            mark = "⚠" if n.get("level") == "warn" else "ℹ"
            steps = "".join(f"<li>{html.escape(s)}</li>" for s in n.get("steps", []))
            parts.append(f"<p><b>{mark} {html.escape(n.get('text', ''))}</b></p><ol>{steps}</ol>")
        self.notices.setHtml("".join(parts))


# --- quick reference (8.1.5) --------------------------------------------------------------------

class QuickRefPanel(QWidget):
    insert = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search functions, identifiers, constants, language…")
        self.model = QStandardItemModel()
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setRecursiveFilteringEnabled(True)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy.setFilterRole(Qt.ItemDataRole.UserRole + 1)
        self.search.textChanged.connect(self._filter)
        self.tree = QTreeView()
        self.tree.setHeaderHidden(True)
        self.tree.setModel(self.proxy)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree.selectionModel().currentChanged.connect(self._show)
        self.tree.doubleClicked.connect(self._insert)
        self.doc = QTextBrowser()
        self.doc.setOpenExternalLinks(True)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.tree)
        split.addWidget(self.doc)
        split.setSizes([300, 200])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(self.search)
        lay.addWidget(split, 1)
        self._build()

    def _item(self, text, html_doc="", insert=""):
        it = QStandardItem(text)
        it.setData(html_doc, Qt.ItemDataRole.UserRole)
        it.setData(text + " " + html_doc, Qt.ItemDataRole.UserRole + 1)
        it.setData(insert, Qt.ItemDataRole.UserRole + 2)
        return it

    def _build(self):
        ref = LS.reference()
        root = self.model.invisibleRootItem()
        fn_root = self._item("Functions")
        cats = {}
        for fn in ref.data["functions"]:
            cat = cats.get(fn["category"])
            if cat is None:
                cat = cats[fn["category"]] = self._item(fn["category"])
                fn_root.appendRow(cat)
            params = "".join(f"<li><code>{html.escape(p['name'])}</code>: {html.escape(p['description'])}"
                             f"{' <i>(' + html.escape(p['range']) + ')</i>' if p['range'] else ''}</li>"
                             for p in fn["params"])
            body = (f"<h3><code>{html.escape(LS.function_signature(fn))}</code></h3><p>{html.escape(fn['summary'])}</p>"
                    f"<ul>{params}</ul>" + (f"<pre>{html.escape(fn['example'])}</pre>" if fn["example"] else "")
                    + (f"<p><a href='{fn['doc_url']}'>Cronus docs</a></p>" if fn["doc_url"] else ""))
            cat.appendRow(self._item(fn["name"], body, LS.insert_call(fn["name"], []) if fn["kind"] != "operator" else ""))
        root.appendRow(fn_root)
        id_root = self._item("Identifiers")
        for fam in ref.data["families"]:
            fr = self._item(fam["title"])
            for ent in fam["identifiers"]:
                line = LS.identifier_line(ent["name"], ref) if fam["kind"] == "controller" else f"{ent['name']} = {ent['index']}"
                fr.appendRow(self._item(ent["name"], f"<p><code>{html.escape(line)}</code></p><p>{html.escape(ent['description'])}</p>",
                                        ent["name"]))
            id_root.appendRow(fr)
        root.appendRow(id_root)
        c_root = self._item("Constants")
        groups = {}
        for name, c in ref.constants.items():
            g = groups.get(c["group"])
            if g is None:
                g = groups[c["group"]] = self._item(c["group"] or "other")
                c_root.appendRow(g)
            g.appendRow(self._item(name, f"<p><code>{name} = {c['value']}</code></p><p>{html.escape(c['description'])}</p>", name))
        root.appendRow(c_root)
        l_root = self._item("Language")
        for sec in ref.data["language"]:
            l_root.appendRow(self._item(sec["title"], f"<h3>{html.escape(sec['title'])}</h3><pre style='white-space: pre-wrap'>"
                                        f"{html.escape(sec['text'])}</pre>"))
        root.appendRow(l_root)

    def _filter(self, text):
        self.proxy.setFilterFixedString(text)
        if text:
            self.tree.expandAll()
        else:
            self.tree.collapseAll()

    def _show(self, idx, _prev=None):
        self.doc.setHtml(self.proxy.data(idx, Qt.ItemDataRole.UserRole) or "")

    def _insert(self, idx):
        text = self.proxy.data(idx, Qt.ItemDataRole.UserRole + 2)
        if text:
            self.insert.emit(text)


# --- recorder (8.5) ---------------------------------------------------------------------------------

class RecorderPanel(QWidget):
    recording = Signal(bool)
    insert = Signal(str)
    replay = Signal(str)          # preview script

    def __init__(self, parent=None):
        super().__init__(parent)
        from .recorder import Options, Recorder
        self.Options = Options
        self.rec = Recorder()
        self.active = False
        self.fam = QComboBox()
        for f, label in (("xb1", "XB1 names"), ("ps4", "PS4 names"), ("ps5", "PS5 names")):
            self.fam.addItem(label, f)
        self.names = QCheckBox("Use names (not numbers)")
        self.names.setChecked(True)
        self.sticks = QCheckBox("Include sticks")
        self.sticks.setChecked(True)
        self.trim = QCheckBox("Trim idle start/end")
        self.trim.setChecked(True)
        from PySide6.QtWidgets import QSpinBox
        self.thr = QSpinBox()
        self.thr.setRange(1, 100)
        self.thr.setValue(5)
        self.thr.setSuffix(" stick threshold")
        self.res = QSpinBox()
        self.res.setRange(1, 100)
        self.res.setValue(1)
        self.res.setSuffix(" trigger step")
        self.name = QLineEdit("Recorded")
        self.name.setPlaceholderText("combo name")
        grid = QGridLayout()
        grid.addWidget(self.fam, 0, 0)
        grid.addWidget(self.name, 0, 1)
        grid.addWidget(self.names, 1, 0)
        grid.addWidget(self.sticks, 1, 1)
        grid.addWidget(self.trim, 2, 0)
        grid.addWidget(self.thr, 2, 1)
        grid.addWidget(self.res, 3, 1)
        self.btn = QPushButton("● Record")
        self.btn.setObjectName("primary")
        self.btn.clicked.connect(self.toggle)
        self.ins = QPushButton("Insert into editor")
        self.ins.clicked.connect(lambda: self.insert.emit(self.text()))
        self.play = QPushButton("Replay")
        self.play.setToolTip("Runs the recorded combo on the virtual pad once (replaces the running script)")
        self.play.clicked.connect(lambda: self.replay.emit(self.rec.preview_script()))
        self.clr = QPushButton("Clear")
        self.clr.setToolTip("Remove the recording and its text")
        self.clr.clicked.connect(self.clear)
        row = QHBoxLayout()
        row.addWidget(self.btn)
        row.addStretch(1)
        row.addWidget(self.clr)
        row.addWidget(self.play)
        row.addWidget(self.ins)
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)
        self.status = QLabel("Select a controller, then press Record.")
        self.status.setObjectName("muted")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addLayout(grid)
        lay.addLayout(row)
        lay.addWidget(self.out, 1)
        lay.addWidget(self.status)
        for w in (self.fam, self.names, self.sticks, self.trim, self.thr, self.res, self.name):
            sig = getattr(w, "currentIndexChanged", None) or getattr(w, "toggled", None) \
                or getattr(w, "valueChanged", None) or getattr(w, "textChanged")
            sig.connect(self._opts_changed)
        self._dirty = False
        self.timer = QTimer(self)
        self.timer.setInterval(100)          # text refresh while recording (10 Hz)
        self.timer.timeout.connect(self._render)
        self._opts_changed()

    def options(self):
        name = "".join(ch for ch in self.name.text() if ch.isascii() and (ch.isalnum() or ch == "_")) or "Recorded"
        if name[0].isdigit():
            name = "_" + name
        if name in RESERVED:                     # `combo main` doesn't compile (Phase 10 GUI #7)
            name += "_"
        return self.Options(family=self.fam.currentData(), names=self.names.isChecked(), sticks=self.sticks.isChecked(),
                            stick_threshold=self.thr.value(), trigger_resolution=self.res.value(),
                            trim=self.trim.isChecked(), name=name)

    def _opts_changed(self, *_):
        # Quantizing options apply to new frames; naming options re-render at once.
        self.rec.opts = self.options()
        self._render()

    def set_family(self, fam):
        k = self.fam.findData(fam)
        if k >= 0 and not self.active:
            self.fam.setCurrentIndex(k)

    def toggle(self):
        self.active = not self.active
        if self.active:
            self.rec.reset()
            self.rec.opts = self.options()
            self.btn.setText("■ Stop")
            self.status.setText("Recording… press Stop when done.")
            self.timer.start()
        else:
            self.rec.finish()
            self.btn.setText("● Record")
            self.timer.stop()
            self.status.setText(f"{len(self.rec.trimmed())} steps recorded.")
        self.recording.emit(self.active)
        self._render()

    def clear(self):
        """Throw the recording away (not while recording)."""
        if self.active:
            return
        self.rec.reset()
        self.out.clear()
        self.status.setText("Cleared. Press Record to start again.")
        self._render()

    def stop_lost(self, why):
        if self.active:
            self.toggle()
            self.status.setText(f"Recording stopped: {why}.")

    def on_frame(self, f):
        if self.active and "input" in f:
            tick_ms = f.get("vm", {}).get("tick_ms") if isinstance(f.get("vm"), dict) else None
            self.rec.feed(f["ticks"], f["input"], tick_ms, f.get("t_us"))
            self._dirty = True

    def text(self):
        return self.rec.combo()

    def _render(self):
        have = not self.active and bool(self.rec.trimmed())     # nothing to replay/insert: a stray key does nothing
        self.play.setEnabled(have)
        self.ins.setEnabled(have)
        self.clr.setEnabled(have)
        if self._dirty or not self.active:
            self._dirty = False
            live = self.rec.tail_text() if self.active else (self.rec.combo() if have else "")   # nothing recorded: empty
            self.out.setPlainText(live)
            self.out.verticalScrollBar().setValue(self.out.verticalScrollBar().maximum())
