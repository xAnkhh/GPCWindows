"""Runtime tests for the implemented GPC built-ins."""
import math

from harness import Rig
from gpcwindows.gpc import intops
from gpcwindowsd.devices import indices as I
from gpcwindowsd.devices.normalize import RAW_MAX, val_to_raw_axis

RUMBLE_A, RUMBLE_B, RUMBLE_RT, RUMBLE_LT = 0, 1, 2, 3
LED_1, LED_2, LED_3, LED_4, LED_NONE = 0, 1, 2, 3, -1
PS5_R2, PS5_L2 = 4, 7
ADT_MODE, ADT_START, ADT_FORCE1 = 0, 1, 2


# =========================================================== bit functions (AF-39)
def test_bit_functions():
    r = Rig("int v; main { v = 0; set_bit(v, 3); set_val(TRACE_1, v); clear_bit(v, 3);"
            " set_val(TRACE_2, v); set_val(TRACE_3, test_bit(12, 2)); set_val(TRACE_4, test_bit(12, 0));"
            " set_bits(v, 5, 4, 7); set_val(TRACE_5, v); set_val(TRACE_6, get_bits(v, 4, 7)); }")
    r.tick()
    assert (r.trace(1), r.trace(2), r.trace(3), r.trace(4)) == (8, 0, 1, 0)
    assert (r.trace(5), r.trace(6)) == (80, 5)          # AF-39: var = (var & ~(mask<<i)) | ((v&mask)<<i)


def test_bit_index_wraps_to_width():
    # bit_index & (bits-1): index 35 on a 32-bit int hits bit 3, same as set_bit(v, 3)
    r = Rig("int v; main { set_bit(v, 35); set_val(TRACE_1, v); }")
    r.tick()
    assert r.trace(1) == 8


# =========================================================== math functions
def test_abs_inv():
    r = Rig("main { set_val(TRACE_1, abs(-7)); set_val(TRACE_2, abs(7)); set_val(TRACE_3, inv(7)); }")
    r.tick()
    assert (r.trace(1), r.trace(2), r.trace(3)) == (7, 7, -7)


def test_pow():
    r = Rig("main { set_val(TRACE_1, pow(2, 10)); set_val(TRACE_2, pow(-2, 3)); set_val(TRACE_3, pow(5, 0)); }")
    r.tick()
    assert (r.trace(1), r.trace(2), r.trace(3)) == (1024, -8, 1)


def test_isqrt():
    r = Rig("main { set_val(TRACE_1, isqrt(10)); set_val(TRACE_2, isqrt(0)); set_val(TRACE_3, isqrt(1)); }")
    r.tick()
    assert (r.trace(1), r.trace(2), r.trace(3)) == (3, 0, 1)   # doc: isqrt(10)=3


def test_random_inclusive_bounds_and_swap():
    # AF-05: inclusive of max; swapped when min > max
    r = Rig("main { set_val(TRACE_1, random(5, 5)); set_val(TRACE_2, random(9, 3)); }")
    r.tick()
    assert r.trace(1) == 5
    assert 3 <= r.trace(2) <= 9
    r = Rig("int lo; int hi; int n; main { lo = 0; hi = 100; n = random(lo, hi); "
            "set_val(TRACE_1, n >= lo && n <= hi); }")
    for _ in range(200):
        r.tick()
        assert r.trace(1) == 1


def test_clamp_min_max():
    r = Rig("main { set_val(TRACE_1, clamp(150, 0, 100)); set_val(TRACE_2, clamp(-5, 0, 100));"
            " set_val(TRACE_3, min(4, 9)); set_val(TRACE_4, max(4, 9)); }")
    r.tick()
    assert (r.trace(1), r.trace(2), r.trace(3), r.trace(4)) == (100, 0, 4, 9)


# =========================================================== trigonometry (AF-33-adjacent)
def test_sin_cos_tan_golden():
    r = Rig("main { set_val(TRACE_1, sin(30)); set_val(TRACE_2, cos(60)); set_val(TRACE_3, tan(45)); }")
    r.tick()
    assert (r.trace(1), r.trace(2), r.trace(3)) == (5000, 5000, 10000)


