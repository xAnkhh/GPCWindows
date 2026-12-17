from types import SimpleNamespace

import pytest

from gpcwindowsd.win import daemon as D
from tests.win.test_reclaim import FakePad


class Reply:
    def finish_reply(self, **data):
        self.reply(**data)

    def reply(self, **data):
        self.data = data


def test_reclaim_failure_can_retry_same_controller(monkeypatch):
    d = D.Daemon(standalone=True)
    d.output = FakePad(1)
    d.pad = SimpleNamespace(slot=2, rumble=lambda *a: None)
    d.active = ("xinput:2", "xbox360")
    monkeypatch.setattr(D.xinput, "connected", lambda: [1, 2])
    def fail():
        raise RuntimeError("driver unavailable")
    monkeypatch.setattr(D, "ViGEm", fail)
    d._reclaim_first_slot()
    assert d.output is None and d.active is None and d.pad is None
    with pytest.raises(RuntimeError):
        d.op_select(Reply(), {"controller": "xinput:2"})
    monkeypatch.setattr(D, "ViGEm", lambda: FakePad(0))
    monkeypatch.setattr(D.xinput, "Pad", lambda slot: SimpleNamespace(slot=slot, poll=lambda _: (True, True)))
    c = Reply()
    d.op_select(c, {"controller": "xinput:2"})
    assert c.data["ok"] and d.active and d.output.index == 0


def test_unplug_pause_resume_release(monkeypatch):
    now = [0.]
    d = D.Daemon(standalone=True, clock=lambda: now[0])
    d.active = ("xinput:2", "xbox360")
    d.op_run(Reply(), d.compile({"source": "main { }"}))
    d._tick(4)
    assert d.snap_r.read()["overruns"] == 3
    monkeypatch.setattr(d, "_real_slots", lambda: [3])
    d._lose()
    snap = d.snap_r.read()
    assert snap["paused"] and not snap["pad"]
    now[0] = 60.
    d._try_resume()
    assert d.lost and d.pad is None
    monkeypatch.setattr(d, "_real_slots", lambda: [2, 3])
    monkeypatch.setattr(D.xinput, "Pad", lambda slot: SimpleNamespace(slot=slot, rumble=lambda *a: None))
    d._try_resume()
    d._tick(1)
    assert d.program.rtime == D.BASE_TICK_MS and not d.lost
    d._stop_pad()
    assert d.script["state"] == "loaded" and not d.snap_r.read()["running"]


def test_output_failure_does_not_leave_active_pad():
    d = D.Daemon(standalone=True)
    d.active = ("xinput:2", "xbox360")
    d.pad = SimpleNamespace(slot=2, rumble=lambda *a: None, poll=lambda _: (True, True))
    closed = []
    def fail(_):
        raise OSError("driver disconnected")
    d.output = SimpleNamespace(write=fail, close=lambda: closed.append(True), rumble=(0, 0))
    d._reclaim_at = 10
    d._engine(0)
    assert closed == [True] and d.output is None and d.active is None
    assert not d.snap_r.read()["pad"]


def test_disconnected_initial_poll_never_selects(monkeypatch):
    d = D.Daemon(standalone=True)
    d.output = FakePad(0)
    monkeypatch.setattr(d, "_real_slots", lambda: [2])
    monkeypatch.setattr(D.xinput, "Pad", lambda slot: SimpleNamespace(poll=lambda _: (False, False)))
    with pytest.raises(RuntimeError):
        d.op_select(Reply(), {"controller": "xinput:2"})
    assert d.active is None and d.pad is None


def test_failed_replacement_vm_keeps_current_program(monkeypatch):
    d = D.Daemon(standalone=True)
    d.active = ("xinput:2", "xbox360")
    d.op_run(Reply(), d.compile({"source": "main { }"}))
    old = d.program
    def fail(*args, **kwargs):
        raise RuntimeError("VM unavailable")
    monkeypatch.setattr(D, "VM", fail)
    with pytest.raises(RuntimeError):
        d.op_run(Reply(), d.compile({"source": "main { }"}))
    assert d.program is old and old is not None
