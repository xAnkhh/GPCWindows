"""Recorder round trip (directions 8.5.5): replaying the generated combo reproduces
the recorded output within +-1 tick and within the stick threshold."""
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vm"))

from harness import Rig  # noqa: E402
from gpcwindows.gui.recorder import Options, Recorder  # noqa: E402

A, B, RT, LT, LX, LY, UP = 19, 18, 4, 7, 11, 12, 13


def timeline(seed=3, n=400):
    """Per-tick input values: button presses, a trigger ramp, a stick sweep with noise."""
    rnd = random.Random(seed)
    frames = []
    a = b = up = 0
    for t in range(n):
        v = [0] * 51
        if t % 37 == 5:
            a = 100 - a
        if t % 53 == 20:
            b = 100 - b
        if 150 <= t < 170:
            up = 100
        else:
            up = 0
        v[A], v[B], v[UP] = a, b, up
        v[RT] = min(100, max(0, (t - 200) * 3)) if 200 <= t < 260 else 0
        v[LX] = int(80 * ((t % 100) / 50 - 1)) + rnd.randint(-2, 2) if 250 <= t < 350 else 0
        v[LY] = -60 if 300 <= t < 320 else 0
        frames.append(v)
    return frames


def replay(rec, n):
    rig = Rig(rec.preview_script())
    rig.tick(n)
    return rig.history


def check_round_trip(opts, frames, stride=1):
    rec = Recorder(opts)
    for t in range(0, len(frames), stride):
        rec.feed(t, frames[t], tick_ms=10)
    rec.finish(len(frames))
    steps = rec.trimmed()
    lead = 0
    if opts.trim:
        # Leading idle ticks were trimmed: the replay starts at the first active tick.
        lead = next(t for t, v in enumerate(frames) if any(v[i] for i in opts.tracked()))
    hist = replay(rec, len(frames) + 5)
    thr = max(opts.stick_threshold, 1)
    bad = []
    for t in range(lead, len(frames) - 2):
        want = frames[t]
        ok = False
        for dt in (-1, 0, 1):                         # +-1 tick
            k = t - lead + dt
            if not 0 <= k < len(hist):
                continue
            got = hist[k]
            if all(abs(got[i] - want[i]) <= (thr if i in (9, 10, 11, 12) else opts.trigger_resolution - 1 if i in (4, 7) else 0)
                   for i in opts.tracked()):
                ok = True
                break
        if not ok:
            bad.append(t)
    return steps, bad


def test_round_trip_every_tick():
    steps, bad = check_round_trip(Options(stick_threshold=5), timeline())
    assert steps and not bad, bad[:10]


def test_round_trip_without_trim_and_raw_numbers():
    steps, bad = check_round_trip(Options(trim=False, names=False, stick_threshold=3), timeline(seed=7))
    assert not bad, bad[:10]


def test_round_trip_trigger_resolution():
    steps, bad = check_round_trip(Options(trigger_resolution=10, stick_threshold=8), timeline(seed=11))
    assert not bad, bad[:10]


def test_generated_text():
    rec = Recorder(Options(name="Jump", family="ps4"))
    rec.feed(0, [0] * 51)
    v = [0] * 51
    v[A] = 100
    rec.feed(3, v)
    rec.feed(8, [0] * 51)
    rec.finish(9)
    assert rec.combo() == "combo Jump {\n    set_val(PS4_CROSS, 100);\n    wait(50);\n}\n"
    rec.opts.trim = False
    assert rec.lines() == ["wait(30);", "set_val(PS4_CROSS, 100);", "wait(50);", "wait(10);"]


def test_long_hold_splits_wait():
    rec = Recorder(Options(name="Hold"))
    v = [0] * 51
    v[A] = 100
    rec.feed(0, v)
    rec.finish(5000)                                  # 50 s
    lines = rec.lines()
    assert lines.count("wait(32767);") == 1 and lines.count("set_val(XB1_A, 100);") == 2


def test_sticks_excluded():
    rec = Recorder(Options(sticks=False))
    v = [0] * 51
    v[LX] = 90
    rec.feed(0, v)
    rec.finish(3)
    assert rec.lines() == []


# --- timing from the engine's monotonic timestamp (t_us) -------------------------------------------

def _frames(rec, spec):
    """spec: [(t_ms, ticks, {index: value})]; feeds them with timestamps."""
    for t_ms, ticks, vals in spec:
        v = [0] * 51
        for i, x in vals.items():
            v[i] = x
        rec.feed(ticks, v, tick_ms=10, t_us=int(t_ms * 1000))


def test_time_comes_from_timestamps_not_the_tick_counter():
    # A loop that publishes every 10.8 ms: the counter says 10 ticks (100 ms), the clock says 108 ms.
    rec = Recorder(Options(name="T", names=False))
    spec = [(0, 0, {})] + [(10.8 * k, k, {A: 100}) for k in range(1, 11)] + [(10.8 * 11, 11, {})]
    _frames(rec, spec)
    rec.finish()
    assert rec.lines() == ["set_val(19, 100);", "wait(110);"]          # 118.8-10.8 = 108 ms -> 11 ticks


