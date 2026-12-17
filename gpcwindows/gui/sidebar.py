"""Icon rail down the left edge and the header strip of each side panel.

The panels stay QDockWidgets (streams, shortcuts and the View menu still work on docks); the rail just shows
one side panel at a time, and clicking the open panel's icon collapses it.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QToolBar, QToolButton, QWidget

from . import winstyle


class PanelHeader(QWidget):
    """Replaces a side dock's title bar: PANEL NAME on the left, a close button on the right."""

    def __init__(self, dock):
        super().__init__(dock)
        self.setObjectName("panelhead")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(30)
        self.label = QLabel(dock.windowTitle().upper())
        self.close_btn = QToolButton()
        self.close_btn.setToolTip(f"Hide {dock.windowTitle()}")
        self.close_btn.setIconSize(QSize(10, 10))
        self.close_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_btn.clicked.connect(dock.hide)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 6, 0)
        lay.addWidget(self.label)
        lay.addStretch(1)
        lay.addWidget(self.close_btn)

    def set_theme(self, t: dict):
        self.close_btn.setIcon(winstyle.glyph_icon(winstyle.GLYPHS["close"], t["muted"], size=12, active=t["text"]))


class Rail(QToolBar):
    def __init__(self, parent):
        super().__init__("Panels", parent)
        self.setObjectName("rail")
        self.setMovable(False)
        self.setFloatable(False)
        self.setOrientation(Qt.Orientation.Vertical)
        self.setIconSize(QSize(20, 20))
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.toggleViewAction().setVisible(False)
        self.items: list[tuple[QAction, str]] = []
        self._spacer = None

    def add_panel(self, dock, glyph: str, slot, keys: str = ""):
        """An icon that opens `dock` (slot(dock) decides how); it stays checked while the dock is open."""
        a = QAction(dock.windowTitle(), self)
        a.setCheckable(True)
        a.setChecked(not dock.isHidden())
        a.setToolTip(f"{dock.windowTitle()} ({keys})" if keys else dock.windowTitle())
        a.triggered.connect(lambda _=False: (slot(dock), a.setChecked(not dock.isHidden())))
        dock.toggleViewAction().toggled.connect(a.setChecked)
        self.addAction(a)
        self.items.append((a, glyph))
        return a

    def add_bottom(self, text: str, glyph: str, slot, keys: str = ""):
        """An icon pinned to the bottom of the rail (Settings)."""
        if self._spacer is None:
            self._spacer = QWidget()
            self._spacer.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
            self.addWidget(self._spacer)
        a = QAction(text, self)
        a.setToolTip(f"{text} ({keys})" if keys else text)
        a.triggered.connect(slot)
        self.addAction(a)
        self.items.append((a, glyph))
        return a

    def set_theme(self, t: dict):
        for a, glyph in self.items:
            a.setIcon(winstyle.glyph_icon(winstyle.GLYPHS[glyph], t["muted"], on=t["text"], active=t["text"], size=22))
