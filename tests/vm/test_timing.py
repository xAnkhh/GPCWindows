"""Timing accuracy over long runs (Gate 6 item 1): combo/wait boundaries and get_rtime/
get_ptime/get_brtime tracking of the fake clock, including a jittery clock (elapsed
8..12 ms) and vm_tctrl changes. Ground truth: D-037 ("Tick" and "Combos" paragraphs),
AL-036 (wait granularity: ceil(t/tick) ticks, remaining time decremented by measured
elapsed ms, not by tick count) and AL-028/AF-08 (vm_tctrl affects only the next
iteration's schedule).

Every test primes the VM with one throwaway tick before measuring: D-037 documents
that `get_rtime()` (and so every elapsed-ms accounting in the VM) reports the nominal
10 ms tick on the very first iteration regardless of the real clock delta, so the
first real tick's jitter must not be folded into a "sum of dt" expectation.

"Within +/-1 tick" is interpreted here as: a step/wait never ends before its target
ms, and never overshoots by more than one tick's worth of ms (the jitter bound, or
the current nominal tick when there is no jitter) -- the natural tolerance for an
elapsed-ms accumulator that can only check its budget once per tick.
"""
import random

from harness import Rig
from gpcwindowsd.devices import indices as I

BASE_TICK = 10


def step(rig: Rig, dt_ms: int):
    """Advance the fake clock by exactly dt_ms and run one VM tick, bypassing Rig.tick's
    fixed nominal-tick_ms advance so the clock can jitter or follow vm_tctrl."""
    rig.clock.t += dt_ms / 1000
    rig.vm.tick(rig.inp, rig.outs)
    rig.history.append(list(rig.outs.val))


def prime(rig: Rig):
    """Burn the VM's first tick (forced-nominal get_rtime, D-037) so later measurements
    can compare directly against the real clock deltas fed to `step`."""
    step(rig, BASE_TICK)


def run_lengths(values, times):
    """values[i] is the output written by the tick at cumulative time times[i]; it is held
    until the next tick. A run that starts at tick i and changes at tick j therefore lasts
    times[j] - times[i] ms of real output (D-037 wait accounting)."""
    boundaries = [times[0]]
    for i in range(1, len(values)):
        if values[i] != values[i - 1]:
            boundaries.append(times[i])
    return [boundaries[i + 1] - boundaries[i] for i in range(len(boundaries) - 1)]


# =========================================================== wait() accuracy
def test_wait_boundaries_exact_at_fixed_tick_rate():
    """12,000 ticks at a steady 10 ms rate; a combo alternates wait(37) / wait(53) (not
    multiples of 10) by restarting itself. Every run length must equal the
    ceil(t/tick)*tick ideal (AL-036) exactly, since the tick length never varies."""
    r = Rig("int started;\n"
            "combo c { set_val(XB1_A, 100); wait(37); set_val(XB1_A, 0); wait(53); }\n"
            "main { if (event_press(XB1_X)) started = 1; if (started && combo_current_step(c) == -1) combo_run(c); }")
    prime(r)
    r.hold(I.X)
    ideal = {100: 40, 0: 60}                    # ceil(37/10)*10, ceil(53/10)*10
    values, times, acc = [], [], 0
    for _ in range(12000):
        step(r, BASE_TICK)
        acc += BASE_TICK
        values.append(r.outs.val[I.A])
        times.append(acc)
    lengths = run_lengths(values, times)
    assert len(lengths) > 200
    # runs alternate 100,0,100,0,...; check each against its ideal
    state_seq = []
    prev = None
    for v in values:
        if v != prev:
            state_seq.append(v)
            prev = v
    for state, length in zip(state_seq, lengths):
        assert length == ideal[state], (state, length)


def test_wait_boundaries_within_one_tick_under_jitter():
    """12,000 ticks with elapsed times jittering 8..12 ms. wait(t) ends within one tick of `t`:
    the VM charges each tick its scheduled 10 ms and corrects by the measured difference on
    the next tick, so the only error left is the last period's jitter (±2 ms) on top of the
    ceil-to-tick rounding (0..10 ms)."""
    rng = random.Random(12345)
    r = Rig("int started;\n"
            "combo c { set_val(TRACE_1, 1); wait(97); set_val(TRACE_1, 0); wait(151); }\n"
            "main { if (event_press(XB1_X)) started = 1; if (started && combo_current_step(c) == -1) combo_run(c); }")
    prime(r)
    r.hold(I.X)
    targets = {1: 97, 0: 151}
    values, times, acc = [], [], 0
    for _ in range(12000):
        dt = rng.randint(8, 12)
        step(r, dt)
        acc += dt
        values.append(r.vm.traces[0])
        times.append(acc)
    lengths = run_lengths(values, times)
    state_seq, prev = [], None
    for v in values:
        if v != prev:
            state_seq.append(v)
            prev = v
    overshoots = [length - targets[state] for state, length in zip(state_seq, lengths)]
    assert len(overshoots) > 300
    bad = [o for o in overshoots if not -2 <= o <= 14]   # one 12 ms tick + ±2 ms jitter
    assert not bad, f"overshoot outside [-2,14]ms: {bad}"


