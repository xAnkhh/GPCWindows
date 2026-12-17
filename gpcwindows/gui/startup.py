"""Startup guide: walks the player through getting the controller order right, then says when ready.

Games pick their controller when they start, and on Windows XInput hands out slots in the order pads
connect, so the virtual pad has to be there before the real one. The guide follows the daemon's state
(status and device polls from the main window) and ticks the steps off by itself; the player only acts.

On Linux the pad is grabbed exclusively, so no replug is needed: close the game, connect the pad, ready.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

IS_WIN = sys.platform == "win32"
APP = "GPCWindows" if IS_WIN else "GPCLinux"

PENDING, ACTIVE, DONE = "pending", "active", "done"
MARK = {PENDING: "○", ACTIVE: "➜", DONE: "✓"}


def _slot_warning(dev: dict) -> bool:
    return any(n.get("level") == "warn" for n in dev.get("notices") or [])


class StartupGuide(QDialog):
    dont_show = Signal(bool)          # the "show at start" choice changed

    def __init__(self, parent=None, script_name: str | None = None, show_at_start: bool = True):
        super().__init__(parent)
        self.setWindowTitle(f"Get ready — {APP}")
        self.setModal(False)
        self.setMinimumWidth(520)
        self.connected = False
        self.saw_no_pad = False          # the controller was off/unplugged at some point (Windows)
        self.ready = False
        self._ready_once = False

        if IS_WIN:
            steps = [
                ("game", "Close your game",
                 "Games choose their controller when they start. Close it now; start it again at the end."),
                ("service", f"Starting {APP}'s virtual controller", "This takes a few seconds."),
                ("off", "Turn your controller off, or unplug its cable",
                 "Windows numbers controllers in the order they connect. The virtual controller has to be first."),
                ("on", "Turn your controller back on, or plug it back in",
                 f"{APP} picks it up by itself."),
            ]
        else:
            steps = [
                ("game", "Close your game",
                 "A game that is already running may have opened the controller before GPCLinux took it."),
                ("service", "Starting GPCLinux's virtual controller", "This takes a few seconds."),
                ("on", "Plug in or turn on your controller", "GPCLinux picks it up by itself."),
            ]
        self.steps = {}
        lay = QVBoxLayout(self)
        intro = QLabel("Follow these steps once each time you open " + APP + ". They tick off by themselves.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        for key, title, hint in steps:
            row = QHBoxLayout()
            mark = QLabel(MARK[PENDING])
            mark.setFixedWidth(22)
            mark.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
            text = QLabel(f"<b>{title}</b><br><span style='opacity:0.75'>{hint}</span>")
            text.setWordWrap(True)
            text.setTextFormat(Qt.TextFormat.RichText)
            row.addWidget(mark)
            row.addWidget(text, 1)
            lay.addLayout(row)
            self.steps[key] = (mark, text)
        self.script = QLabel()
        self.script.setWordWrap(True)
        self.script.setObjectName("muted")
        self.set_script(script_name)
        lay.addWidget(self.script)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        f = self.status.font()
        f.setPointSizeF(f.pointSizeF() * 1.25)
        f.setBold(True)
        self.status.setFont(f)
        lay.addWidget(self.status)
        bottom = QHBoxLayout()
        self.show_box = QCheckBox("Show this guide when " + APP + " starts")
        self.show_box.setChecked(show_at_start)
        self.show_box.toggled.connect(self.dont_show.emit)
        self.done_btn = QPushButton("Close")
        self.done_btn.clicked.connect(self.accept)
        bottom.addWidget(self.show_box)
        bottom.addStretch(1)
        bottom.addWidget(self.done_btn)
        lay.addLayout(bottom)
        self.update_state(False, {}, [])

    def set_script(self, name: str | None):
        self.script.setText(f"Your last script, <b>{name}</b>, is loaded and runs as soon as the controller is in."
                            if name else "")
        self.script.setVisible(bool(name))

    def _set(self, key, state):
        if key in self.steps:
            mark, text = self.steps[key]
            mark.setText(MARK[state])
            text.setEnabled(state != PENDING)

    def update_state(self, connected: bool, status: dict, devices: list):
        """Called on every status/devices refresh of the main window."""
        self.connected = connected
        active = status.get("active") if connected else None
        lost = bool(status.get("lost"))
        pads = devices if connected else []
        if connected and not pads:
            self.saw_no_pad = True
        in_use = next((d for d in pads if d.get("id") == active), None)
        # Ready: a real controller is in use, present, and (Windows) behind the virtual pad.
        ready = bool(in_use) and not lost and not (IS_WIN and _slot_warning(in_use))
        self.ready = ready

        # Closing the game can't be seen from here: it counts as done once the player moves on.
        self._set("game", DONE if (ready or (IS_WIN and self.saw_no_pad)) else ACTIVE)
        self._set("service", DONE if connected else ACTIVE)
        if IS_WIN:
            if ready or self.saw_no_pad:
                self._set("off", DONE)
                self._set("on", DONE if ready else ACTIVE)
            else:
                self._set("off", ACTIVE if connected else PENDING)
                self._set("on", PENDING)
        else:
            self._set("on", DONE if ready else (ACTIVE if connected else PENDING))

        if not connected:
            self.status.setText(f"Starting {APP}…")
            self.status.setStyleSheet("")
        elif ready:
            self.status.setText("✓ Ready — start your game now.")
            self.status.setStyleSheet("color: #2ea043;")
            self.done_btn.setText("Start playing")
            self.done_btn.setObjectName("primary")
            if not self._ready_once:
                self._ready_once = True
                _beep()
        elif IS_WIN and in_use and _slot_warning(in_use):
            self.status.setText("Your controller is ahead of the virtual one. Turn it off for 2 seconds "
                                "and on again (or unplug and replug it).")
            self.status.setStyleSheet("color: #d29922;")
        else:
            self.status.setText("Waiting for your controller…")
            self.status.setStyleSheet("")
        self.done_btn.style().unpolish(self.done_btn)
        self.done_btn.style().polish(self.done_btn)


def _beep():
    from PySide6.QtWidgets import QApplication
    QApplication.beep()