def test_tan_at_90_is_clamped_not_infinite():
    r = Rig("main { set_val(TRACE_1, tan(90)); set_val(TRACE_2, tan(270)); }")
    r.tick()
    assert (r.trace(1), r.trace(2)) == (572900, -572900)      # D-037: undocumented, tan(89deg)x10000


def test_asin_acos_atan2():
    r = Rig("main { set_val(TRACE_1, asin(10000)); set_val(TRACE_2, acos(10000)); "
            "set_val(TRACE_3, atan2(0, 0)); set_val(TRACE_4, atan2(10000, 10000)); }")
    r.tick()
    assert (r.trace(1), r.trace(2), r.trace(3), r.trace(4)) == (90, 0, 0, 45)


# =========================================================== polar / analog (AF-33, A-011, A-020, D-037)
def test_get_ipolar_reads_raw_input_not_script_writes():
    """get_ipolar mirrors get_ival (AF-31/AL-038 sibling): input layer, unaffected by set_polar
    in the same tick, unlike get_polar which reads the post-script working value."""
    r = Rig("main { set_polar(POLAR_RS, 90, 0); set_val(TRACE_1, get_polar(POLAR_RS, POLAR_RADIUS));"
            " set_val(TRACE_2, get_ipolar(POLAR_RS, POLAR_RADIUS)); }")
    r.hold(I.RX, 100).hold(I.RY, 0)          # raw ~32767 on RX
    r.tick()
    assert r.trace(1) == 0                   # script zeroed the radius via set_polar
    assert r.trace(2) == RAW_MAX             # get_ipolar still sees the original input


def test_set_polar2_writes_analog_ghost():
    r = Rig("main { set_polar2(POLAR_GHOST, 60, 10000); set_val(TRACE_1, get_val(ANALOG_GHOSTX));"
            " set_val(TRACE_2, get_val(ANALOG_GHOSTY)); }")
    r.tick()
    assert (r.trace(1), r.trace(2)) == (4999, -8660)         # AF-33 golden sample


# =========================================================== output-stage transforms (AF-37, approximate)
def test_sensitivity_piecewise_curve():
    r = Rig("main { set_val(XB1_LY, 25); sensitivity(XB1_LY, 50, 100); set_val(TRACE_1, get_val(XB1_LY)); }")
    r.tick()
    assert r.trace(1) == 25                  # AF-37: (0,0)-(mid,50) segment, mid=50 sens=100 => identity
    r = Rig("main { set_val(XB1_LY, 75); sensitivity(XB1_LY, 50, 100); set_val(TRACE_1, get_val(XB1_LY)); }")
    r.tick()
    assert r.trace(1) == 75                  # (mid,50)-(100,100) segment is also identity here
    r = Rig("main { set_val(XB1_LY, 80); sensitivity(XB1_LY, NOT_USE, 50); set_val(TRACE_1, get_val(XB1_LY)); }")
    r.tick()
    assert r.trace(1) == 40                  # NOT_USE: plain out = in*sens/100


def test_deadzone_linear_and_circle():
    r = Rig("main { set_val(XB1_LX, 50); deadzone(XB1_LX, NOT_USE, 10, 0); set_val(TRACE_1, get_val(XB1_LX)); }")
    r.tick()
    assert r.trace(1) == 60                  # AF-37: out = sign(in)*min(100, |in|+dz)
    r = Rig("main { set_val(XB1_LX, 30); set_val(XB1_LY, 40); deadzone(XB1_LX, XB1_LY, DZ_CIRCLE, 10);"
            " set_val(TRACE_1, get_val(XB1_LX)); set_val(TRACE_2, get_val(XB1_LY)); }")
    r.tick()
    assert (r.trace(1), r.trace(2)) == (36, 48)   # vector (30,40) len 50 -> len 60, same direction


def test_stickize_clamps_vector_and_141_disables():
    r = Rig("main { set_val(XB1_LX, 100); set_val(XB1_LY, 100); stickize(XB1_LX, XB1_LY, 100); }")
    r.hold(I.LX, 100).hold(I.LY, 100)
    r.tick()
    mag = math.hypot(r.raw(I.LX), r.raw(I.LY))
    assert mag <= RAW_MAX + 1 and r.raw(I.LX) == r.raw(I.LY) and r.raw(I.LX) > 0
    r = Rig("main { stickize(XB1_LX, XB1_LY, 141); }")     # AF-37 ZL note: 141 == no clamp
    r.hold(I.LX, 100).hold(I.LY, 100)
    r.tick()
    assert r.raw(I.LX) == val_to_raw_axis(100) and r.raw(I.LY) == val_to_raw_axis(100)