def test_a_stalled_loop_does_not_lose_time():
    # The counter advanced by 1 across a 130 ms stall; the timestamps know better.
    rec = Recorder(Options(name="T", names=False, trim=False))
    _frames(rec, [(0, 0, {A: 100}), (10, 1, {A: 100}), (140, 2, {}), (150, 3, {})])
    rec.finish()
    assert rec.lines() == ["set_val(19, 100);", "wait(140);", "wait(10);"]


def test_tick_length_change_does_not_rescale_earlier_steps():
    # vm_tctrl: 10 ms ticks, then 20 ms ticks. Each step keeps the tick length it started with.
    rec = Recorder(Options(name="T", names=False, trim=False))
    v = [0] * 51
    v[A] = 100
    rec.feed(0, v, tick_ms=10, t_us=0)
    rec.feed(10, [0] * 51, tick_ms=10, t_us=100_000)         # A held 100 ms at 10 ms ticks
    rec.feed(15, [0] * 51, tick_ms=20, t_us=200_000)         # then idle 100 ms at 20 ms ticks
    rec.finish(16, 220_000)
    assert rec.lines() == ["set_val(19, 100);", "wait(100);", "wait(120);"]


def test_engine_restart_keeps_time_continuous():
    rec = Recorder(Options(name="T", names=False, trim=False))
    v = [0] * 51
    v[A] = 100
    rec.feed(5000, v, tick_ms=10, t_us=1_000_000)
    rec.feed(3, v, tick_ms=10, t_us=1_100_000)               # counter restarted, clock did not
    rec.feed(4, [0] * 51, tick_ms=10, t_us=1_150_000)
    rec.finish()
    assert rec.lines() == ["set_val(19, 100);", "wait(150);", "wait(10);"]


def test_frames_without_timestamps_still_work():
    rec = Recorder(Options(name="T", names=False))
    v = [0] * 51
    v[A] = 100
    rec.feed(0, v, tick_ms=10)
    rec.feed(4, [0] * 51, tick_ms=10)
    rec.finish()
    assert rec.lines() == ["set_val(19, 100);", "wait(40);"]


def test_duplicate_frames_of_one_snapshot_add_no_time():
    rec = Recorder(Options(name="T", names=False, trim=False))
    v = [0] * 51
    v[A] = 100
    for t_ms, ticks in ((0, 0), (0, 0), (10, 1), (10, 1), (20, 2)):
        rec.feed(ticks, v, tick_ms=10, t_us=t_ms * 1000)
    rec.feed(3, [0] * 51, tick_ms=10, t_us=30_000)
    rec.finish()
    assert rec.lines()[:2] == ["set_val(19, 100);", "wait(30);"]


def test_live_view_shows_only_the_tail_of_a_long_recording():
    rec = Recorder(Options(name="Long", names=False, trim=False))
    for k in range(1000):
        v = [0] * 51
        v[A] = 100 if k % 2 else 0
        rec.feed(k, v, tick_ms=10, t_us=k * 10_000)
    rec.finish()
    live = rec.tail_text(40)
    assert live.startswith("// ... ") and "earlier lines" in live
    assert live.count("\n") <= 42                              # the note + 40 lines + a trailing newline
    assert rec.tail_text(10_000) == rec.combo()               # short recordings show whole


def test_rounding_does_not_drift_over_many_steps():
    # 40 alternating steps of 14 ms each (1.4 ticks): rounding each step alone gives 1 tick every time
    # and the replay ends 160 ms early; rounding cumulative boundaries keeps it within half a tick.
    rec = Recorder(Options(name="T", names=False, trim=False))
    t = 0
    for k in range(40):
        v = [0] * 51
        v[A] = 100 if k % 2 == 0 else 0
        rec.feed(k, v, tick_ms=10, t_us=int(t * 1000))
        t += 14
    rec.feed(40, [0] * 51, tick_ms=10, t_us=int(t * 1000))
    counts = rec.tick_counts()
    emitted = 0
    for k, n in enumerate(counts[:40]):
        emitted += n * 10
        assert abs(emitted - 14 * (k + 1)) <= 5, (k, emitted)


def test_stick_noise_under_the_threshold_is_rest():
    rec = Recorder(Options(name="T", names=False, trim=False, stick_threshold=5))
    for k, lx in enumerate((0, 80, 80, 3, 2, -4, 0)):      # push, release, then rest noise
        v = [0] * 51
        v[LX] = lx
        rec.feed(k, v, tick_ms=10, t_us=k * 10_000)
    rec.finish()
    assert [s.values for s in rec.steps] == [{}, {LX: 80}, {}]
