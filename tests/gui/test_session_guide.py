"""Session restore, loading the last script at start, and the startup guide (no daemon, no devices)."""
import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--renderer-process-limit=1 --disable-extensions")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QObject, QSettings, Qt, Signal  # noqa: E402

from gpcwindows.gui.editor import register_scheme  # noqa: E402

register_scheme()
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

APP = QApplication.instance() or QApplication([])


class FakeClient(QObject):
    connected = Signal(dict)
    disconnected = Signal(str)
    event = Signal(dict)
    frame = Signal(dict)
    log = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.is_connected = False
        self.sent = []
        self.status = {"active": None, "lost": False, "script": None}
        self.devices = []

    def start(self):
        pass

    def request(self, op, callback=None, **fields):
        self.sent.append((op, fields))
        if callback is not None:
            r = {"ok": True}
            if op == "status":
                r.update(self.status)
            elif op == "devices":
                r["devices"] = self.devices
            elif op == "run":
                r.update(state="loaded", name=fields.get("name"), diagnostics=[])
            callback(r)
        return True

    def script_request(self, op, source, name, bits, path=None, callback=None):
        return self.request(op, callback, name=name, source=source, bits=bits)

    def subscribe(self, streams, rate_hz):
        pass

    def close(self, goodbye=True):
        pass

    def connect_now(self, spawn=True):
        pass


def pump(n=20):
    for _ in range(n):
        APP.processEvents()


@pytest.fixture
def env(tmp_path, monkeypatch):
    for kind in ("question", "warning", "information", "critical"):
        monkeypatch.setattr(QMessageBox, kind, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    settings = QSettings(str(tmp_path / "zw.ini"), QSettings.Format.IniFormat)
    files = {}
    for name in ("a.gpc", "b.gpc", "gone.gpc"):
        p = tmp_path / name
        p.write_text(f"// {name}\nmain {{ }}\n", encoding="utf-8")
        files[name] = str(p)
    return settings, files


def _window(settings, client):
    from gpcwindows.gui.app import MainWindow
    w = MainWindow(settings=settings, client=client)
    return w


def _close(w):
    w._closing = True
    w.close()
    w.editor.release_web()
    w.deleteLater()
    pump()


def test_reopens_last_session_files_that_still_exist_and_focuses_the_last_run_script(env):
    settings, f = env
    settings.setValue("session_files", [f["a.gpc"], f["b.gpc"], f["gone.gpc"]])
    settings.setValue("session_current", f["b.gpc"])
    settings.setValue("last_loaded", f["a.gpc"])
    settings.setValue("startup_guide", "false")
    os.remove(f["gone.gpc"])
    client = FakeClient()
    w = _window(settings, client)
    w.start([])
    pump()
    assert sorted(w.editor.open_paths()) == sorted([f["a.gpc"], f["b.gpc"]])
    assert w.editor.current().path == f["a.gpc"]
    # connecting loads the last script once
    client.is_connected = True
    client.connected.emit({"ok": True, "protocol_version": "1.2"})
    pump(50)
    runs = [fields for op, fields in client.sent if op == "run"]
    assert len(runs) == 1 and runs[0]["name"] == "a.gpc"
    client.connected.emit({"ok": True, "protocol_version": "1.2"})     # a reconnect doesn't load it again
    pump(50)
    assert len([1 for op, _ in client.sent if op == "run"]) == 1
    _close(w)
    assert [p for p in settings.value("session_files")] == [f["a.gpc"], f["b.gpc"]]
    assert settings.value("session_current") == f["a.gpc"]


def test_load_last_off_keeps_the_session_but_does_not_run(env):
    settings, f = env
    settings.setValue("session_files", [f["a.gpc"], f["b.gpc"]])
    settings.setValue("session_current", f["b.gpc"])
    settings.setValue("last_loaded", f["a.gpc"])
    settings.setValue("load_last", "false")
    settings.setValue("startup_guide", "false")
    client = FakeClient()
    w = _window(settings, client)
    w.start([])
    pump()
    assert w.editor.current().path == f["b.gpc"]
    client.is_connected = True
    client.connected.emit({"ok": True})
    pump(50)
    assert not [1 for op, _ in client.sent if op == "run"]
    _close(w)


def test_no_session_gives_the_starter_script_and_the_guide_shows(env):
    settings, _ = env
    client = FakeClient()
    w = _window(settings, client)
    w.start([])
    pump()
    assert len(w.editor.docs) == 1 and w.editor.open_paths() == []
    assert w.guide is not None and w.guide.isVisible()
    _close(w)


def test_a_run_remembers_the_file_as_last_loaded(env):
    settings, f = env
    settings.setValue("startup_guide", "false")
    client = FakeClient()
    w = _window(settings, client)
    w.start([f["b.gpc"]])
    pump()
    client.is_connected = True
    client.connected.emit({"ok": True})
    pump()
    w.run()
    pump(50)
    assert settings.value("last_loaded") == f["b.gpc"]
    _close(w)


def test_guide_walks_to_ready_on_windows_order():
    from gpcwindows.gui import startup as S
    g = S.StartupGuide(script_name="aim.gpc")
    g.update_state(False, {}, [])
    assert "Starting" in g.status.text() and not g.ready
    warn = {"id": "xinput:0", "notices": [{"level": "warn", "text": "slot order"}]}
    g.update_state(True, {"active": "xinput:0"}, [warn])
    if S.IS_WIN:
        assert "ahead of the virtual one" in g.status.text() and not g.ready
    g.update_state(True, {"active": None}, [])                  # controller off: the virtual pad moves to slot 1
    assert not g.ready and "Waiting" in g.status.text()
    g.update_state(True, {"active": "xinput:1", "lost": False}, [{"id": "xinput:1", "notices": []}])
    assert g.ready and "Ready" in g.status.text() and g.done_btn.text() == "Start playing"
    assert "aim.gpc" in g.script.text()
    g.update_state(True, {"active": "xinput:1", "lost": True}, [{"id": "xinput:1", "notices": []}])
    assert not g.ready                                          # unplugged again
    g.deleteLater()