# =========================================================== combo control not covered by test_core_vm
def test_combo_restart_resets_to_step_zero():
    r = Rig("combo c { set_val(XB1_A, 100); wait(30); set_val(XB1_B, 100); wait(30); }\n"
            "main { if (event_press(XB1_X)) combo_run(c); if (event_press(XB1_Y)) combo_restart(c);"
            " set_val(TRACE_1, combo_current_step(c)); }")
    r.hold(I.X).tick(4)                       # into step 1 (B) by tick 4
    assert r.trace(1) == 1
    r.release(I.X).hold(I.Y).tick(1)
    assert r.trace(1) == 0                    # restarted to step 0
    assert r.out(I.A) == 100


def test_combo_stop_all_suspend_all_resume_all():
    r = Rig("combo a { set_val(XB1_A, 100); wait(100); }\ncombo b { set_val(XB1_B, 100); wait(100); }\n"
            "main { if (event_press(XB1_X)) { combo_run(a); combo_run(b); } if (event_press(XB1_Y)) combo_suspend_all();"
            " if (event_press(XB1_LB)) combo_resume_all(); if (event_press(XB1_RB)) combo_stop_all();"
            " set_val(TRACE_1, combo_running(a)); set_val(TRACE_2, combo_running(b)); }")
    r.hold(I.X).tick(1)
    assert (r.trace(1), r.trace(2)) == (1, 1)
    r.release(I.X).hold(I.Y).tick(1)
    r.release(I.Y).tick(1)
    assert r.out(I.A) == 0 and r.out(I.B) == 0    # suspended: no output this tick
    r.hold(I.LB).tick(1)
    assert r.out(I.A) == 100 and r.out(I.B) == 100  # resumed
    r.release(I.LB).hold(I.RB).tick(1)
    assert (r.trace(1), r.trace(2)) == (0, 0)     # stop_all


def test_combo_stop_and_combo_suspended():
    r = Rig("combo c { set_val(XB1_A, 100); wait(100); }\n"
            "main { if (event_press(XB1_X)) combo_run(c); if (event_press(XB1_Y)) combo_suspend(c);"
            " if (event_press(XB1_LB)) combo_stop(c); set_val(TRACE_1, combo_suspended(c));"
            " set_val(TRACE_2, combo_running(c)); }")
    r.hold(I.X).tick(1)
    assert (r.trace(1), r.trace(2)) == (0, 1)
    r.release(I.X).hold(I.Y).tick(1)
    assert r.trace(1) == 1                          # combo_suspended: TRUE
    r.release(I.Y).hold(I.LB).tick(1)
    assert r.trace(2) == 0                          # combo_stop: not running any more


def test_combo_step_time_left_counts_down():
    # D-037 tick order (sample->main->combos): main reads combo_step_time_left BEFORE this
    # tick's combo advance runs, so it lags one tick behind entering the wait.
    r = Rig("combo c { set_val(XB1_A, 100); wait(50); }\n"
            "main { if (event_press(XB1_X)) combo_run(c); set_val(TRACE_1, combo_step_time_left(c)); }")
    r.hold(I.X).tick(1)
    left1 = r.trace(1)                            # not entered yet this tick: 0
    r.release(I.X).tick(1)
    left2 = r.trace(1)                             # after tick 1's advance: entered, left=50-10=40
    r.tick(1)
    left3 = r.trace(1)
    assert (left1, left2, left3) == (0, 40, 30)


# =========================================================== identifiers / device
def test_get_ival_is_raw_input_unaffected_by_swap():
    r = Rig("main { swap(XB1_A, XB1_B); set_val(TRACE_1, get_ival(XB1_A)); set_val(TRACE_2, get_val(XB1_A)); }")
    r.hold(I.A).tick()
    assert r.trace(1) == 100                      # get_ival: raw input value, untouched by swap
    assert r.trace(2) == 0                         # get_val: working value, after swap


