"""Core VM semantics (directions Phase 6; D-037)."""
import pytest

from harness import Rig
from gpcwindows.gpc.builtins import functions
from gpcwindowsd.devices import indices as I
from gpcwindowsd.vm.natives import check_complete


def test_every_builtin_has_an_implementation():
    assert check_complete([n for n, f in functions().items() if f["kind"] == "function"]) == []


def test_passthrough_is_bit_exact():
    r = Rig("main { }")
    r.inp.val[I.LX], r.inp.raw[I.LX] = 37, 12345      # a raw value no Cronus value maps to exactly
    r.tick()
    assert r.raw(I.LX) == 12345 and r.out(I.LX) == 37


def test_set_val_last_writer_and_one_tick_only():
    r = Rig("int n; main { n++; if (n == 1) { set_val(XB1_A, 100); set_val(XB1_A, 0); set_val(XB1_B, 100); } }")
    r.tick()
    assert r.out(I.A) == 0 and r.out(I.B) == 100
    r.tick()
    assert r.out(I.B) == 0


def test_combo_wins_over_main_and_wait_timing():
    r = Rig("combo c { set_val(XB1_A, 100); wait(40); set_val(XB1_A, 0); wait(20); }\n"
            "main { set_val(XB1_A, 0); if (event_press(XB1_X)) combo_run(c); }")
    r.hold(I.X).tick()
    r.release(I.X).tick(8)
    assert r.series(I.A) == [100, 100, 100, 100, 0, 0, 0, 0, 0]


def test_wait_rounds_up_to_ticks():
    r = Rig("combo c { set_val(XB1_A, 100); wait(15); }\nmain { if (event_press(XB1_X)) combo_run(c); }")
    r.hold(I.X).tick(4)
    assert r.series(I.A) == [100, 100, 0, 0]


def test_step_statements_rerun_every_tick_of_the_wait():
    r = Rig("int n; combo c { n++; wait(50); }\nmain { if (event_press(XB1_X)) combo_run(c); set_val(TRACE_1, n); }")
    r.hold(I.X).tick(8)
    assert r.trace(1) == 5          # AL-035: once per tick while the 50 ms step lasts


def test_trailing_statements_last_one_tick_and_running_flag():
    r = Rig("combo c { wait(20); set_val(XB1_A, 100); }\n"
            "main { if (event_press(XB1_X)) combo_run(c); set_val(TRACE_1, combo_running(c)); }")
    r.hold(I.X).tick(5)
    assert r.series(I.A) == [0, 0, 100, 0, 0]


def test_call_runs_other_combo_to_completion():
    r = Rig("combo inner { set_val(XB1_B, 100); wait(20); }\n"
            "combo outer { set_val(XB1_A, 100); wait(10); call(inner); set_val(XB1_Y, 100); wait(10); }\n"
            "main { if (event_press(XB1_X)) combo_run(outer); }")
    r.hold(I.X).tick(5)
    assert r.series(I.A) == [100, 0, 0, 0, 0]
    assert r.series(I.B) == [0, 100, 100, 0, 0]
    assert r.series(I.Y) == [0, 0, 0, 100, 0]


def test_suspend_resume_keeps_position():
    r = Rig("combo c { set_val(XB1_A, 100); wait(30); set_val(XB1_B, 100); wait(30); }\n"
            "main { if (event_press(XB1_X)) combo_run(c); if (event_press(XB1_Y)) combo_suspend(c);"
            " if (event_press(XB1_LB)) combo_resume(c); set_val(TRACE_1, combo_current_step(c)); }")
    r.hold(I.X).tick(2)
    r.hold(I.Y).tick(3)
    assert r.series(I.A)[-3:] == [0, 0, 0]
    r.hold(I.LB).tick(1)
    assert r.out(I.A) == 100 and r.trace(1) == 0


def test_event_press_is_one_tick_and_ptime_counts():
    r = Rig("main { set_val(TRACE_1, event_press(XB1_A)); set_val(TRACE_2, get_ptime(XB1_A)); "
            "set_val(TRACE_3, event_release(XB1_A)); }")
    r.tick(3)
    r.hold(I.A).tick()
    assert r.trace(1) == 1 and r.trace(2) == 0
    r.tick(4)
    assert r.trace(1) == 0 and r.trace(2) == 40
    r.release(I.A).tick()
    assert r.trace(3) == 1


def test_event_press_ignores_set_val():
    r = Rig("main { set_val(XB1_A, 100); set_val(TRACE_1, event_press(XB1_A)); }")
    r.tick(3)
    assert r.trace(1) == 0


def test_get_brtime_holds_last_release_length():
    r = Rig("main { set_val(TRACE_1, get_brtime(XB1_A)); }")
    r.hold(I.A).tick()
    r.release(I.A).tick(6)        # released for 6 ticks → 50 ms counted after the release tick
    r.hold(I.A).tick(3)
    assert r.trace(1) == 60


def test_lval_is_previous_output():
    r = Rig("int n; main { n++; set_val(XB1_A, n * 10); set_val(TRACE_1, get_lval(XB1_A)); }")
    r.tick(3)
    assert r.trace(1) == 20


def test_remap_and_unmap():
    r = Rig("remap XB1_A -> XB1_B;\nremap XB1_B -> XB1_A;\nunmap XB1_X;\nmain { set_val(XB1_Y, get_val(XB1_A)); }")
    r.hold(I.A).hold(I.X)
    r.hold(I.X)
    r.tick()
    assert r.out(I.B) == 100 and r.out(I.A) == 0 and r.out(I.X) == 0 and r.out(I.Y) == 100


