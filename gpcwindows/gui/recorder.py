"""Combo recorder core (directions 8.5). Pure Python, no Qt.

Feed it input-stream frames (`ticks`, 51 values); it keeps a list of combo
steps and renders GPC as it goes:

    combo Recorded {
        set_val(XB1_A, 100);
        wait(120);
        ...
    }

- A step lists every tracked identifier that is not at rest (a combo's
  set_val only holds for its own step, so a held button is repeated).
- A new step starts when the quantized state changes. Stick axes change only
  when they move by at least `stick_threshold` from the value last written;
  triggers are rounded to `trigger_resolution`.
- Waits are whole VM ticks (tick_ms each) and are split at wait()'s 32767 ms
  maximum; `trim` drops idle time at the start and end.
- Time comes from the engine's monotonic timestamp in each frame (`t_us`), not
  from the tick counter: the counter counts snapshots, which a slow or stalled
  engine loop writes late, so counting ticks under-measures time. Each step keeps
  the tick length in effect when it began, so a script that changes the tick
  rate (vm_tctrl) while recording doesn't rescale the earlier steps.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .langservice import reference

WAIT_MAX_MS = 32767
WAIT_MIN_MS = 10
STICKS = (9, 10, 11, 12)
TRIGGERS = (4, 7)
# Buttons, triggers, sticks, touch click, Elite paddles, PS5 mute. Motion and
# touch-finger axes are left out: they are noise in a combo.
BASE = tuple(range(0, 21)) + (27, 34, 35, 36, 37, 50)
XB1_SHARE = 21            # XB1_SHARE shares index 21 with PS ACCX


@dataclass
class Options:
    family: str = "xb1"           # xb1 | ps4 | ps5
    names: bool = True            # identifier names vs raw numbers
    sticks: bool = True
    stick_threshold: int = 5      # 0..100
    trigger_resolution: int = 1   # 1..100
    trim: bool = True
    name: str = "Recorded"

    def tracked(self) -> tuple:
        idx = [i for i in BASE if self.sticks or i not in STICKS]
        if self.family == "xb1":
            idx.append(XB1_SHARE)
        return tuple(sorted(idx))


@dataclass
class Step:
    values: dict                  # index -> value (only non-rest values)
    ticks: int = 0                # engine tick counter difference (fallback timing)
    ms: float = 0.0               # measured duration from the frame timestamps
    tick_ms: int = 10             # VM tick length when the step began


@dataclass
class Recorder:
    opts: Options = field(default_factory=Options)
    tick_ms: int = 10
    steps: list = field(default_factory=list)
    last_tick: int | None = None
    last_t_us: int | None = None
    _written: dict = field(default_factory=dict)     # index -> last value written (for thresholds)

    _prefix: tuple = field(default=(None, 0, 0., 0., False), init=False, repr=False)

    def reset(self):
        self._prefix = (None, 0, 0., 0., False)
        self.steps.clear()
        self.last_tick = None
        self.last_t_us = None
        self._written.clear()

    def quantize(self, values: list) -> dict:
        o = self.opts
        out = {}
        for i in o.tracked():
            v = values[i] if i < len(values) else 0
            if i in TRIGGERS and o.trigger_resolution > 1:
                r = o.trigger_resolution
                v = min(100, int(round(v / r)) * r)
            if i in STICKS:
                thr = max(o.stick_threshold, 1)
                if abs(v) < thr:
                    v = 0                     # rest noise / drift under the threshold is rest, not a held value
                prev = self._written.get(i, 0)
                if v != 0 and abs(v - prev) < thr:
                    v = prev                  # small move: keep the value last written (back to 0 always counts)
            out[i] = v
        return out

    def _elapsed_ms(self, ticks, t_us):
        """Time since the previous frame: from the timestamps when both frames have one, else from the
        tick counter (frames from an older daemon)."""
        gap = (ticks - self.last_tick) & 0xFFFFFFFF if ticks is not None else 0
        if gap > 1 << 30:                     # counter restarted (new engine): treat as one tick
            gap = 1
        if t_us is not None and self.last_t_us is not None:
            dt = (t_us - self.last_t_us) / 1000.0
            if dt >= 0:
                return gap, dt
        return gap, gap * self.tick_ms

    def feed(self, ticks: int, values: list, tick_ms: int | None = None, t_us: int | None = None):
        """One frame. `ticks` is the engine tick counter, `t_us` the engine's monotonic µs at the snapshot."""
        if tick_ms:
            self.tick_ms = tick_ms
        state = self.quantize(values)
        active = {i: v for i, v in state.items() if v != 0}
        if self.last_tick is not None and self.steps:
            gap, dt = self._elapsed_ms(ticks, t_us)
            self.steps[-1].ticks += gap
            self.steps[-1].ms += dt
        self.last_tick = ticks
        self.last_t_us = t_us
        if not self.steps or self.steps[-1].values != active:
            self.steps.append(Step(active, tick_ms=self.tick_ms))
            for i, v in state.items():
                self._written[i] = v

    def finish(self, ticks: int | None = None, t_us: int | None = None):
        """Close the last step at `ticks`/`t_us` (or give it one tick)."""
        if self.steps:
            if ticks is not None and self.last_tick is not None:
                gap, dt = self._elapsed_ms(ticks, t_us)
                self.steps[-1].ticks += gap
                self.steps[-1].ms += dt
                self.last_tick, self.last_t_us = ticks, t_us
            if self.steps[-1].ticks == 0 and self.steps[-1].ms == 0:
                self.steps[-1].ticks = 1

    def trimmed(self) -> list:
        steps = [s for s in self.steps if s.ticks > 0 or s.ms > 0 or s is self.steps[-1]]
        if self.opts.trim:
            while steps and not steps[0].values:
                steps = steps[1:]
            while steps and not steps[-1].values:
                steps = steps[:-1]
        return steps

    @staticmethod
    def _step_ticks(s: Step) -> int:
        """Whole VM ticks the step lasted (at least one), rounded to the nearest tick."""
        if s.ms > 0:
            return max(1, int(s.ms / s.tick_ms + 0.5))
        return max(s.ticks, 1)

    def name_of(self, idx: int) -> str:
        if not self.opts.names:
            return str(idx)
        return reference().name_for(idx, self.opts.family) or str(idx)

    def tick_counts(self, steps=None) -> list:
        """Whole VM ticks per step. Timed steps are rounded at their cumulative boundaries (error
        diffusion), so replay stays within half a tick of the recording at every step instead of
        drifting by the sum of per-step rounding errors."""
        steps = self.trimmed() if steps is None else steps
        return self._counts(steps)[0]

    @staticmethod
    def _counts(steps, measured=0., emitted=0.):
        out = []
        for s in steps:
            if s.ms > 0:
                measured += s.ms
                n = max(1, int((measured - emitted) / s.tick_ms + 0.5))
            else:
                n = max(s.ticks, 1)
                measured += n * s.tick_ms
            emitted += n * s.tick_ms
            out.append(n)
        return out, measured, emitted

    def lines(self) -> list:
        return self._lines(self.trimmed())

    def _lines(self, steps, measured=0., emitted=0.):
        out = []
        for s, n in zip(steps, self._counts(steps, measured, emitted)[0]):
            for i in sorted(s.values):
                out.append(f"set_val({self.name_of(i)}, {s.values[i]});")
            ms = n * s.tick_ms
            while ms > 0:
                chunk = min(ms, WAIT_MAX_MS)
                chunk = max(chunk, WAIT_MIN_MS)
                out.append(f"wait({chunk});")
                ms -= chunk
                if ms > 0:        # a long hold continues in the next step: repeat its values
                    for i in sorted(s.values):
                        out.append(f"set_val({self.name_of(i)}, {s.values[i]});")
        return out

    def combo(self) -> str:
        body = "\n".join("    " + ln for ln in self.lines())
        return f"combo {self.opts.name} {{\n{body}\n}}\n" if body else f"combo {self.opts.name} {{\n}}\n"

    def tail_text(self, n: int = 300) -> str:
        """The combo, or only its last `n` lines with a note: the live view while recording. A very long
        recording would otherwise make the GUI thread re-lay-out hundreds of KiB ten times a second,
        fall behind the frame stream, and the daemon drops frames it can't deliver."""
        # Only the last step changes. Carry cumulative rounding over the immutable prefix,
        # keeping at least n+1 visible steps so the live suffix matches the final export.
        n = max(1, n)
        trim, start, measured, emitted, started = self._prefix
        end = len(self.steps)
        while end > 0 and self.opts.trim and not self.steps[end - 1].values:
            end -= 1
        cut = end
        visible = 0
        while cut > 0 and visible <= n:
            cut -= 1
            s = self.steps[cut]
            if s.ticks or s.ms or cut == len(self.steps) - 1:
                visible += 1
        if trim != self.opts.trim or start > cut:
            start, measured, emitted, started = 0, 0., 0., False
        for i in range(start, cut):
            s = self.steps[i]
            if not (s.ticks or s.ms) or (self.opts.trim and not started and not s.values):
                continue
            started = True
            _, measured, emitted = self._counts((s,), measured, emitted)
        self._prefix = (self.opts.trim, cut, measured, emitted, started)
        steps = [s for s in self.steps[cut:end] if s.ticks or s.ms or s is self.steps[-1]]
        if not started and self.opts.trim and steps and not steps[0].values:
            steps = self.trimmed()
        lines = self._lines(steps, measured, emitted)
        if not started and len(lines) <= n:
            return self.combo()
        body = "\n".join("    " + ln for ln in lines[-n:])
        return f"// ... earlier lines hidden (the whole combo shows when you stop)\n{body}\n"

    def preview_script(self) -> str:
        """A whole script that plays the combo once (Replay)."""
        return (f"// GPCWindows recorder preview\nmain {{\n}}\n\ninit {{\n    combo_run({self.opts.name});\n}}\n\n"
                + self.combo())
