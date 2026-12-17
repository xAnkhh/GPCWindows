"""GPC virtual machine: runs a compiled program (gpcwindows.gpc codegen IR) tick by tick.

The IR is turned into Python closures once, at load (D-027), and the engine
calls `tick(inp, out)` on every timer tick. Per-tick order (language.md §7,
directions Phase 6.2):
  1. sample inputs                 4. advance combos (declaration order, AL-030)
  2. edges and press timers        5. output stage: block, remap, set_remapper, saturate
  3. init (first tick), then main  6. write the output state

Runtime choices (D-037): integer ops from gpcwindows.gpc.intops (one implementation,
D-036); out-of-range data/array reads give 0 and writes are ignored, with a
one-time warning (AL-022); runaway loops and recursion stop the script with a
VMError instead of hanging the RT tick.
"""
from __future__ import annotations

import sys
import time

from gpcwindows.gpc import intops
from gpcwindowsd.devices import indices as I
from gpcwindowsd.devices.normalize import (RAW_MAX, RAW_MIN, clamp, raw_to_val, rdiv, val_to_raw_axis,
                                         val_to_raw_trigger)

NIDS = 64                        # identifier space: 0..37 pad, 38..43 traces, 44..47 POLAR_*, 50 mute, 54..59 ANALOG_*
PAD_IDS = tuple(range(0, 38)) + (I.MUTE,)
TRACES = range(38, 44)
POLAR_AXIS = {44: I.RX, 45: I.RY, 46: I.LX, 47: I.LY}
ANALOG_AXIS = {54: I.RX, 55: I.RY, 56: I.LX, 57: I.LY}
GHOSTX, GHOSTY = 58, 59
STICK_IDS = frozenset(I.STICKS)
TRIGGER_IDS = frozenset(I.TRIGGERS)
TOUCH_AXES = frozenset(I.TOUCH_AXES)
MOTION_IDS = frozenset(I.MOTION)
BASE_TICK_MS = 10                # Z:device-functions "every 10 milliseconds"
LOOP_BUDGET = 100_000            # loop iterations + calls per tick before the script is stopped
TICK_DEADLINE = 0.050            # s of real time per tick; the engine's soft stall is 100 ms (core.STALL_SOFT)
CHECK_EVERY = 256                # budget units between wall-clock checks
MAX_CALL_DEPTH = 256             # AL-003: runaway recursion is a deterministic VM error

BREAK, CONTINUE, RETURN = 1, 2, 3


class VMError(Exception):
    """A script fault that stops the script (the engine goes neutral, D-034)."""


class Host:
    """What the VM needs from the device side. Defaults are the documented neutral values
    (emulator-behavior-proposals.md); the engine passes its own (engine/vmhost.py)."""
    console = 2                  # PIO_XB360 (virtual Xbox 360 output, D-031)
    controller = 0               # PIO_NONE until a pad is captured
    motion = False               # True when the pad family has motion at 21..26 (PS4/PS5)

    def __init__(self, rumble=None, adt=None):
        from gpcwindowsd.feedback.pspad import AdtState
        from gpcwindowsd.feedback.rumble import RumbleControl
        self.rumble = rumble if rumble is not None else RumbleControl()   # get/set/block/reset (4.4)
        self.adt = adt if adt is not None else AdtState()                 # get/set/setx/off/cmp (4.4)
        self.lightbar_out = None

    def log(self, msg: str) -> None:
        pass

    def battery(self) -> int:
        return 10                # wired / no battery (documented)

    def set_lightbar(self, r: int, g: int, b: int) -> None:
        self.lightbar_out = (r, g, b)

    def game_lightbar(self) -> tuple[int, int, int]:
        return (0, 0, 0)

    def game_led(self, led: int) -> int:
        return 0

    def touch(self) -> tuple:
        return (0, 0, 0, 0, 0, 0)     # p1, p1x, p1y, p2, p2x, p2y (-100..100)