def test_swap_exchanges_working_and_raw():
    r = Rig("main { swap(XB1_LX, XB1_RX); }")
    r.hold(I.LX, 40).hold(I.RX, -20)
    r.tick()
    assert r.out(I.LX) == -20 and r.out(I.RX) == 40


def test_get_controller_and_get_console_defaults():
    r = Rig("main { set_val(TRACE_1, get_console()); set_val(TRACE_2, get_controller()); }")
    r.tick()
    assert r.trace(1) == 2                         # PIO_XB360 (D-031)
    assert r.trace(2) == 0                         # PIO_NONE until a pad is captured


def test_get_battery_wired_default():
    r = Rig("main { set_val(TRACE_1, get_battery()); }")
    r.tick()
    assert r.trace(1) == 10                        # documented: wired/no battery = 10


def test_get_ctrlbutton_stub():
    r = Rig("main { set_val(TRACE_1, get_ctrlbutton()); }")
    r.tick()
    assert r.trace(1) == 0


def test_get_slot_and_load_slot_are_no_ops():
    r = Rig("main { load_slot(3); set_val(TRACE_1, get_slot()); }")   # D-013: no slots
    r.tick()
    assert r.trace(1) == 1


def test_get_info_selectors_default_hip():
    r = Rig("main { set_val(TRACE_1, get_info(PENDING_CONFIG)); set_val(TRACE_2, get_info(ACTIVE_CONFIG));"
            " set_val(TRACE_3, get_info(ZENLINK_STATUS)); }")
    r.tick()
    assert (r.trace(1), r.trace(2), r.trace(3)) == (0, 0, 0)   # HIP=0 (directions 6.11); ZENLINK_STATUS: only (0,1) return info_config


def test_ps4_authtimeout_never_times_out():
    r = Rig("main { set_val(TRACE_1, ps4_authtimeout()); }")
    r.tick()
    assert r.trace(1) == 17                        # proposals #1: constant above the NOTIFY range


def test_output_reconnection_is_a_no_op():
    r = Rig("main { output_reconnection(); set_val(TRACE_1, 1); }")
    r.tick()
    assert r.trace(1) == 1


def test_output_protocol_is_rejected_at_compile_time():
    # AF-12: output_protocol is not a real function of the original device; the 32-bit compiler rejects any call
    # (legacy 16-bit only warns and runs a no-op stub: coverage case output_protocol_16bit_noop).
    from gpcwindows.gpc import compile_source
    res = compile_source("main { output_protocol(1); }")
    assert not res.ok
    assert any("ZLN5002" in d.format() for d in res.errors)


def test_turn_off_is_a_no_op():
    r = Rig("main { turn_off(); set_val(TRACE_1, 1); }")
    r.tick()
    assert r.trace(1) == 1                          # doesn't raise, does nothing observable


def test_wiimote_stubs_always_false():
    r = Rig("main { set_val(TRACE_1, wiir_offscreen()); set_val(TRACE_2, wii_offscreen()); }")
    r.tick()
    assert (r.trace(1), r.trace(2)) == (0, 0)


def test_keyboard_stubs_always_zero():
    r = Rig("main { set_val(TRACE_1, get_keyboard(4)); set_val(TRACE_2, get_modifiers(255)); }")
    r.tick()
    assert (r.trace(1), r.trace(2)) == (0, 0)


def test_get_mk_set_mk_are_rejected_at_compile_time():
    # AF-24: get_mk/set_mk were removed in version 1.0.2 of the official compiler; the compiler errors on any use.
    from gpcwindows.gpc import compile_source
    res = compile_source("main { get_mk(0); }")
    assert not res.ok
    assert any("ZLN5002" in d.format() for d in res.errors)
    res2 = compile_source("main { set_mk(0); }")
    assert not res2.ok
    assert any("ZLN5002" in d.format() for d in res2.errors)


def test_ps4_touchpad_neutral_and_ps4_set_touchpad_records_output():
    r = Rig("main { set_val(TRACE_1, ps4_touchpad(1)); set_val(TRACE_2, ps4_touchpad(2));"
            " ps4_set_touchpad(150, -150); }")
    r.tick()
    assert (r.trace(1), r.trace(2)) == (0, 0)       # no host touch data: neutral
    assert r.vm.touch_out == (100, -100)            # clamped to -100..100