def test_block_tap_and_hold():
    src = "main { if (get_val(XB1_A)) block(XB1_A, 50); }"
    r = Rig(src)
    r.hold(I.A).tick(3)
    r.release(I.A).tick(2)
    assert r.series(I.A) == [0, 0, 0, 0, 0]
    r = Rig(src)
    r.hold(I.A).tick(8)
    assert r.series(I.A) == [0, 0, 0, 0, 0, 100, 100, 100]


def test_block_lets_the_scripts_own_set_val_through():
    # the doc's double-jump sample: block stops the controller's A, not the combo's (D-047)
    src = ("main { if (get_val(XB1_A)) { if (event_press(XB1_A)) combo_run(j); block(XB1_A, 50); } }\n"
           "combo j { set_val(XB1_A, 100); wait(30); }")
    r = Rig(src)
    r.hold(I.A).tick(8)
    assert r.series(I.A) == [100, 100, 100, 0, 0, 100, 100, 100]
    r = Rig(src)
    r.hold(I.A).tick(1).release(I.A).tick(6)
    assert r.series(I.A) == [100, 100, 100, 0, 0, 0, 0]


def test_block_all_inputs_and_saturation():
    r = Rig("main { set_val(XB1_RT, 250); set_val(XB1_LX, -300); }")
    r.tick()
    assert r.out(I.RT) == 100 and r.out(I.LX) == -100
    r = Rig("main { set_val(XB1_A, 100); block_all_inputs(); }")
    r.hold(I.B).tick()
    assert r.out(I.A) == 0 and r.out(I.B) == 0


def test_integer_semantics_both_modes():
    r = Rig("int a; main { a = 2147483647; a++; set_val(TRACE_1, a); set_val(TRACE_2, -7 / 2);"
            " set_val(TRACE_3, -7 % 2); set_val(TRACE_4, 40000); }")
    r.tick()
    assert (r.trace(1), r.trace(2), r.trace(3), r.trace(4)) == (-2147483648, -3, -1, -25536)
    r = Rig("int a; main { a = 32767; a++; set_val(TRACE_1, a); set_val(TRACE_2, 1 << 17); }", bits=16)
    r.tick()
    assert (r.trace(1), r.trace(2)) == (-32768, 2)


def test_division_by_zero_gives_zero():
    r = Rig("int z; main { set_val(TRACE_1, 5 / z); set_val(TRACE_2, 5 % z); }")
    r.tick()
    assert (r.trace(1), r.trace(2)) == (0, 0)


def test_short_circuit():
    r = Rig("int n; function f() { n++; return 1; }\nmain { if (0 && f()) { } if (1 || f()) { } set_val(TRACE_1, n); }")
    r.tick()
    assert r.trace(1) == 0


def test_array_aliasing_and_oob():
    r = Rig("int a[2]; int b; main { a[2] = 7; set_val(TRACE_1, b); set_val(TRACE_2, a[b + 100]); }")
    r.tick()
    assert (r.trace(1), r.trace(2)) == (7, 0)


def test_const_data_reads():
    r = Rig("data(1, 255, 1, 0x80); const int16 t[] = {-2, 300}; const int8 m[][] = {{1,2},{3,-4}};\n"
            "main { set_val(TRACE_1, dint16(1)); set_val(TRACE_2, t[0] + t[1]); set_val(TRACE_3, m[1][1]);"
            " set_val(TRACE_4, dint8(3)); }")
    r.tick()
    assert (r.trace(1), r.trace(2), r.trace(3), r.trace(4)) == (511, 298, -4, -128)


def test_switch_fallthrough_and_break():
    r = Rig("int v; int x; main { v = 1; switch (v) { case 1: { x = x + 1; } case 2: { x = x + 10; break; }"
            " case 3: { x = x + 100; } } set_val(TRACE_1, x); x = 0; }")
    r.tick()
    assert r.trace(1) == 11


def test_vm_tctrl_next_iteration_only_and_rtime():
    r = Rig("int n; main { n++; if (n == 2) vm_tctrl(-5); set_val(TRACE_1, get_rtime()); }")
    r.tick(4)
    assert r.vm.tick_ms == 10
    assert [h for h in r.history] and r.trace(1) == 10


def test_polar():
    r = Rig("main { set_polar(POLAR_RS, 90, 32767); set_val(TRACE_1, get_polar(POLAR_RS, POLAR_ANGLE));"
            " set_val(TRACE_2, get_polar(POLAR_RS, POLAR_RADIUS)); }")
    r.tick()
    assert r.raw(I.RY) == -32767 and r.trace(1) == 90 and r.trace(2) == 32767


def test_pvars_are_memory_only():
    r = Rig("main { set_val(TRACE_1, get_pvar(SPVAR_1, 5, 10, 7)); set_pvar(SPVAR_1, 9);"
            " set_val(TRACE_2, get_pvar(SPVAR_1, 5, 10, 7)); set_val(TRACE_3, get_slot()); }")
    r.tick()
    assert (r.trace(1), r.trace(2), r.trace(3)) == (7, 9, 1)


def test_runaway_loop_raises():
    from gpcwindowsd.vm import VMError
    r = Rig("int a; main { while (a < 10) { } }")
    with pytest.raises(VMError):
        r.tick()


def test_oled_print_draws_pixels():
    r = Rig('const string s = "Hi";\nmain { cls_oled(0); print(0, 0, OLED_FONT_SMALL, OLED_WHITE, addr(s)); }')
    r.tick()
    assert sum(r.vm.oled.px) > 10
