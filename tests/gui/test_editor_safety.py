import json
import time

import pytest
from PySide6.QtWidgets import QFileDialog
from PySide6.QtTest import QTest

from tests.gui.test_session_guide import FakeClient, _window, _close, env  # noqa: F401


@pytest.fixture
def window(env):
    w = _window(env[0], FakeClient())
    yield w
    _close(w)


def test_invalid_snapshot_aborts_save_close_and_run(window, tmp_path, monkeypatch):
    ed = window.editor
    path = tmp_path / "Test Folder é.gpc"
    path.write_text("original")
    doc = ed.open_path(str(path))
    ed._ever_ready = ed.page_ready = True
    doc.text, doc.version = "old mirror", 4
    callbacks = []
    monkeypatch.setattr(ed, "run_js", lambda _, cb: callbacks.append(cb))
    results = []
    ed.save(doc, callback=results.append)
    callbacks[0](None)
    callbacks[0](json.dumps({doc.uri: [5, "late"]}))
    ed.close_tab(ed._index(doc.uri), results.append)
    callbacks[1]("{}")
    window.run()
    callbacks[2](json.dumps({doc.uri: [3, "obsolete"]}))
    window.close()
    callbacks[3]("bad")
    assert not window._close_pending and not ed._closing
    assert path.read_text() == "original" and doc.dirty and ed.current() is doc
    assert results == [False, False] and not window.client.sent


def test_save_as_keeps_distinct_models_and_protects_open_destination(window, tmp_path, monkeypatch):
    ed = window.editor
    a, b = tmp_path / "a.gpc", tmp_path / "b.gpc"
    a.write_text("original")
    sentinel = tmp_path / "b.gpc.zl-tmp"
    sentinel.write_text("unrelated")
    doc = ed.open_path(str(a))
    ed._ever_ready = ed.page_ready = True
    monkeypatch.setattr(ed, "run_js", lambda _, cb: cb(json.dumps({
        d.uri: [5, "edited" if d is doc else d.text] for d in ed.docs.values()})))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(b), ""))
    results = []
    ed.save(doc, True, results.append)
    other = ed.open_path(str(a))
    assert other.uri != doc.uri and len(ed.docs) == 2
    ed.save(other, True, results.append)
    assert results == [True, False]
    assert b.read_text() == "edited" and a.read_text() == "original"
    assert sentinel.read_text() == "unrelated"
    ed._changed(doc.uri, 3, "old")
    assert doc.text == "edited"


def test_invalid_numeric_settings_recover(env):
    from gpcwindows.gui.dialogs import SettingsDialog
    settings = env[0]
    for key in ("bits", "refresh_hz", "font_size"):
        settings.setValue(key, "invalid")
    w = _window(settings, FakeClient())
    try:
        dialog = SettingsDialog(settings, w)
        assert dialog.rate.value() == 60 and dialog.font_size.value() == 13
        assert w.editor.bits == dialog.bits.currentData() == 32
        assert w.editor.editor_options()["fontSize"] == 13
    finally:
        _close(w)


def test_external_edit_and_large_draft(window, tmp_path):
    ed = window.editor
    path = tmp_path / "script.gpc"
    path.write_bytes(b"original")
    doc = ed.open_path(str(path))
    doc.text = "x" * (1 + (1 << 20))
    path.write_bytes(b"external")
    with pytest.raises(OSError, match="changed"):
        ed._write_file(str(path), doc)
    target = tmp_path / "draft.gpc"
    ed._write_file(str(target), doc)
    assert target.read_bytes() == doc.text.encode() and path.read_bytes() == b"external"


def test_run_reply_after_stop_cannot_change_last_loaded(window):
    doc = window.editor.new_document()
    doc.path = "old.gpc"
    callbacks = []
    window._send_run(window._press(), doc, lambda cb: callbacks.append(cb) or True,
                     (doc.text, window.editor.bits, doc.path))
    window.stop()
    callbacks[0]({"ok": True, "state": "running"})
    assert not window.settings.contains("last_loaded") and "run" not in window._busy


def test_real_monaco_edit_round_trip(window, tmp_path):
    ed = window.editor
    path = tmp_path / "My Script é.gpc"
    path.write_bytes(b"main { }")
    doc = ed.open_path(str(path))
    def until(check):
        end = time.monotonic() + 10
        while not check() and time.monotonic() < end:
            QTest.qWait(20)
        assert check()
    until(lambda: ed.page_ready)
    ed.replace_all(doc, "main { /* new */ }")
    until(lambda: doc.dirty)
    results = []
    ed.save(doc, callback=results.append)
    until(lambda: bool(results))
    assert results == [True] and path.read_bytes() == b"main { /* new */ }"


def test_closing_windows_client_never_kills_shared_service():
    from gpcwindows.gui.client import DaemonClient
    from gpcwindowsd.control.lifetime import Lifetime
    life = Lifetime()
    life.hello(1, "gui")
    life.hello(2, "gui")
    client = DaemonClient()
    client.proc = object()  # trying to wait/terminate would fail
    client.close()
    life.goodbye(1)
    assert not life.should_exit()
    life.goodbye(2)
    assert life.should_exit()


def test_timeout_fails_every_callback_and_resets_queue():
    from gpcwindows.gui.client import DaemonClient
    from tests.win.test_service_safety import Socket
    client = DaemonClient()
    client.sock = Socket()
    client.hello = {"ok": True}
    replies = []
    client.request("status", lambda _: 1 / 0)
    client.request("devices", replies.append)
    client._reply_timeout()
    assert not client.pending and not client.is_connected and not client.reply_timer.isActive()
    assert replies == [{"ok": False, "error": "disconnected"}]
    client.close()
