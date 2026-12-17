"""The daemon moves its virtual pad to slot 1 when that frees up, but never re-plugs in a loop when
Windows keeps slot 1 for a wireless receiver whose controller is merely off."""
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows daemon")

from gpcwindowsd.win import daemon as D  # noqa: E402


class FakePad:
    def __init__(self, index):
        self.index = index
        self.rumble = (0, 0)

    def close(self):
        pass

    def write(self, state):
        pass


def _daemon(monkeypatch, connected, next_index):
    d = D.Daemon(standalone=True)
    d.log = lambda msg: None
    d.output = FakePad(1)
    made = []

    def vigem():
        made.append(1)
        return FakePad(next_index[0])
    monkeypatch.setattr(D, "ViGEm", vigem)
    monkeypatch.setattr(D.xinput, "connected", lambda: list(connected))
    return d, made


def test_moves_to_slot_1_when_it_is_really_free(monkeypatch):
    d, made = _daemon(monkeypatch, connected=[1], next_index=[0])
    d._reclaim_first_slot()
    assert made == [1] and d.output.index == 0


def test_does_not_replug_again_while_the_receiver_keeps_slot_1(monkeypatch):
    conn = [1]
    d, made = _daemon(monkeypatch, connected=conn, next_index=[1])     # Windows hands back slot 2 again
    d._reclaim_first_slot()
    for _ in range(20):                                                 # 5 s of 250 ms checks
        d._reclaim_first_slot()
    assert len(made) == 1                                               # one try, not one every check
    conn.clear()                                                        # receiver unplugged: things changed
    conn.append(1)
    conn.insert(0, 3)
    d._reclaim_first_slot()
    assert len(made) == 2


def test_unknown_virtual_slot_hides_every_pad_until_found(monkeypatch):
    # After a failed slot detection the daemon must not take its own pad for the controller.
    d = D.Daemon(standalone=True)
    d.log = lambda msg: None

    class Lost(FakePad):
        def locate(self, timeout=0.3):
            return None
    d.output = Lost(None)
    monkeypatch.setattr(D.xinput, "connected", lambda: [0, 1])
    assert d._real_slots() == []

    class Found(FakePad):
        def locate(self, timeout=0.3):
            self.index = 0
            return 0
    d.output = Found(None)
    assert d._real_slots() == [1]