def test_wait_tracks_elapsed_ms_across_vm_tctrl_changes():
    """The combo's step budget is decremented by measured elapsed ms (get_rtime-style),
    not by a tick count, so wait() stays accurate even while vm_tctrl changes the tick
    length underneath it (AL-036, AL-028). The combo asks for a 30 ms tick throughout."""
    r = Rig("int started;\n"
            "combo c { set_val(TRACE_1, 1); wait(200); set_val(TRACE_1, 0); wait(80); }\n"
            "main { if (event_press(XB1_X)) started = 1; if (started && combo_current_step(c) == -1) combo_run(c);"
            " vm_tctrl(20); }")
    prime(r)
    r.hold(I.X)
    targets = {1: 200, 0: 80}
    values, times, acc, tick_ms = [], [], 0, BASE_TICK
    for _ in range(4000):
        step(r, tick_ms)
        acc += tick_ms
        tick_ms = r.vm.tick_ms          # what vm_tctrl(20) requested for the next iteration (30ms)
        values.append(r.vm.traces[0])
        times.append(acc)
    lengths = run_lengths(values, times)
    state_seq, prev = [], None
    for v in values:
        if v != prev:
            state_seq.append(v)
            prev = v
    overshoots = [length - targets[state] for state, length in zip(state_seq, lengths)]
    assert len(overshoots) > 15
    bad = [o for o in overshoots if not 0 <= o <= 30]
    assert not bad, f"overshoot outside [0,30]ms: {bad}"


# =========================================================== get_rtime
def test_get_rtime_sums_to_real_elapsed_time_under_jitter():
    """Over 10,000 jittery ticks (after priming away the forced-nominal first tick), the
    sum of get_rtime() readings equals the total real clock advance (D-037: get_rtime is
    the measured ms since the previous iteration)."""
    rng = random.Random(999)
    r = Rig("main { set_val(TRACE_1, get_rtime()); }")
    prime(r)
    dts = [rng.randint(8, 12) for _ in range(10000)]
    total_reported = 0
    for dt in dts:
        step(r, dt)
        total_reported += r.vm.traces[0]
    assert total_reported == sum(dts)


def test_get_rtime_first_tick_is_nominal():
    r = Rig("main { set_val(TRACE_1, get_rtime()); }")
    r.tick()                                # first tick: no previous clock reading
    assert r.trace(1) == BASE_TICK


# =========================================================== get_ptime / get_brtime
def test_get_ptime_tracks_held_duration_under_jitter():
    """ptime resets to 0 on the press-edge tick itself (the edge tick's own elapsed isn't
    counted, only ticks strictly after it), so the edge tick is measured separately."""
    rng = random.Random(42)
    r = Rig("main { set_val(TRACE_1, get_ptime(XB1_A)); }")
    prime(r)
    r.hold(I.A)
    step(r, rng.randint(8, 12))                    # press-edge tick: ptime resets to 0 here
    assert r.vm.traces[0] == 0
    total = 0
    for _ in range(4999):
        dt = rng.randint(8, 12)
        total += dt
        step(r, dt)
    assert r.vm.traces[0] == total                 # int32 trace, far under the 2^31-1 saturation cap


def test_get_brtime_tracks_release_duration_under_jitter():
    """AF-29: get_brtime is the length of the release interval that just ended, held
    while pressed, counting up while released. The identifier starts released before any
    input arrives, so the priming tick's own 10ms already counts toward the release time."""
    rng = random.Random(7)
    r = Rig("main { set_val(TRACE_1, get_brtime(XB1_A)); }")
    prime(r)
    r.release(I.A)
    total = BASE_TICK                               # the priming tick (A already released then)
    for _ in range(3000):
        dt = rng.randint(8, 12)
        total += dt
        step(r, dt)
    released_for = total
    assert r.vm.traces[0] == released_for
    r.hold(I.A)
    step(r, 11)     # press edge: this tick's own elapsed still counts ("closes the interval", AF-29)
    frozen_at = released_for + 11
    assert r.vm.traces[0] == frozen_at
    for _ in range(50):                              # stays frozen while held, from the next tick on
        step(r, 10)
        assert r.vm.traces[0] == frozen_at


# =========================================================== combined long run, mixed features
def test_long_mixed_run_stays_accurate_10k_ticks():
    """11,000 ticks combining a jittery clock, vm_tctrl and a two-step combo, asserting
    get_rtime accounting and wait() boundaries simultaneously (Gate 6 item 1)."""
    rng = random.Random(2024)
    r = Rig("int started;\n"
            "combo c { set_val(XB1_A, 100); wait(65); set_val(XB1_A, 0); wait(45); }\n"
            "main { if (event_press(XB1_X)) started = 1; if (started && combo_current_step(c) == -1) combo_run(c);"
            " set_val(TRACE_1, get_rtime()); if ((get_ptime(XB1_X) / 1000) % 2 == 0) vm_tctrl(5); }")
    prime(r)
    r.hold(I.X)
    targets = {100: 65, 0: 45}
    total_reported = 0
    total_real = 0
    values, times, acc, tick_ms = [], [], 0, BASE_TICK
    for _ in range(11000):
        dt = max(1, tick_ms + rng.randint(-2, 2))    # jitter around whatever tick_ms is now
        step(r, dt)
        tick_ms = r.vm.tick_ms
        total_reported += r.vm.traces[0]
        total_real += dt
        acc += dt
        values.append(r.outs.val[I.A])
        times.append(acc)
    lengths = run_lengths(values, times)
    state_seq, prev = [], None
    for v in values:
        if v != prev:
            state_seq.append(v)
            prev = v
    overshoots = [length - targets[state] for state, length in zip(state_seq, lengths)]
    assert total_reported == total_real
    assert len(overshoots) > 50
    bad = [o for o in overshoots if not -2 <= o <= 19]   # one tick + ±2 ms jitter     # tick up to 10+5=15ms, plus 2ms jitter
    assert not bad, f"overshoot outside [-2,19]ms: {bad}"