class _Run:
    """Progress of one combo run (or of a combo started by call())."""
    __slots__ = ("step", "left", "entered", "child", "suspended", "t0", "dur")

    def __init__(self):
        self.step = 0
        self.left = 0
        self.t0 = 0
        self.dur = 0
        self.entered = False
        self.child = None
        self.suspended = False


class _Step:
    __slots__ = ("body", "kind", "arg")

    def __init__(self, body, kind, arg):
        self.body, self.kind, self.arg = body, kind, arg


def _wrapper(bits: int):
    lo, hi = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    mask, half = (1 << bits) - 1, 1 << (bits - 1)

    def w(v):
        return v if lo <= v <= hi else ((v + half) & mask) - half
    return w


class VM:
    def __init__(self, program, host: Host | None = None, clock=time.monotonic, seed: int | None = None):
        self.p = program
        self.bits = program.bits
        # One GPC call nests about 10 Python frames; MAX_CALL_DEPTH must fail first (M2).
        sys.setrecursionlimit(max(sys.getrecursionlimit(), 20000))
        self.host = host or Host()
        self.clock = clock
        self.W = _wrapper(self.bits)
        self.g = [0] * program.slots
        for slot, v in program.var_init:
            self.g[slot] = v
        self.data = bytes(program.data)
        self.fr = [()]                    # current parameter frame (holder)
        self.depth = 0
        self.retval = 0
        self.budget = LOOP_BUDGET
        self.deadline = float("inf")
        # identifier state
        self.w = [0] * NIDS               # working value (Cronus range)
        self.wr = [0] * NIDS              # working raw (full resolution) for pad ids
        self.ival = [0] * NIDS
        self.iraw = [0] * NIDS
        self.pressed = [False] * NIDS
        self.ev_press = [False] * NIDS
        self.ev_release = [False] * NIDS
        self.ptime = [0] * NIDS
        self.brtime = [0] * NIDS
        self.lval = [0] * NIDS
        self.traces = [0] * 6
        self.ghost = [0, 0]
        self.block_until = {}             # id → deadline ms (active) or -1 (expired, re-arms on release)
        self.written = set()              # pad ids set by the script this tick: block() lets these through
        self.block_all = False
        self.remapper = {}                # set_remapper layer: to → from (A-027)
        self._build_remaps()
        # stores (D-013: memory only, empty each run)
        self.pvars = {}
        self.bvars = [0] * 1024
        self.rng = (seed if seed is not None else (time.time_ns() & 0xFFFFFFFF)) or 0x9E3779B9
        # misc device state
        self.leds = [None] * 4            # VM-set LED states (None = console controls)
        self.ledx = None                  # (led, blinks left, next toggle ms, on)
        self.lightbar = None
        self.putc_buf = bytearray(b" " * 18)
        self.info_config = 0              # get_info: HIP (directions 6.11)
        from .oled import Oled
        self.oled = Oled()
        self.warned = set()
        self.now_ms = 0
        self.rtime = BASE_TICK_MS
        self.next_offset = 0              # vm_tctrl for the next iteration only (AL-028)
        self.tick_ms = BASE_TICK_MS
        self.last = None
        self.first = True
        self.ticks = 0
        # code
        from .natives import NATIVES
        self.natives = NATIVES
        self.funcs = [None] * len(program.functions)
        for i, f in enumerate(program.functions):
            self.funcs[i] = self.cs(f.body)
        self.combo_steps = [self.combo(c.body) for c in program.combos]
        self.runs: list[_Run | None] = [None] * len(program.combos)
        self.init = self.cs(program.init)
        self.main = self.cs(program.main)

    # ------------------------------------------------------------ diagnostics
    def warn_once(self, key, msg: str):
        if key not in self.warned:
            self.warned.add(key)
            self.host.log(msg)

    def oob(self, what: str, i: int) -> int:
        self.warn_once(("oob", what), f"runtime: {what} index {i} is out of range; read 0 / write ignored (AL-022)")
        return 0

    # ------------------------------------------------------------ expressions
    def cx(self, n):
        k = n[0]
        return getattr(self, "x_" + k)(n)

    def x_k(self, n):
        v = n[1]
        return lambda: v

    def x_g(self, n):
        g, s = self.g, n[1]
        return lambda: g[s]

    def x_gx(self, n):
        g, base, ie, size = self.g, n[1], self.cx(n[2]), len(self.g)

        def f():
            i = base + ie()
            return g[i] if 0 <= i < size else self.oob("variable", i)
        return f

    def x_p(self, n):
        fr, i = self.fr, n[1]
        return lambda: fr[0][i]

    def store(self, lv):
        """(read, write) closures for an lvalue; a 'gx' index is evaluated by each call (GPC6030)."""
        k = lv[0]
        if k == "g":
            g, s = self.g, lv[1]

            def write(v):
                g[s] = v
            return (lambda: g[s]), write
        if k == "p":
            fr, i = self.fr, lv[1]

            def write(v):
                fr[0][i] = v
            return (lambda: fr[0][i]), write
        g, base, ie, size = self.g, lv[1], self.cx(lv[2]), len(self.g)

        def read():
            i = base + ie()
            return g[i] if 0 <= i < size else self.oob("variable", i)

        def write(v):
            i = base + ie()
            if 0 <= i < size:
                g[i] = v
            else:
                self.oob("variable", i)
        return read, write

    def x_set(self, n):
        lv, e = n[1], self.cx(n[2])
        if lv[0] == "gx":      # index first, then value (left to right, AL-018)
            g, base, ie, size = self.g, lv[1], self.cx(lv[2]), len(self.g)

            def f():
                i = base + ie()
                v = e()
                if 0 <= i < size:
                    g[i] = v
                else:
                    self.oob("variable", i)
                return v
            return f
        _, write = self.store(lv)

        def f():
            v = e()
            write(v)
            return v
        return f

    def x_cset(self, n):
        op, (read, write), e, bits = n[1], self.store(n[2]), self.cx(n[3]), self.bits
        binop = intops.binop

        def f():
            v = binop(op, read(), e(), bits)
            write(v)
            return v
        return f

    def x_inc(self, n):
        (read, write), d, post, W = self.store(n[1]), n[2], n[3], self.W

        def f():
            old = read()
            new = W(old + d)
            write(new)
            return old if post else new
        return f

    def x_un(self, n):
        op, a, W = n[1], self.cx(n[2]), self.W
        if op == "-":
            return lambda: W(-a())
        if op == "!":
            return lambda: 0 if a() else 1
        return lambda: W(~a())

    def x_bin(self, n):
        op, a, b, W, bits = n[1], self.cx(n[2]), self.cx(n[3]), self.W, self.bits
        if op == "+": return lambda: W(a() + b())
        if op == "-": return lambda: W(a() - b())
        if op == "*": return lambda: W(a() * b())
        if op == "==": return lambda: 1 if a() == b() else 0
        if op == "!=": return lambda: 1 if a() != b() else 0
        if op == "<": return lambda: 1 if a() < b() else 0
        if op == "<=": return lambda: 1 if a() <= b() else 0
        if op == ">": return lambda: 1 if a() > b() else 0
        if op == ">=": return lambda: 1 if a() >= b() else 0
        if op == "&": return lambda: a() & b()
        if op == "|": return lambda: a() | b()
        if op == "^": return lambda: a() ^ b()
        if op == "^^": return lambda: 1 if bool(a()) != bool(b()) else 0
        if op in ("/", "%"):
            fn = intops.div if op == "/" else intops.mod

            def f():
                x, y = a(), b()
                if y == 0:
                    self.warn_once(("div0", op), f"runtime: {'division' if op == '/' else 'modulo'} by zero gives 0 (AL-016)")
                    return 0
                return fn(x, y, bits)
            return f
        fn = intops.shl if op == "<<" else intops.shr
        return lambda: fn(a(), b(), bits)

    def x_and(self, n):
        a, b = self.cx(n[1]), self.cx(n[2])
        return lambda: 1 if a() and b() else 0

    def x_or(self, n):
        a, b = self.cx(n[1]), self.cx(n[2])
        return lambda: 1 if a() or b() else 0

    def x_cond(self, n):
        c, a, b = self.cx(n[1]), self.cx(n[2]), self.cx(n[3])
        return lambda: a() if c() else b()

    def x_call(self, n):
        idx, args, funcs = n[1], [self.cx(a) for a in n[2]], self.funcs
        fr = self.fr

        def f():
            vals = [a() for a in args]
            if self.depth >= MAX_CALL_DEPTH:
                raise VMError(f"call depth over {MAX_CALL_DEPTH} (runaway recursion, AL-003)")
            self.spend()
            saved = fr[0]
            fr[0] = vals
            self.depth += 1
            self.retval = 0
            try:
                r = funcs[idx]()
                return self.retval if r == RETURN else 0
            finally:
                self.depth -= 1
                fr[0] = saved
        return f

    def x_bi(self, n):
        return self.natives[n[1]](self, n[2])

    def read_data(self, addr: int, size: int, signed: bool) -> int:
        if 0 <= addr and addr + size <= len(self.data):
            return int.from_bytes(self.data[addr:addr + size], "little", signed=signed)
        return self.oob("data", addr)

    def x_cr(self, n):
        from gpcwindows.gpc.sema import CONST_TYPE_INFO
        size, signed = CONST_TYPE_INFO[n[1]]
        addr, e = n[2], self.cx(n[3])
        return lambda: self.read_data(addr + e() * size, size, signed)

    def x_cr2(self, n):
        from gpcwindows.gpc.sema import CONST_TYPE_INFO
        size, signed = CONST_TYPE_INFO[n[1]]
        addr, r, c, cols = n[2], self.cx(n[3]), self.cx(n[4]), n[5]
        return lambda: self.read_data(addr + (r() * cols + c()) * size, size, signed)

    def x_tab(self, n):
        addrs, e = n[1], self.cx(n[2])

        def f():
            i = e()
            return addrs[i] if 0 <= i < len(addrs) else self.oob("const array", i)
        return f

    # ------------------------------------------------------------ statements
    def cs(self, n):
        return getattr(self, "s_" + n[0])(n)

    def s_blk(self, n):
        body = [self.cs(s) for s in n[1]]
        if not body:
            return lambda: 0
        if len(body) == 1:
            return body[0]

        def f():
            for s in body:
                r = s()
                if r:
                    return r
            return 0
        return f

    def s_expr(self, n):
        e = self.cx(n[1])

        def f():
            e()
            return 0
        return f

    def s_if(self, n):
        c, a = self.cx(n[1]), self.cs(n[2])
        b = self.cs(n[3]) if n[3] is not None else None
        if b is None:
            return lambda: a() if c() else 0
        return lambda: a() if c() else b()

    def check_deadline(self):
        """For expensive natives (OLED drawing): check the wall clock on every call."""
        if time.perf_counter() > self.deadline:
            raise VMError(f"script took over {int(TICK_DEADLINE * 1000)} ms in one tick")

    def spend(self):
        self.budget -= 1
        if self.budget & (CHECK_EVERY - 1) == 0:
            if self.budget < 0:
                raise VMError("script ran too long in one tick (runaway loop or recursion)")
            if time.perf_counter() > self.deadline:
                raise VMError(f"script took over {int(TICK_DEADLINE * 1000)} ms in one tick")

    def s_while(self, n):
        c, body = self.cx(n[1]), self.cs(n[2])

        def f():
            while c():
                self.spend()
                r = body()
                if r == BREAK:
                    break
                if r == RETURN:
                    return r
            return 0
        return f

    def s_do(self, n):
        body, c = self.cs(n[1]), self.cx(n[2])

        def f():
            while True:
                self.spend()
                r = body()
                if r == BREAK:
                    break
                if r == RETURN:
                    return r
                if not c():
                    break
            return 0
        return f

    def s_for(self, n):
        init = self.cx(n[1]) if n[1] else None
        c = self.cx(n[2]) if n[2] else (lambda: 1)
        step = self.cx(n[3]) if n[3] else None
        body = self.cs(n[4])

        def f():
            if init:
                init()
            while c():
                self.spend()
                r = body()
                if r == BREAK:
                    break
                if r == RETURN:
                    return r
                if step:
                    step()
            return 0
        return f

    def s_switch(self, n):
        e = self.cx(n[1])
        bodies = [self.cs(b) for _, b in n[2]]
        where = {}
        default = len(bodies)
        for i, (v, _) in enumerate(n[2]):
            if v is None:
                default = i
            else:
                where.setdefault(v, i)

        def f():
            for b in bodies[where.get(e(), default):]:     # falls through (§2.3)
                r = b()
                if r == BREAK:
                    return 0
                if r:
                    return r
            return 0
        return f

    def s_break(self, n):
        return lambda: BREAK

    def s_continue(self, n):
        return lambda: CONTINUE

    def s_ret(self, n):
        if n[1] is None:
            return lambda: RETURN
        e = self.cx(n[1])

        def f():
            self.retval = e()
            return RETURN
        return f

    # ------------------------------------------------------------ combos
    def combo(self, body) -> list[_Step]:
        """Split a combo body into steps at each root wait/call (language.md §7.1 items 11-12)."""
        steps, cur = [], []
        for st in body[1]:
            if st[0] == "wait":
                steps.append(_Step(self.cs(("blk", cur)), "wait", self.cx(st[1])))
                cur = []
            elif st[0] == "callc":
                steps.append(_Step(self.cs(("blk", cur)), "call", st[1]))
                cur = []
            else:
                cur.append(st)
        if cur:
            steps.append(_Step(self.cs(("blk", cur)), "end", None))   # last step lasts one tick (AL-037)
        return steps

    def advance(self, run: _Run, steps: list[_Step], elapsed: int) -> bool:
        """Run one tick of a combo; True when it has finished. A step's statements run every
        tick while it lasts (AL-035). wait(t) counts down the time its output is held: each
        tick is charged the period it holds (scheduled: 10 ms + vm_tctrl), corrected on the
        next tick by the measured difference, so wait(t) lasts ceil(t/tick) ticks (AL-036)
        and a vm_tctrl change or late tick can't shorten or stretch it. Trailing
        statements are a one-tick last step (AL-037)."""
        if run.step >= len(steps):
            return True
        st = steps[run.step]
        st.body()
        if st.kind == "wait":
            sched = BASE_TICK_MS + self.next_offset   # this tick's output holds until the next tick
            if not run.entered:
                run.entered = True
                run.left = max(0, st.arg()) - sched    # negative durations act as 0 (AL-033)
            else:                                      # + how much the last period over/undershot
                run.left -= sched + (elapsed - self.tick_ms)
            if run.left <= 0:
                run.step += 1
                run.entered = False
        elif st.kind == "call":
            if run.child is None:
                run.child = _Run()
            if self.advance(run.child, self.combo_steps[st.arg], elapsed):
                run.child = None
                run.step += 1
        else:
            run.step += 1
        return run.step >= len(steps)

    def combo_run(self, i: int):
        if self.runs[i] is None:
            self.runs[i] = _Run()

    def combo_stop(self, i: int):
        self.runs[i] = None

    def combo_restart(self, i: int):
        self.runs[i] = _Run()

    def run_combos(self, elapsed: int):
        for i, steps in enumerate(self.combo_steps):
            run = self.runs[i]
            if run is None or run.suspended:
                continue
            if self.advance(run, steps, elapsed) and self.runs[i] is run:
                self.runs[i] = None

    # ------------------------------------------------------------ identifiers
    def get_val(self, idx: int) -> int:
        if 0 <= idx < NIDS:
            if idx in POLAR_AXIS:
                return self.wr[POLAR_AXIS[idx]]
            if idx in ANALOG_AXIS:
                return rdiv(self.wr[ANALOG_AXIS[idx]] * 10000, RAW_MAX)
            if idx == GHOSTX or idx == GHOSTY:
                return self.ghost[idx - GHOSTX]
            if 38 <= idx <= 43:
                return self.traces[idx - 38]
            return self.w[idx]
        return self.oob("identifier", idx)

    def get_ival(self, idx: int) -> int:
        if 0 <= idx < NIDS:
            if idx in POLAR_AXIS:
                return self.iraw[POLAR_AXIS[idx]]
            if idx in ANALOG_AXIS:
                return rdiv(self.iraw[ANALOG_AXIS[idx]] * 10000, RAW_MAX)
            return self.ival[idx]
        return self.oob("identifier", idx)

    def raw_for(self, idx: int, v: int) -> int:
        if idx in STICK_IDS or idx in TOUCH_AXES:
            return val_to_raw_axis(v)
        if idx in TRIGGER_IDS:
            return val_to_raw_trigger(v)
        if idx in MOTION_IDS and self.host.motion:
            return val_to_raw_axis(v)
        return 1 if v else 0

    def set_val(self, idx: int, v: int):
        w, wr = self.w, self.wr
        if idx in POLAR_AXIS:
            a = POLAR_AXIS[idx]
            wr[a] = clamp(v, RAW_MIN, RAW_MAX)
            w[a] = raw_to_val(wr[a])
            self.written.add(a)
        elif idx in ANALOG_AXIS:
            a = ANALOG_AXIS[idx]
            wr[a] = clamp(rdiv(v * RAW_MAX, 10000), RAW_MIN, RAW_MAX)
            w[a] = raw_to_val(wr[a])
            self.written.add(a)
        elif idx == GHOSTX or idx == GHOSTY:
            self.ghost[idx - GHOSTX] = v
        elif 38 <= idx <= 43:
            wide = self.bits == 32 and idx <= 40      # TRACE_1..3 32-bit, TRACE_4..6 16-bit (AL-009)
            self.traces[idx - 38] = v if wide else intops.wrap(v, 16)
        elif 0 <= idx < NIDS:
            w[idx] = v
            wr[idx] = self.raw_for(idx, v)
            self.written.add(idx)
        else:
            self.oob("identifier", idx)

    # ------------------------------------------------------------ tick
    def tick(self, inp, out):
        now = self.clock()
        if self.last is None:
            elapsed = BASE_TICK_MS
        else:
            elapsed = max(1, int((now - self.last) * 1000 + 0.5))
        self.last = now
        self.rtime = elapsed
        self.now_ms += elapsed
        self.ticks += 1
        self.sample(inp, elapsed)
        self.budget = LOOP_BUDGET
        self.deadline = time.perf_counter() + TICK_DEADLINE
        try:
            if self.first:
                self.first = False
                self.rtime = BASE_TICK_MS
                self.init()
                self.budget = LOOP_BUDGET
                self.deadline = time.perf_counter() + TICK_DEADLINE
            self.main()
            self.run_combos(elapsed)
        except RecursionError:
            raise VMError("script nesting too deep (runaway recursion)") from None
        self._finish(out)

    def _finish(self, out):
        self.output(out)
        self.tick_ms = BASE_TICK_MS + self.next_offset
        self.next_offset = 0
        self.leds_tick()

    def sample(self, inp, elapsed: int):
        ival, iraw, w, wr = self.ival, self.iraw, self.w, self.wr
        cap = (1 << (self.bits - 1)) - 1
        if self.bits == 16:
            self.lval[:] = ival            # legacy: previous raw input (AL-029)
        for i in PAD_IDS:
            v, r = inp.val[i], inp.raw[i]
            ival[i], iraw[i] = v, r
            w[i], wr[i] = v, r
            p = v != 0
            was = self.pressed[i]
            self.ev_press[i] = p and not was
            self.ev_release[i] = was and not p
            self.pressed[i] = p
            if p != was:
                self.ptime[i] = 0
            else:
                self.ptime[i] = min(cap, self.ptime[i] + elapsed)
            if self.ev_release[i]:
                self.brtime[i] = 0
            elif not p or self.ev_press[i]:     # the press tick closes the release interval (AF-29)
                self.brtime[i] = min(cap, self.brtime[i] + elapsed)
            b = self.block_until.get(i)
            if b == -1 and not p:
                del self.block_until[i]     # expired block re-arms after release (AF-28)
        self.block_all = False

    def output(self, out):
        w, wr = self.w, self.wr
        if self.bits == 32:
            self.lval[:] = w               # final output before remap (AL-029)
        now = self.now_ms
        vals = list(w)
        raws = list(wr)
        for i, t in list(self.block_until.items()):   # block() acts on the script identifier (D-037)
            if t == -1:
                continue
            if now >= t:
                self.block_until[i] = -1
            elif i not in self.written:     # blocks the controller only; set_val still goes out (D-047)
                vals[i], raws[i] = 0, 0
        self.written.clear()
        src = self.remap_src
        layer = self.remapper
        motion = self.host.motion
        for d in PAD_IDS:
            s = src[d]
            if layer:
                s2 = layer.get(d)
                if s2 is not None:
                    s = src[s2]
            if s is None or self.block_all:
                v = r = 0
            else:
                v, r = vals[s], raws[s]
                lo, hi = band(d, motion)
                if not lo <= v <= hi:              # saturate to the destination's band (AL-026)
                    v = lo if v < lo else hi
                    r = self.raw_for(d, v)
                elif s != d and kind(s, motion) != kind(d, motion):
                    r = self.raw_for(d, v)         # e.g. RB → RT: a button's raw 1 is not a trigger level
            out.val[d], out.raw[d] = v, r

    def _build_remaps(self):
        """Output-indexed remap table (language.md §8.1, AL-039): src[d] is the working id that
        feeds output d; None means unmapped (neutral)."""
        src: dict[int, int | None] = {d: d for d in PAD_IDS}
        # Declaration order doesn't matter (§6.2; Phase 10 BUG-3/4): unmap ALL_REMAPS cancels every
        # remap in the script, and each `unmap X` forces output X neutral after all remapping.
        cancel_all = any(d is None and s == -1 for s, d in self.p.remaps)
        remapped = {}
        if not cancel_all:
            for s, d in self.p.remaps:
                if d is not None:
                    remapped[d] = s
        for s, d in self.p.remaps:
            if d is None and s != -1:
                remapped[s] = None
        for d, s in remapped.items():
            if d in src:
                src[d] = s if s is None or 0 <= s < NIDS else None
        self.remap_src = src

    def leds_tick(self):
        x = self.ledx
        if x is None:
            return
        led, left, due, on = x
        if self.now_ms < due:
            return
        if not on and left <= 0:
            self.ledx = None
            return
        self.ledx = (led, left - (1 if on else 0), self.now_ms + 250, not on)

    def stop(self):
        """Script stop: rumble and triggers back to the console (safety, emulator-behavior §3)."""
        self.host.rumble.reset()
        self.host.adt.off()


def kind(idx: int, motion: bool = False) -> str:
    """Value type of a pad slot: raw values pass through unchanged only between equal kinds."""
    if idx in STICK_IDS:
        return "stick"
    if idx in TRIGGER_IDS:
        return "trigger"
    if idx in TOUCH_AXES:
        return "touch"
    if motion and idx in MOTION_IDS:
        return "motion"
    return "button"


def band(idx: int, motion: bool = False) -> tuple[int, int]:
    """Output band per identifier (AL-026). 21..26 are motion axes only on PS pads (else XB1 buttons)."""
    if idx in STICK_IDS or idx in TOUCH_AXES or motion and idx in MOTION_IDS:
        return (-100, 100)
    return (0, 100)
