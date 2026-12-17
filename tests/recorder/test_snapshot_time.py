"""The snapshot carries a monotonic timestamp (t_us) and counts skipped ticks (advance): the recorder
times combo steps from them, not from a count of snapshots."""
import mmap
import time

from gpcwindowsd.devices.inputstate import InputState
from gpcwindowsd.engine import snapshot as S


class _Local(S.Reader):
    def __init__(self, mm):
        self.mm = mm


def _pair():
    mm = mmap.mmap(-1, S.SIZE)
    return S.Writer(mm), _Local(mm)


def test_timestamp_is_monotonic_and_in_microseconds():
    w, r = _pair()
    w.write(InputState(), InputState())
    a = r.read()["t_us"]
    time.sleep(0.02)
    w.write(InputState(), InputState())
    b = r.read()["t_us"]
    assert 15_000 <= b - a <= 500_000


def test_advance_counts_missed_ticks():
    w, r = _pair()
    w.write(InputState(), InputState())
    w.write(InputState(), InputState(), advance=4)           # three timer expirations were missed
    assert r.read()["ticks"] == 5


def test_default_advance_is_one_and_never_zero():
    w, r = _pair()
    w.write(InputState(), InputState(), advance=0)
    assert r.read()["ticks"] == 1
