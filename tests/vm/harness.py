"""Run compiled GPC in the VM with a fake clock and scripted input (no devices)."""
from gpcwindows.gpc import compile_source
from gpcwindowsd.devices.normalize import val_to_raw_axis, val_to_raw_trigger
from gpcwindowsd.devices.inputstate import InputState
from gpcwindowsd.vm import VM, Host
from gpcwindowsd.devices import indices as I


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class Rig:
    """rig = Rig(src); rig.hold(I.A); rig.tick(n); rig.out(I.RT); rig.trace(1)"""

    def __init__(self, src: str, bits: int = 32, host: Host | None = None, seed: int = 1):
        r = compile_source(src, bits=bits)
        assert r.ok, "\n".join(d.format() for d in r.errors)
        self.program = r.program
        self.clock = Clock()
        self.host = host or Host()
        self.vm = VM(r.program, host=self.host, clock=self.clock, seed=seed)
        self.inp = InputState()
        self.outs = InputState()
        self.history: list[list[int]] = []

    def set(self, idx: int, val: int):
        self.inp.val[idx] = val
        if idx in I.STICKS:
            self.inp.raw[idx] = val_to_raw_axis(val)
        elif idx in I.TRIGGERS:
            self.inp.raw[idx] = val_to_raw_trigger(val)
        else:
            self.inp.raw[idx] = 1 if val else 0

    def hold(self, idx: int, val: int = 100):
        self.set(idx, val)
        return self

    def release(self, idx: int):
        self.set(idx, 0)
        return self

    def tick(self, n: int = 1):
        for _ in range(n):
            self.vm.tick(self.inp, self.outs)
            self.history.append(list(self.outs.val))
            self.clock.t += self.vm.tick_ms / 1000
        return self

    def out(self, idx: int) -> int:
        return self.outs.val[idx]

    def raw(self, idx: int) -> int:
        return self.outs.raw[idx]

    def trace(self, n: int) -> int:
        return self.vm.traces[n - 1]

    def series(self, idx: int) -> list[int]:
        return [h[idx] for h in self.history]