# =========================================================== rumble (RumbleControl; emulator-behavior-proposals #3)
def test_get_rumble_reflects_game_request_not_override():
    r = Rig("main { set_rumble(RUMBLE_A, 75); set_val(TRACE_1, get_rumble(RUMBLE_A)); }")
    r.tick()
    assert r.trace(1) == 0                          # get_rumble is the GAME's request (still 0), not the override
    assert r.host.rumble.override[RUMBLE_A] == 75


def test_block_rumble_and_reset_rumble():
    r = Rig("main { set_rumble(RUMBLE_B, 40); block_rumble(); }")
    r.tick()
    assert r.host.rumble.blocked is True
    assert r.host.rumble.override[RUMBLE_B] == 40
    r2 = Rig("main { set_rumble(RUMBLE_A, 40); block_rumble(); reset_rumble(); }")
    r2.tick()
    assert r2.host.rumble.blocked is False
    assert r2.host.rumble.override == [None, None, None, None]


# =========================================================== LEDs (AF-38, AF-41)
def test_set_led_get_led_roundtrip():
    r = Rig("main { set_led(LED_2, 3); set_val(TRACE_1, get_led(LED_2)); }")
    r.tick()
    assert r.trace(1) == 3


def test_set_ledx_zero_blinks_turns_led_on_immediately():
    r = Rig("main { set_ledx(LED_1, 0); set_val(TRACE_1, get_led(LED_1)); set_val(TRACE_2, get_ledx()); }")
    r.tick()
    assert (r.trace(1), r.trace(2)) == (1, 0)       # AF-38/ZL core-built-ins:981: 0 blinks -> steady on, not "blinking"


def test_set_ledx_positive_blinks_reports_ledx_active():
    r = Rig("main { set_ledx(LED_1, 5); set_val(TRACE_1, get_ledx()); }")
    r.tick()
    assert r.trace(1) == 1
    r2 = Rig("main { set_ledx(LED_1, 5); set_ledx(LED_NONE, 0); set_val(TRACE_1, get_ledx()); }")
    r2.tick()
    assert r2.trace(1) == 0                          # LED_NONE cancels all blinking


def test_reset_leds_clears_state():
    r = Rig("main { set_led(LED_1, 3); set_ledx(LED_2, 5); reset_leds(); set_val(TRACE_1, get_led(LED_1));"
            " set_val(TRACE_2, get_ledx()); }")
    r.tick()
    assert (r.trace(1), r.trace(2)) == (0, 0)         # back to console control (0) and no blink


# =========================================================== lightbar (A-006)
def test_set_rgb_and_get_ps4_lbar_channels():
    r = Rig("main { set_rgb(10, 20, 30); set_val(TRACE_1, get_ps4_lbar(DS4_BLUE)); "
            "set_val(TRACE_2, get_ps4_lbar(DS4_RED)); set_val(TRACE_3, get_ps4_lbar(DS4_GREEN)); }")
    r.tick()
    assert (r.trace(1), r.trace(2), r.trace(3)) == (30, 10, 20)
    assert r.host.lightbar_out == (10, 20, 30)


def test_set_hsb_pure_red():
    r = Rig("main { set_hsb(0, 100, 100); set_val(TRACE_1, get_ps4_lbar(DS4_RED));"
            " set_val(TRACE_2, get_ps4_lbar(DS4_GREEN)); set_val(TRACE_3, get_ps4_lbar(DS4_BLUE)); }")
    r.tick()
    assert (r.trace(1), r.trace(2), r.trace(3)) == (255, 0, 0)


def test_get_ps4_lbar_game_channels_use_host_game_lightbar():
    r = Rig("main { set_val(TRACE_1, get_ps4_lbar(PS4_BLUE)); }")
    r.tick()
    assert r.trace(1) == 0                            # Host.game_lightbar() default (0,0,0)


