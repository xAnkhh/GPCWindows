"""Regression tests for the Gate 6 VM review (memory/reports/2026-09-24-gate6-vm-review.md)."""
import time

import pytest

from harness import Rig
from gpcwindowsd.devices import indices as I
from gpcwindowsd.devices.normalize import RAW_MAX
from gpcwindowsd.vm import VMError


def test_h2_button_to_trigger_remap_outputs_trigger_raw():
    r = Rig("remap XB1_RB -> XB1_RT;\nremap XB1_RT -> XB1_RB;\nmain { }")
    r.hold(I.RB).tick()
    assert r.out(I.RT) == 100 and r.raw(I.RT) == RAW_MAX and r.raw(I.RB) == 0


def test_h2_stick_noise_does_not_press_a_button():
    r = Rig("remap XB1_LX -> XB1_A;\nmain { }")
    r.inp.val[I.LX], r.inp.raw[I.LX] = 0, 200
    r.tick()
    assert r.out(I.A) == 0 and r.raw(I.A) == 0
    r.set(I.LX, -80)
    r.tick()
    assert r.out(I.A) == 0 and r.raw(I.A) == 0          # saturated to the button band 0..100


def test_h2_swap_and_set_remapper_convert_raw():
    r = Rig("main { swap(XB1_RB, XB1_RT); }")
    r.hold(I.RB).tick()
    assert r.raw(I.RT) == RAW_MAX
    r = Rig("main { set_remapper(XB1_RB, XB1_LT); }")
    r.hold(I.RB).tick()
    assert r.raw(I.LT) == RAW_MAX


@pytest.mark.parametrize("src", [
    "main { line_oled(0, 0, 127, 63, 127, 1); line_oled(-5000, -5000, 5000, 5000, 127, 1); }",
    "main { rect_oled(0, 0, 100000, 100000, 1, 1); circle_oled(64, 32, 127, 1, 1); }",
])
def test_h3_oled_is_clipped_and_fast(src):
    r = Rig(src)
    t0 = time.perf_counter()
    r.tick()
    assert time.perf_counter() - t0 < 0.03


def test_h3_exponential_recursion_stops_with_vmerror():
    r = Rig("int v; function f(n) { if (n <= 0) return 1; return f(n - 1) + f(n - 1); }\nmain { v = f(30); }")
    t0 = time.perf_counter()
    with pytest.raises(VMError):
        r.tick()
    assert time.perf_counter() - t0 < 0.2


def test_m1_wait_after_slow_tick_is_not_shortened():
    r = Rig("int n; combo c { set_val(XB1_A, 100); wait(40); }\n"
            "main { n++; if (n == 1) { vm_tctrl(10); combo_run(c); } }")
    r.tick(6)
    assert r.series(I.A)[:4] == [100, 100, 100, 0]     # 20 + 10 + 10 ms ≥ 40


def test_m2_deep_recursion_is_a_vmerror():
    r = Rig("int v; function f(n) { return f(n + 1); }\nmain { v = f(0); }")
    with pytest.raises(VMError):
        r.tick()


def test_m3_set_remapper_bad_id_is_ignored():
    r = Rig("main { set_remapper(TRACE_1, XB1_A); set_remapper(XB1_A, 200); set_val(XB1_B, 100); }")
    r.tick()
    assert r.out(I.B) == 100


def test_m4_natives_wrap_in_16_bit_mode():
    r = Rig("main { set_val(TRACE_1, tan(90)); }", bits=16)
    r.tick()
    assert -32768 <= r.trace(1) <= 32767


def test_l1_image_negative_address_reads_nothing():
    r = Rig("const image im = { 1, 1, 128 };\nmain { image_oled(0, 0, 1, 0, addr(im) - 1); }")
    r.tick()
    assert sum(r.vm.oled.px) == 0


def test_n1_many_oled_draws_hit_the_deadline():
    r = Rig("int i; main { i = 0; while (i < 2000) { rect_oled(0, 0, 127, 63, 1, 1); circle_oled(64, 32, 60, 1, 1); i++; } }")
    t0 = time.perf_counter()
    with pytest.raises(VMError):
        r.tick()
    assert time.perf_counter() - t0 < 0.09
