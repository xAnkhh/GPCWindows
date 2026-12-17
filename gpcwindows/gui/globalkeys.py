"""System-wide hotkeys and recording feedback (user request, D-052).

Global keys work while a game has focus. They go through KDE's KGlobalAccel service over D-Bus,
the same way KDE apps register theirs: they appear in System Settings > Shortcuts > GPCWindows, where
the keys can be changed, and they are set inactive when GPCWindows closes, so they do nothing while
it isn't running. setShortcut goes through busctl (it needs a uint32 argument, and PySide6 sends
every int as int32). The xdg-desktop-portal GlobalShortcuts route needs an a(sa{sv}) argument that
PySide6's QtDBus can't build (it aborts in libdbus), so non-KDE desktops get no global keys; the
window keys still work there, and the log says so once.

Feedback: a short sound (pw-play / paplay / canberra-gtk-play, whichever exists) and a desktop
notification (notify-send) when recording starts and stops.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

from PySide6.QtCore import SLOT, QKeyCombination, QObject, QProcess, Qt, Signal, Slot
from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage
from PySide6.QtGui import QKeySequence

COMPONENT = "gpcwindows"
FRIENDLY = "GPCWindows"
SERVICE = "org.kde.kglobalaccel"
PATH = "/kglobalaccel"
IFACE = "org.kde.KGlobalAccel"
COMPONENT_IFACE = "org.kde.kglobalaccel.Component"
SET_PRESENT, NO_AUTOLOADING, IS_DEFAULT = 2, 4, 8   # KGlobalAccel::SetShortcutFlag

M, A, S = Qt.KeyboardModifier.MetaModifier, Qt.KeyboardModifier.AltModifier, Qt.KeyboardModifier.ShiftModifier
# (id, text, default key). Meta+Alt+F-keys: free on a stock Plasma 6, and they mirror the window keys.
ACTIONS = [
    ("record", "Start/stop recording", QKeyCombination(M | A, Qt.Key.Key_F10)),
    ("replay", "Replay recording", QKeyCombination(M | A, Qt.Key.Key_F11)),
    ("clear", "Clear recording", QKeyCombination(M | A, Qt.Key.Key_F12)),
    ("run", "Run script", QKeyCombination(M | A, Qt.Key.Key_F5)),
    ("stop", "Stop script", QKeyCombination(M | A, Qt.Key.Key_F6)),
]

SOUNDS = "/usr/share/sounds/freedesktop/stereo"
START_SOUND = f"{SOUNDS}/message-new-instant.oga"
STOP_SOUND = f"{SOUNDS}/complete.oga"
PLAYERS = (("pw-play", []), ("paplay", []), ("canberra-gtk-play", ["-f"]))


class GlobalKeys(QObject):
    """Registers ACTIONS with KGlobalAccel; `activated(id)` fires on a key press anywhere."""
    activated = Signal(str)

    def __init__(self, bus: QDBusConnection | None = None, actions=ACTIONS, parent=None):
        super().__init__(parent)
        self.bus = bus if bus is not None else QDBusConnection.sessionBus()
        self.actions = actions
        self.keys: dict[str, list[int]] = {}       # id -> keys KDE actually assigned
        self.active = False
        self.error = ""

    def _ident(self, aid, text):
        return [COMPONENT, aid, FRIENDLY, text]

    def start(self) -> bool:
        if not self.bus.isConnected():
            self.error = "no D-Bus session bus"
            return False
        iface = QDBusInterface(SERVICE, PATH, IFACE, self.bus)
        if not iface.isValid():
            self.error = "global keys need KDE Plasma (KGlobalAccel is not running)"
            return False
        for aid, text, key in self.actions:
            ident = self._ident(aid, text)
            msg = iface.call("doRegister", ident)
            if msg.type() == QDBusMessage.MessageType.ErrorMessage:
                self.error = msg.errorMessage()
                return False
            try:
                self.set_shortcut(ident, key.toCombined(), IS_DEFAULT)                  # the default keys
                self.keys[aid] = self.set_shortcut(ident, key.toCombined(), SET_PRESENT)  # stored keys win
            except (OSError, ValueError, subprocess.SubprocessError) as ex:
                self.error = f"setShortcut failed: {ex}"
                return False
        reply = iface.call("getComponent", COMPONENT)
        if reply.type() == QDBusMessage.MessageType.ErrorMessage or not reply.arguments():
            self.error = reply.errorMessage() or "no component"
            return False
        path = reply.arguments()[0]
        path = path.path() if hasattr(path, "path") else str(path)
        if not self.bus.connect(SERVICE, path, COMPONENT_IFACE, "globalShortcutPressed",
                                self, SLOT("_pressed(QString,QString,qlonglong)")):
            self.error = "could not listen for key presses"
            return False
        self.active = True
        return True

    @staticmethod
    def set_shortcut(ident: list, key: int, flags: int) -> list[int]:
        """KGlobalAccel.setShortcut(as, ai, u). Through busctl: PySide6 marshals every Python int as
        int32, and the 'u' flags argument must be uint32 (KDE rejects the call otherwise)."""
        r = subprocess.run(["busctl", "--user", "--json=short", "call", SERVICE, PATH, IFACE, "setShortcut",
                            "asaiu", str(len(ident)), *ident, "1", str(key), str(flags)],
                           capture_output=True, text=True, timeout=5)
        if r.returncode != 0:
            raise ValueError((r.stderr or r.stdout).strip())
        data = json.loads(r.stdout or "{}").get("data") or [[]]
        return [int(v) for v in data[0]]

    @Slot(str, str, "qlonglong")
    def _pressed(self, component, action, _timestamp):
        if component == COMPONENT and any(action == a for a, _, _ in self.actions):
            self.activated.emit(action)

    def stop(self):
        """Leave the keys registered (the user's choices stay) but inactive while GPCWindows is closed."""
        if not self.active:
            return
        self.active = False
        iface = QDBusInterface(SERVICE, PATH, IFACE, self.bus)
        if iface.isValid():
            for aid, text, _ in self.actions:
                iface.call("setInactive", self._ident(aid, text))

    def describe(self) -> str:
        """'Start/stop recording: Meta+Alt+F10, …' with the keys KDE assigned."""
        out = []
        for aid, text, _ in self.actions:
            ks = [QKeyCombination.fromCombined(k) for k in self.keys.get(aid, []) if k]
            out.append(f"{text}: {', '.join(QKeySequence(k).toString() for k in ks) or 'none'}")
        return "; ".join(out)


def _quiet() -> bool:
    """No sounds or popups in tests / headless runs."""
    return os.environ.get("QT_QPA_PLATFORM") == "offscreen" or bool(os.environ.get("GPCWINDOWS_QUIET"))


def play(path: str) -> bool:
    if _quiet() or not os.path.exists(path):
        return False
    for exe, extra in PLAYERS:
        if shutil.which(exe):
            return _detached(exe, [*extra, path])
    return False


def notify(summary: str, body: str = "") -> bool:
    if _quiet() or not shutil.which("notify-send"):
        return False
    args = ["-a", FRIENDLY, "-i", "media-record", "-t", "2500", "-h", "string:x-canonical-private-synchronous:gpcwindows-rec",
            summary]
    if body:
        args.append(body)
    return _detached("notify-send", args)


def _detached(exe: str, args: list) -> bool:
    r = QProcess.startDetached(exe, args)          # PySide6 returns (ok, pid)
    return bool(r[0] if isinstance(r, tuple) else r)