def test_set_ps4_lbar_dialect_order():
    # A-006: 32-bit RGB, legacy 16-bit BRG
    r = Rig("main { set_ps4_lbar(10, 20, 30); }")
    r.tick()
    assert r.host.lightbar_out == (10, 20, 30)
    r = Rig("main { set_ps4_lbar(10, 20, 30); }", bits=16)
    r.tick()
    assert r.host.lightbar_out == (20, 30, 10)         # legacy call order is (B, R, G)


# =========================================================== PS5 adaptive triggers (AF-34, A-008)
def test_get_adt_neutral_without_game_feed():
    r = Rig("main { set_val(TRACE_1, get_adt(PS5_R2, PS5_ADT_MODE)); }")
    r.tick()
    assert r.trace(1) == 0                             # no console feed: neutral (hardware stub)


def test_set_adt_writes_override_not_visible_through_get_adt():
    """set_adt controls what's forwarded to the pad (host.adt.over); get_adt reads the game's
    report (host.adt.game), so the two don't round-trip in-script. This is the documented split
    (get_adt = 'sent by the game/console', proposals #2)."""
    r = Rig("main { set_adt(PS5_R2, PS5_ADT_MODE, 0x25); set_val(TRACE_1, get_adt(PS5_R2, PS5_ADT_MODE)); }")
    r.tick()
    assert r.trace(1) == 0
    assert r.host.adt.over[PS5_R2][ADT_MODE] == 0x25


def test_adt_setx_and_adt_cmp_record_roundtrip():
    src = ("data(1,2,3,4,5,6,7,8,9,10,11);\n"
           "main { adt_setx(PS5_R2, 0); set_val(TRACE_1, adt_cmp(PS5_R2, 0)); adt_off(PS5_R2);"
           " set_val(TRACE_2, adt_cmp(PS5_R2, 0)); }")
    r = Rig(src)
    r.tick()
    assert (r.trace(1), r.trace(2)) == (1, 0)


def test_adt_off_no_argument_clears_both_triggers():
    src = ("data(9,9,9,9,9,9,9,9,9,9,9);\n"
           "main { adt_setx(PS5_R2, 0); adt_setx(PS5_L2, 0); adt_off(); set_val(TRACE_1, adt_cmp(PS5_R2, 0));"
           " set_val(TRACE_2, adt_cmp(PS5_L2, 0)); }")
    r = Rig(src)
    r.tick()
    assert (r.trace(1), r.trace(2)) == (0, 0)


# =========================================================== OLED (D-037 OLED section)
def test_pixel_oled_sets_one_pixel():
    r = Rig("main { cls_oled(OLED_BLACK); pixel_oled(5, 6, OLED_WHITE); }")
    r.tick()
    assert r.vm.oled.px[6 * 128 + 5] == 1
    assert sum(r.vm.oled.px) == 1


def test_line_oled_draws_diagonal_endpoints():
    r = Rig("main { cls_oled(OLED_BLACK); line_oled(0, 0, 3, 3, 1, OLED_WHITE); }")
    r.tick()
    assert r.vm.oled.px[0] == 1 and r.vm.oled.px[3 * 128 + 3] == 1


def test_rect_oled_outline_vs_fill():
    r = Rig("main { cls_oled(OLED_BLACK); rect_oled(0, 0, 5, 5, FALSE, OLED_WHITE); }")
    r.tick()
    outline = sum(r.vm.oled.px)
    r2 = Rig("main { cls_oled(OLED_BLACK); rect_oled(0, 0, 5, 5, TRUE, OLED_WHITE); }")
    r2.tick()
    assert sum(r2.vm.oled.px) == 25 and outline < 25 and r2.vm.oled.px[2 * 128 + 2] == 1


def test_circle_oled_draws_pixels():
    r = Rig("main { cls_oled(OLED_BLACK); circle_oled(10, 10, 3, TRUE, OLED_WHITE); }")
    r.tick()
    assert r.vm.oled.px[10 * 128 + 10] == 1 and sum(r.vm.oled.px) > 5


def test_putc_oled_and_puts_oled_draw_text():
    r = Rig('main { cls_oled(OLED_BLACK); putc_oled(1, 65); puts_oled(0, 0, OLED_FONT_SMALL, 1, OLED_WHITE); }')
    r.tick()
    assert sum(r.vm.oled.px) > 0


