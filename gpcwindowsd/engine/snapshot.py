"""Engine → control state snapshot in shared memory (ARCHITECTURE §7, directions Phase 7.1).

The engine child creates a memfd, maps it, and passes the fd to control with
its "ready" message. After every tick it rewrites one fixed-size record under
a seqlock: the sequence number is odd while a write is in progress. The engine
never waits for a reader; control copies the record when it wants a frame and
retries if the sequence changed under it. The OLED framebuffer (8192 bytes, one
byte per pixel) is copied only when it changed.
"""
from __future__ import annotations

import mmap
import os
import struct
import time

from ..devices import indices as I

N = I.SLOTS                          # pad identifier slots 0..50
HEADER = struct.Struct("<IIHHIIIIBBBBIQ")  # seq, ticks, tick_ms, rtime, cost_us, max_cost_us, overruns, oled_seq,
#                                            running, paused, pad, reserved, p99_us, t_us (monotonic µs at write)
P99_WINDOW = 256                     # running ticks per p99 figure (one small sort every ~2.5 s at 10 ms)
BODY = struct.Struct(f"<{N}i{N}i6i4b4B3BB2b")
#   inp val[N], out val[N], traces[6], leds[4] (-1 = console), rumble %[4], rgb[3], rgb_set, touch x/y
OLED_W, OLED_H = 128, 64
OLED_OFF = HEADER.size + BODY.size
SIZE = OLED_OFF + OLED_W * OLED_H


def create() -> tuple[int, mmap.mmap]:
    fd = os.memfd_create("gpcwindows-snapshot", os.MFD_CLOEXEC)
    os.ftruncate(fd, SIZE)
    return fd, mmap.mmap(fd, SIZE)


class Writer:
    """Engine side. `write(...)` is called once per tick; it never blocks."""

    def __init__(self, mm: mmap.mmap):
        self.mm = mm
        self.seq = 0
        self.oled_seq = 0
        self.ticks = 0
        self.t_us = 0                    # monotonic µs of the last write: the recorder times steps with it
        self.max_cost_us = 0
        self.overruns = 0
        self.p99_us = 0
        self._costs = [0] * P99_WINDOW
        self._ci = 0

    def write(self, inp, out, vm=None, cost_us: int = 0, tick_ms: int = 10, running: bool = False,
              paused: bool = False, pad: bool = False, rumble=(0, 0, 0, 0), advance: int = 1):
        """advance: engine ticks since the last write (more than 1 when timer expirations were missed)."""
        mm = self.mm
        self.overruns = min(0xFFFFFFFF, self.overruns + max(0, advance - 1))
        self.ticks = (self.ticks + max(1, advance)) & 0xFFFFFFFF
        self.t_us = time.monotonic_ns() // 1000
        self.max_cost_us = max(self.max_cost_us, cost_us)
        if running:
            self._costs[self._ci] = cost_us
            self._ci += 1
            if self._ci == P99_WINDOW:
                self._ci = 0
                self.p99_us = sorted(self._costs)[-(-P99_WINDOW * 99 // 100) - 1]   # nearest rank
        self.seq = (self.seq + 1) & 0xFFFFFFFF          # odd: write in progress
        struct.pack_into("<I", mm, 0, self.seq)
        try:
            self._body(mm, inp, out, vm, cost_us, tick_ms, running, paused, pad, rumble)
        finally:                                        # even again, whatever happened (Gate 7 M1)
            self.seq = (self.seq + 1) & 0xFFFFFFFF
            struct.pack_into("<I", mm, 0, self.seq)

    def _body(self, mm, inp, out, vm, cost_us, tick_ms, running, paused, pad, rumble):
        if vm is not None:
            traces = vm.traces
            leds = [(-1 if v is None else v) for v in vm.leds]
            rgb = vm.lightbar
            touch = getattr(vm, "touch_out", None)
            rtime = vm.rtime
            if vm.oled.dirty:
                mm[OLED_OFF:SIZE] = vm.oled.px
                vm.oled.dirty = False
                self.oled_seq = (self.oled_seq + 1) & 0xFFFFFFFF
        else:
            traces, leds, rgb, touch, rtime = (0,) * 6, (-1,) * 4, None, None, tick_ms
        body = list(inp.val[:N]) + list(out.val[:N]) + [_i32(t) for t in traces] + list(leds) \
            + [max(0, min(100, r)) for r in rumble] + list(rgb or (0, 0, 0)) + [1 if rgb else 0] \
            + list(touch or (0, 0))
        BODY.pack_into(mm, HEADER.size, *body)
        HEADER.pack_into(mm, 0, self.seq | 1, self.ticks, tick_ms & 0xFFFF, max(0, min(rtime, 0xFFFF)),
                         min(cost_us, 0xFFFFFFFF), min(self.max_cost_us, 0xFFFFFFFF), self.overruns,
                         self.oled_seq, int(running), int(paused), int(pad), 0,
                         min(self.p99_us, 0xFFFFFFFF), self.t_us)


def _i32(v: int) -> int:
    return ((v + 2**31) & 0xFFFFFFFF) - 2**31


class Reader:
    """Control side: a consistent copy of the latest record, or None if the writer kept it busy."""

    def __init__(self, fd: int):
        self.mm = mmap.mmap(fd, SIZE, prot=mmap.PROT_READ)
        os.close(fd)

    def read(self, with_oled: bool = False, tries: int = 50) -> dict | None:
        mm = self.mm
        for _ in range(tries):
            s1 = struct.unpack_from("<I", mm, 0)[0]
            if s1 & 1:
                continue
            raw = mm[:SIZE if with_oled else OLED_OFF]
            if struct.unpack_from("<I", mm, 0)[0] != s1:
                continue
            h = HEADER.unpack_from(raw, 0)
            b = BODY.unpack_from(raw, HEADER.size)
            k = 0
            snap = {"seq": h[0], "ticks": h[1], "tick_ms": h[2], "rtime": h[3], "cost_us": h[4],
                    "max_cost_us": h[5], "overruns": h[6], "oled_seq": h[7], "running": bool(h[8]),
                    "paused": bool(h[9]), "pad": bool(h[10]), "p99_us": h[12], "t_us": h[13]}
            snap["input"] = list(b[k:k + N]); k += N
            snap["output"] = list(b[k:k + N]); k += N
            snap["traces"] = list(b[k:k + 6]); k += 6
            snap["leds"] = list(b[k:k + 4]); k += 4
            snap["rumble"] = list(b[k:k + 4]); k += 4
            rgb = list(b[k:k + 3]); k += 3
            snap["rgb"] = rgb if b[k] else None; k += 1
            snap["touch"] = list(b[k:k + 2])
            if with_oled:
                snap["oled"] = pack_oled(raw[OLED_OFF:SIZE])
            return snap
        return None

    def close(self):
        self.mm.close()


def pack_oled(px: bytes) -> bytes:
    """8192 one-byte pixels → 1024 bytes, MSB = leftmost pixel (the GUI's format)."""
    bits = px.replace(b"\x01", b"1").replace(b"\x00", b"0")
    return int(bits, 2).to_bytes(len(px) // 8, "big") if bits else b""