def test_printf_is_an_alias_for_print():
    r = Rig('const string s = "A";\nmain { cls_oled(0); printf(0, 0, OLED_FONT_SMALL, OLED_WHITE, addr(s)); }')
    r.tick()
    assert sum(r.vm.oled.px) > 0


def test_image_oled_draws_bitmap():
    # data: width=2, height=2, then 1 byte of bits (MSB first): top-left and top-right set
    src = "data(2, 2, 0b11000000);\nmain { cls_oled(OLED_BLACK); image_oled(0, 0, OLED_WHITE, FALSE, 0); }"
    r = Rig(src)
    r.tick()
    assert r.vm.oled.px[0] == 1 and r.vm.oled.px[1] == 1 and r.vm.oled.px[128] == 0


# =========================================================== data / const readers (AL-009-adjacent)
def test_dint32_and_dbyte_aliases():
    r = Rig("data(0xFF, 0xFF, 0xFF, 0xFF, 5, 0, 0, 0);\n"
            "main { set_val(TRACE_1, dint32(0)); set_val(TRACE_2, dbyte(4)); set_val(TRACE_3, dchar(4));"
            " set_val(TRACE_4, dword(4)); }")
    r.tick()
    assert r.trace(1) == -1                 # 0xFFFFFFFF signed 32-bit
    assert (r.trace(2), r.trace(3), r.trace(4)) == (5, 5, 5)


def test_duint8_unsigned_byte_read():
    r = Rig("data(0xFF, 0x01);\nmain { set_val(TRACE_1, duint8(0)); set_val(TRACE_2, duint8(1)); }")
    r.tick()
    assert (r.trace(1), r.trace(2)) == (255, 1)     # unsigned: 0xFF stays 255, unlike dint8's -1


def test_duint16_wraps_in_16bit_mode():
    # AF-40: duint16 wraps (not saturates) above 32767 in 16-bit mode
    r = Rig("data(0x00, 0x80);\nmain { set_val(TRACE_1, duint16(0)); }", bits=16)
    r.tick()
    assert r.trace(1) == -32768


def test_addr_gives_data_blob_offset():
    r = Rig("data(1,2,3);\nconst int8 arr[] = {9, 8, 7};\n"
            "main { set_val(TRACE_1, dint8(addr(arr))); set_val(TRACE_2, dint8(addr(arr) + 1)); }")
    r.tick()
    assert (r.trace(1), r.trace(2)) == (9, 8)


# =========================================================== bvar / eeprom / remapper
def test_get_bvar_set_bvar_roundtrip_and_wraps_16bit():
    r = Rig("main { set_bvar(10, 70000); set_val(TRACE_1, get_bvar(10)); set_bvar(11, -5); "
            "set_val(TRACE_2, get_bvar(11)); }")
    r.tick()
    assert r.trace(1) == intops.wrap(70000, 16)       # A-016: stored as signed 16-bit
    assert r.trace(2) == -5


def test_bvar_out_of_range_reads_0_writes_ignored():
    # Use a variable index: a constant out-of-range index is a compile-time error (GPC5153).
    r = Rig("int i; main { i = 2000; set_bvar(i, 5); set_val(TRACE_1, get_bvar(i)); i = -1;"
            " set_val(TRACE_2, get_bvar(i)); }")
    r.tick()
    assert (r.trace(1), r.trace(2)) == (0, 0)


def test_save_eeprom_is_a_no_op():
    r = Rig("main { save_eeprom(); set_val(TRACE_1, 1); }")
    r.tick()
    assert r.trace(1) == 1


def test_set_remapper_runtime_output_mapping():
    r = Rig("main { if (event_press(XB1_X)) set_remapper(XB1_A, XB1_B); }")
    r.hold(I.A, 42).hold(I.X).tick()
    assert r.out(I.B) == 42 and r.out(I.A) == 42       # A is still its own output too (language.md 8.1)


def test_set_remapper_same_source_replaces_previous_target():
    # A-027: a later set_remapper call with the same `from` replaces the earlier mapping
    r = Rig("main { if (event_press(XB1_X)) { set_remapper(XB1_A, XB1_B); set_remapper(XB1_A, XB1_Y); } }")
    r.hold(I.A, 55).hold(I.X).tick()
    assert r.out(I.Y) == 55
    assert r.out(I.B) == 0
