"""VM cases used with a simulated clock. These tests do not require a controller."""
import json
import os
from dataclasses import dataclass, field

from gpcwindowsd.devices import indices as I

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@dataclass
class Case:
    covers: tuple
    src: str
    traces: dict = field(default_factory=dict)      # {n: value} for TRACE_n
    out: dict = field(default_factory=dict)         # {index: value} final output values
    steps: list = field(default_factory=list)       # [({index: value}, ticks)]
    bits: int = 32
    check: object = None                            # check(obs) -> None, obs = observe dict
    e2e_traces: dict = None                         # overrides traces on the real engine (host differs)
    name: str = ""

    def __post_init__(self):
        if not self.name:
            self.name = self.covers[0]


def _ids():
    with open(os.path.join(ROOT, "docs", "IDENTIFIERS.json")) as f:
        return json.load(f)


def verify(case, obs, traces=None):
    """Assert a case's expectations against an observation (VM Rig or engine snapshot)."""
    want = case.traces if traces is None else traces
    for n, v in want.items():
        assert obs["traces"][n - 1] == v, f"{case.name}: TRACE_{n} = {obs['traces'][n - 1]}, want {v}"
    for idx, v in case.out.items():
        assert obs["output"][idx] == v, f"{case.name}: output[{idx}] = {obs['output'][idx]}, want {v}"
    if case.check is not None:
        res = case.check(obs)
        assert res is not False and not isinstance(res, BaseException), f"{case.name}: check failed: {res!r}"


# ------------------------------------------------------------------ helpers for checks
def _oled_on(obs, x, y):
    return obs["oled"][y * 128 + x] == 1


def _oled_count(obs):
    return sum(obs["oled"])


# ------------------------------------------------------------------ functions
FUNCTIONS = [
    Case(("fn:set_bit", "fn:clear_bit", "fn:test_bit", "fn:set_bits", "fn:get_bits"),
         "int v; main { v = 0; set_bit(v, 3); set_val(TRACE_1, v); clear_bit(v, 3);"
         " set_val(TRACE_2, v); set_val(TRACE_3, test_bit(12, 2)); set_val(TRACE_4, test_bit(12, 0));"
         " set_bits(v, 5, 4, 7); set_val(TRACE_5, v); set_val(TRACE_6, get_bits(v, 4, 7)); }",
         traces={1: 8, 2: 0, 3: 1, 4: 0, 5: 80, 6: 5}),
    Case(("fn:abs", "fn:inv", "fn:pow", "fn:isqrt", "fn:min", "fn:max"),
         "main { set_val(TRACE_1, abs(-7)); set_val(TRACE_2, inv(7)); set_val(TRACE_3, pow(2, 10));"
         " set_val(TRACE_4, isqrt(10)); set_val(TRACE_5, min(4, 9)); set_val(TRACE_6, max(4, 9)); }",
         traces={1: 7, 2: -7, 3: 1024, 4: 3, 5: 4, 6: 9}),
    Case(("fn:random", "fn:clamp"),
         "int n; int bad; main { n = random(3, 9); if (n < 3 || n > 9) bad = 1;"
         " set_val(TRACE_1, random(5, 5)); set_val(TRACE_2, bad); set_val(TRACE_3, clamp(150, 0, 100));"
         " set_val(TRACE_4, clamp(-5, 0, 100)); }",
         traces={1: 5, 2: 0, 3: 100, 4: 0}),
    Case(("fn:sin", "fn:cos", "fn:tan", "fn:asin", "fn:acos", "fn:atan2"),
         "main { set_val(TRACE_1, sin(30)); set_val(TRACE_2, cos(60)); set_val(TRACE_3, tan(45));"
         " set_val(TRACE_4, asin(10000)); set_val(TRACE_5, acos(10000)); set_val(TRACE_6, atan2(10000, 10000)); }",
         traces={1: 5000, 2: 5000, 3: 10000, 4: 90, 5: 0, 6: 45}),
    # combos
    Case(("fn:combo_run", "fn:combo_running", "fn:wait", "fn:combo_current_step"),
         "int seen; combo c { set_val(XB1_A, 100); wait(30); set_val(XB1_B, 100); wait(1000); }\n"
         "main { if (event_press(XB1_X)) combo_run(c); if (combo_running(c)) seen = 1;"
         " set_val(TRACE_1, seen); set_val(TRACE_2, combo_current_step(c)); }",
         steps=[({I.X: 100}, 12)], traces={1: 1, 2: 1}, out={I.B: 100, I.A: 0}),
    Case(("fn:combo_stop", "fn:combo_suspend", "fn:combo_suspended", "fn:combo_resume"),
         "int s; combo c { set_val(XB1_A, 100); wait(2000); }\n"
         "main { if (event_press(XB1_X)) combo_run(c); if (event_press(XB1_Y)) combo_suspend(c);"
         " if (combo_suspended(c)) s = 1; if (event_press(XB1_LB)) combo_resume(c);"
         " if (event_press(XB1_RB)) combo_stop(c); set_val(TRACE_1, s); set_val(TRACE_2, combo_running(c)); }",
         steps=[({I.X: 100}, 5), ({I.X: 0, I.Y: 100}, 5), ({I.Y: 0, I.LB: 100}, 5), ({I.LB: 0}, 5)],
         traces={1: 1, 2: 1}, out={I.A: 100}),
    Case(("fn:combo_stop", "fn:combo_running"),
         "combo c { set_val(XB1_A, 100); wait(2000); }\n"
         "main { if (event_press(XB1_X)) combo_run(c); if (event_press(XB1_RB)) combo_stop(c);"
         " set_val(TRACE_1, combo_running(c)); }",
         steps=[({I.X: 100}, 5), ({I.X: 0, I.RB: 100}, 5)], traces={1: 0}, out={I.A: 0},
         name="combo_stop_stops"),
    Case(("fn:combo_restart", "fn:combo_step_time_left"),
         "int rs; int back; int tl; combo c { set_val(XB1_A, 100); wait(30); set_val(XB1_B, 100); wait(3000); }\n"
         "main { if (event_press(XB1_X)) combo_run(c); if (combo_current_step(c) == 1 && combo_step_time_left(c) > 2000) tl = 1;"
         " if (event_press(XB1_Y)) { combo_restart(c); rs = 1; } if (rs && combo_current_step(c) == 0) back = 1;"
         " set_val(TRACE_1, tl); set_val(TRACE_2, back); }",
         steps=[({I.X: 100}, 10), ({I.X: 0, I.Y: 100}, 1)], traces={1: 1, 2: 1}),
    Case(("fn:combo_stop_all", "fn:combo_suspend_all", "fn:combo_resume_all"),
         "int s; combo a { set_val(XB1_A, 100); wait(3000); }\ncombo b { set_val(XB1_B, 100); wait(3000); }\n"
         "main { if (event_press(XB1_X)) { combo_run(a); combo_run(b); } if (event_press(XB1_Y)) combo_suspend_all();"
         " if (combo_suspended(a) && combo_suspended(b)) s = 1;"
         " if (event_press(XB1_LB)) combo_resume_all(); if (event_press(XB1_RB)) combo_stop_all();"
         " set_val(TRACE_1, s); set_val(TRACE_2, combo_running(a) + combo_running(b)); }",
         steps=[({I.X: 100}, 5), ({I.X: 0, I.Y: 100}, 5), ({I.Y: 0, I.LB: 100}, 5), ({I.LB: 0, I.RB: 100}, 5)],
         traces={1: 1, 2: 0}, out={I.A: 0, I.B: 0}),
    Case(("fn:call",),
         "int n; combo inner { n = n + 1; wait(10); }\ncombo outer { call(inner); set_val(TRACE_2, 7); wait(3000); }\n"
         "main { if (event_press(XB1_X)) combo_run(outer); set_val(TRACE_1, n > 0); }",
         steps=[({I.X: 100}, 8)], traces={1: 1, 2: 7}),
    # device / time
    Case(("fn:get_rtime", "fn:vm_tctrl"),
         "main { vm_tctrl(-5); set_val(TRACE_1, get_rtime()); }",      # AL-028: sets the next iteration only
         steps=[({}, 8)],
         check=lambda o: (o["tick_ms"] == 5 and 4 <= o["traces"][0] <= 6) or AssertionError(o["tick_ms"], o["traces"][0])),
    Case(("fn:get_slot", "fn:load_slot", "fn:get_ctrlbutton", "fn:get_info", "fn:get_battery"),
         "main { load_slot(3); set_val(TRACE_1, get_slot()); set_val(TRACE_2, get_ctrlbutton());"
         " set_val(TRACE_3, get_info(ACTIVE_CONFIG)); set_val(TRACE_4, get_battery()); }",
         traces={1: 1, 2: 0, 3: 0, 4: 10}),
    Case(("fn:get_console", "fn:get_controller"),
         "main { set_val(TRACE_1, get_console()); set_val(TRACE_2, get_controller()); }",
         traces={1: 2, 2: 0}, e2e_traces={1: 2, 2: 2}),       # engine: fake Xbox 360 pad captured = PIO_XB360
    Case(("fn:ps4_authtimeout", "fn:output_reconnection", "fn:turn_off", "fn:save_eeprom",
          "fn:wiir_offscreen", "fn:wii_offscreen", "fn:get_keyboard", "fn:get_modifiers"),
         "main { output_reconnection(); turn_off(); save_eeprom(); set_val(TRACE_1, ps4_authtimeout());"
         " set_val(TRACE_2, wiir_offscreen() + wii_offscreen()); set_val(TRACE_3, get_keyboard(4) + get_modifiers(255));"
         " set_val(TRACE_4, 1); }",
         traces={1: 17, 2: 0, 3: 0, 4: 1}),
    Case(("fn:output_protocol",),                       # AF-12: 32-bit rejects it (ZLN5002); legacy 16-bit warns + no-op stub
         "main { output_protocol(PIO_PS4); set_val(TRACE_1, get_console()); }",
         bits=16, traces={1: 2}, name="output_protocol_16bit_noop"),
    # polar
    Case(("fn:set_polar", "fn:get_polar", "fn:get_ipolar"),
         "main { set_polar(POLAR_RS, 90, 32767); set_val(TRACE_1, get_polar(POLAR_RS, POLAR_ANGLE));"
         " set_val(TRACE_2, get_polar(POLAR_RS, POLAR_RADIUS)); set_val(TRACE_3, get_ipolar(POLAR_LS, POLAR_RADIUS)); }",
         steps=[({I.LX: 100}, 3)], traces={1: 90, 2: 32767, 3: 32767}, out={I.RY: -100}),
    Case(("fn:set_polar2",),
         "main { set_polar2(POLAR_GHOST, 60, 10000); set_val(TRACE_1, get_val(ANALOG_GHOSTX));"
         " set_val(TRACE_2, get_val(ANALOG_GHOSTY)); }",
         traces={1: 4999, 2: -8660}),
    # values and events
    Case(("fn:set_val", "fn:get_val", "fn:get_ival"),
         "main { set_val(XB1_B, get_val(XB1_A)); set_val(XB1_A, 0); set_val(TRACE_1, get_ival(XB1_A));"
         " set_val(TRACE_2, get_val(XB1_A)); set_val(XB1_LX, -60); }",
         steps=[({I.A: 100}, 3)], traces={1: 100, 2: 0}, out={I.A: 0, I.B: 100, I.LX: -60}),
    Case(("fn:event_press", "fn:event_release", "fn:get_ptime", "fn:get_brtime"),
         "int p; int r; int pt; int br; main { if (event_press(XB1_A)) p = p + 1; if (event_release(XB1_A)) r = r + 1;"
         " if (get_val(XB1_A)) pt = get_ptime(XB1_A); if (event_press(XB1_A)) br = get_brtime(XB1_A);"
         " set_val(TRACE_1, p); set_val(TRACE_2, r); set_val(TRACE_3, pt >= 50); set_val(TRACE_4, br >= 50); }",
         steps=[({}, 3), ({I.A: 100}, 10), ({I.A: 0}, 10), ({I.A: 100}, 3)],
         traces={1: 2, 2: 1, 3: 1, 4: 1}),
    Case(("fn:get_lval",),
         "int n; main { n++; set_val(XB1_LX, 40); set_val(TRACE_1, get_lval(XB1_LX)); }",
         steps=[({}, 4)], traces={1: 40}),
    Case(("fn:swap", "fn:block"),
         "main { swap(XB1_A, XB1_B); block(XB1_X, 3000); }",
         steps=[({I.A: 100}, 3), ({I.A: 100, I.X: 100}, 3)], out={I.A: 0, I.B: 100, I.X: 0}),
    Case(("fn:block_all_inputs",),
         "main { set_val(XB1_Y, 100); block_all_inputs(); }",
         steps=[({I.A: 100, I.LX: 50}, 3)], out={I.A: 0, I.LX: 0, I.Y: 0}),
    Case(("fn:sensitivity", "fn:deadzone", "fn:stickize"),
         "main { set_val(XB1_LY, 80); sensitivity(XB1_LY, NOT_USE, 50); set_val(TRACE_1, get_val(XB1_LY));"
         " set_val(XB1_LX, 50); deadzone(XB1_LX, NOT_USE, 10, 0); set_val(TRACE_2, get_val(XB1_LX));"
         " set_val(XB1_RX, 100); set_val(XB1_RY, 100); stickize(XB1_RX, XB1_RY, 100); }",
         traces={1: 40, 2: 60}, out={I.LY: 40, I.LX: 60},
         check=lambda o: 60 <= o["output"][I.RX] <= 75 and o["output"][I.RX] == o["output"][I.RY]
         or AssertionError(o["output"][I.RX], o["output"][I.RY])),
    Case(("fn:ps4_touchpad", "fn:ps4_set_touchpad"),
         "main { set_val(TRACE_1, ps4_touchpad(1) + ps4_touchpad(2)); ps4_set_touchpad(150, -150); }",
         traces={1: 0}, check=lambda o: tuple(o["touch"]) == (100, -100) or AssertionError(o["touch"])),
    # rumble
    Case(("fn:set_rumble", "fn:get_rumble"),
         "main { set_rumble(RUMBLE_A, 75); set_val(TRACE_1, get_rumble(RUMBLE_A)); }",
         traces={1: 0}, check=lambda o: abs(o["rumble"][0] - 75) <= 1 or AssertionError(o["rumble"])),
    Case(("fn:block_rumble", "fn:reset_rumble"),
         "int n; main { n++; set_rumble(RUMBLE_B, 40); block_rumble(); if (n > 3) reset_rumble(); }",
         steps=[({}, 6)], check=lambda o: o["rumble"][1] == 0 or AssertionError(o["rumble"])),
    # LEDs and lightbar
    Case(("fn:set_led", "fn:get_led", "fn:set_ledx", "fn:get_ledx"),
         "main { set_led(LED_2, 1); set_val(TRACE_1, get_led(LED_2)); set_ledx(LED_3, 5);"
         " set_val(TRACE_2, get_ledx()); }",
         traces={1: 1, 2: 1}, check=lambda o: o["leds"][1] == 1 or AssertionError(o["leds"])),
    Case(("fn:reset_leds",),
         "main { set_led(LED_1, 3); reset_leds(); set_val(TRACE_1, get_led(LED_1)); set_val(TRACE_2, get_ledx()); }",
         traces={1: 0, 2: 0}),
    Case(("fn:set_rgb", "fn:get_ps4_lbar"),
         "main { set_rgb(10, 20, 30); set_val(TRACE_1, get_ps4_lbar(DS4_RED)); set_val(TRACE_2, get_ps4_lbar(DS4_GREEN));"
         " set_val(TRACE_3, get_ps4_lbar(DS4_BLUE)); }",
         traces={1: 10, 2: 20, 3: 30}, check=lambda o: tuple(o["rgb"]) == (10, 20, 30) or AssertionError(o["rgb"])),
    Case(("fn:set_hsb",),
         "main { set_hsb(0, 100, 100); }",
         check=lambda o: tuple(o["rgb"]) == (255, 0, 0) or AssertionError(o["rgb"])),
    Case(("fn:set_ps4_lbar",),
         "main { set_ps4_lbar(10, 20, 30); }",
         check=lambda o: tuple(o["rgb"]) == (10, 20, 30) or AssertionError(o["rgb"])),
    Case(("fn:set_ps4_lbar",),
         "main { set_ps4_lbar(10, 20, 30); }", bits=16, name="set_ps4_lbar_16bit",
         check=lambda o: tuple(o["rgb"]) == (20, 30, 10) or AssertionError(o["rgb"])),
    # PS5 adaptive triggers
    Case(("fn:get_adt", "fn:set_adt"),
         "main { set_adt(PS5_R2, PS5_ADT_MODE, 0x25); set_val(TRACE_1, get_adt(PS5_R2, PS5_ADT_MODE)); set_val(TRACE_2, 1); }",
         traces={1: 0, 2: 1}),
    Case(("fn:adt_setx", "fn:adt_cmp", "fn:adt_off"),
         "data(1,2,3,4,5,6,7,8,9,10,11);\n"
         "main { adt_setx(PS5_R2, 0); set_val(TRACE_1, adt_cmp(PS5_R2, 0)); adt_off(PS5_R2);"
         " set_val(TRACE_2, adt_cmp(PS5_R2, 0)); }",
         traces={1: 1, 2: 0}),
    # OLED
    Case(("fn:cls_oled", "fn:pixel_oled"),
         "main { cls_oled(OLED_BLACK); pixel_oled(5, 6, OLED_WHITE); }",
         check=lambda o: (_oled_on(o, 5, 6) and _oled_count(o) == 1) or AssertionError(_oled_count(o))),
    Case(("fn:line_oled", "fn:rect_oled", "fn:circle_oled"),
         "main { cls_oled(OLED_BLACK); line_oled(0, 0, 3, 3, 1, OLED_WHITE); rect_oled(20, 0, 5, 5, TRUE, OLED_WHITE);"
         " circle_oled(60, 20, 3, FALSE, OLED_WHITE); }",
         check=lambda o: (_oled_on(o, 0, 0) and _oled_on(o, 3, 3) and _oled_on(o, 22, 2)
                          and _oled_on(o, 63, 20) and not _oled_on(o, 60, 20)) or AssertionError("oled")),
    Case(("fn:putc_oled", "fn:puts_oled"),
         "main { cls_oled(OLED_BLACK); putc_oled(1, 65); puts_oled(0, 0, OLED_FONT_SMALL, 1, OLED_WHITE); }",
         check=lambda o: _oled_count(o) > 0 or AssertionError("blank")),
    Case(("fn:print", "fn:printf", "fn:addr", "rule:1.5"),
         'const string s = "Hi";\nmain { cls_oled(0); print(0, 0, OLED_FONT_SMALL, OLED_WHITE, addr(s));'
         ' printf(0, 20, OLED_FONT_SMALL, OLED_WHITE, addr(s)); }',
         check=lambda o: (_oled_count(o) > 0 and any(o["oled"][20 * 128:30 * 128])) or AssertionError("blank")),
    Case(("fn:image_oled",),
         "data(2, 2, 0b11000000);\nmain { cls_oled(OLED_BLACK); image_oled(0, 0, OLED_WHITE, FALSE, 0); }",
         check=lambda o: (_oled_on(o, 0, 0) and _oled_on(o, 1, 0) and not _oled_on(o, 0, 1)) or AssertionError("img")),
    # data readers
    Case(("fn:dint8", "fn:duint8", "fn:dint16", "fn:duint16", "fn:dint32", "fn:dbyte", "fn:dchar", "fn:dword"),
         "data(0xFF, 0xFF, 0xFF, 0xFF, 5, 0, 255, 1);\n"
         "main { set_val(TRACE_1, duint16(0)); set_val(TRACE_2, dbyte(4) + dchar(4) + dword(4));"
         " set_val(TRACE_3, dint8(0)); set_val(TRACE_4, duint8(0)); set_val(TRACE_5, dint16(6));"
         " set_val(TRACE_6, dint32(0)); }",
         traces={1: 65535, 2: 15, 3: -1, 4: 255, 5: 511, 6: -1}),
    # persistent / bvar / remapper
    Case(("fn:get_pvar", "fn:set_pvar", "rule:4.9", "rule:8.4"),
         "main { set_val(TRACE_1, get_pvar(SPVAR_1, 5, 10, 7)); set_pvar(SPVAR_2, 9);"
         " set_val(TRACE_2, get_pvar(SPVAR_2, 5, 10, 7)); set_pvar(SPVAR_1, 0); }",
         traces={1: 7, 2: 9}),
    Case(("fn:get_bvar", "fn:set_bvar"),
         "main { set_bvar(10, 70000); set_val(TRACE_1, get_bvar(10)); set_bvar(11, -5); set_val(TRACE_2, get_bvar(11)); }",
         traces={1: 4464, 2: -5}),
    Case(("fn:set_remapper", "rule:8.3"),
         "main { set_remapper(XB1_A, XB1_B); }",
         steps=[({I.A: 100}, 3)], out={I.B: 100, I.A: 100}),
    Case(("fn:remap", "fn:unmap", "rule:8.1", "rule:8.2"),
         "remap XB1_A -> XB1_B;\nremap XB1_B -> XB1_A;\nunmap XB1_X;\nmain { }",
         steps=[({I.A: 100, I.X: 100}, 3)], out={I.B: 100, I.A: 0, I.X: 0}),
]

# ------------------------------------------------------------------ language rules
RULES = [
    Case(("rule:1.1", "rule:1.2", "rule:1.3", "rule:1.4", "rule:1.6"),
         "// line comment\r\n/* block\n comment */\tint My_var2; int my_var2;\r\n"
         "main {\n\tMy_var2 = 0x1F; my_var2 = 0b101;\n"
         "\tset_val(TRACE_1, My_var2); set_val(TRACE_2, my_var2); set_val(TRACE_3, 017); set_val(TRACE_4, -42); }",
         traces={1: 31, 2: 5, 3: 17, 4: -42}),
    Case(("rule:1.7", "rule:2.1", "rule:2.2"),
         "define LIMIT = 3\nint mainly\nint returns = 2\ninit { mainly = 1 }\nmain {\n set_val(TRACE_1, mainly + returns + LIMIT)\n}\n",
         traces={1: 6}),
    Case(("rule:2.3",),
         "int i; int s; int w; int d; int k; int q; main { s = 0; for (i = 0; i < 5; i++) { if (i == 3) continue; s += i; }"
         " w = 0; while (w < 10) { w++; if (w == 4) break; } d = 0; do { d++; } while (d < 3)"
         " switch (d) { case 3: { k = 30; break; } default: { k = -1; } }"
         " if (s == 7) q = 1; else if (s == 6) q = 2; else q = 3;"
         " set_val(TRACE_1, s); set_val(TRACE_2, w); set_val(TRACE_3, d); set_val(TRACE_4, k); set_val(TRACE_5, q); }",
         traces={1: 7, 2: 4, 3: 3, 4: 30, 5: 1}),
    Case(("rule:2.4", "rule:3.1"),
         "main { set_val(TRACE_1, 2 + 3 * 4); set_val(TRACE_2, (2 + 3) * 4); set_val(TRACE_3, 1 << 2 + 1);"
         " set_val(TRACE_4, 6 & 3 == 3); set_val(TRACE_5, -2 * -3); set_val(TRACE_6, !0 + 1); }",
         traces={1: 14, 2: 20, 3: 8, 4: 0, 5: 6, 6: 2}),
    Case(("rule:3.2",),
         "main { set_val(TRACE_1, -7 / 2); set_val(TRACE_2, -7 % 2); set_val(TRACE_3, 7 % -2); set_val(TRACE_4, 17 - 20); }",
         traces={1: -3, 2: -1, 3: 1, 4: -3}),
    Case(("rule:3.3",),
         "int n; function f() { n++; return 1; }\n"
         "main { n = 0; if (0 && f()) { } if (1 || f()) { } set_val(TRACE_1, n); set_val(TRACE_2, (3 > 2) + (2 >= 2) + (1 != 1));"
         " set_val(TRACE_3, 1 ^^ 1); set_val(TRACE_4, 0 ^^ 1); set_val(TRACE_5, !5); }",
         traces={1: 0, 2: 2, 3: 0, 4: 1, 5: 0}),
    Case(("rule:3.4",),
         "main { set_val(TRACE_1, 12 & 10); set_val(TRACE_2, 12 | 3); set_val(TRACE_3, 12 ^ 10); set_val(TRACE_4, ~0);"
         " set_val(TRACE_5, -16 >> 2); set_val(TRACE_6, 3 << 4); }",
         traces={1: 8, 2: 15, 3: 6, 4: -1, 5: -4, 6: 48}),
    Case(("rule:3.5",),
         "int a; int b; main { a = b = 5; a += 3; a *= 2; a -= 1; a /= 3; a %= 4; b <<= 2; b >>= 1; b |= 1; b &= 7; b ^= 2;"
         " set_val(TRACE_1, a); set_val(TRACE_2, b); }",
         traces={1: 1, 2: 1}),
    Case(("rule:3.6",),
         "int a; int b; int c; main { a = 5; b = a++; c = ++a; a--; --a; set_val(TRACE_1, a); set_val(TRACE_2, b);"
         " set_val(TRACE_3, c); }",
         traces={1: 5, 2: 5, 3: 7}),
    Case(("rule:3.7",),
         "int a; main { a = 4; set_val(TRACE_1, a > 3 ? 10 : 20); set_val(TRACE_2, a > 5 ? 10 : a > 2 ? 30 : 40); }",
         traces={1: 10, 2: 30}),
    Case(("rule:4.1", "rule:5.2", "rule:5.3"),
         "int a; main { a = 2147483647; a++; set_val(TRACE_1, a); set_val(TRACE_2, 40000); }",
         traces={1: -2147483648, 2: 40000}),
    Case(("rule:5.1", "rule:5.2", "rule:5.3"),
         "int a; main { a = 32767; a++; set_val(TRACE_1, a); set_val(TRACE_2, 1 << 17); }",
         bits=16, traces={1: -32768, 2: 2}, name="rule:5.x 16-bit"),
    Case(("rule:4.2", "rule:4.3", "rule:4.4"),
         "int g; int j; int arr[4]; function add(x, y) { return x + y; }\n"
         "main { g = g + 1; arr[2] = add(g, 10); set_val(TRACE_1, g > 3); set_val(TRACE_2, arr[2] - g); j = 5; set_val(TRACE_3, arr[j]); }",
         steps=[({}, 6)], traces={1: 1, 2: 10, 3: 0}),
    Case(("rule:4.5", "rule:4.6"),
         "define BASE = 100;\nenum { RED, GREEN = 5, BLUE }\nmain { set_val(TRACE_1, BASE + RED); set_val(TRACE_2, GREEN); set_val(TRACE_3, BLUE); }",
         traces={1: 100, 2: 5, 3: 6}),
    Case(("rule:4.7", "rule:4.8"),
         "data(1, 255, 1, 0x80);\nconst int16 t[] = {-2, 300};\nconst int8 m[][] = {{1,2},{3,-4}};\n"
         "main { set_val(TRACE_1, dint16(1)); set_val(TRACE_2, t[0] + t[1]); set_val(TRACE_3, m[1][1]); set_val(TRACE_4, dint8(3)); }",
         traces={1: 511, 2: 298, 3: -4, 4: -128}),
    Case(("rule:5.4",),
         "const int32 big[] = {100000, -5};\nmain { set_val(TRACE_1, big[0]); set_val(TRACE_2, big[1]); }",
         traces={1: 100000, 2: -5}),
    Case(("rule:6.1", "rule:6.2", "rule:6.3", "rule:7.1"),
         "int i; int m; combo c { set_val(XB1_A, 100); wait(3000); }\nfunction f(x) { return x * 2; }\n"
         "init { i = i + 1; }\nmain { m = m + 1; if (m == 2) combo_run(c); set_val(TRACE_1, i); set_val(TRACE_2, f(3)); set_val(TRACE_3, m > 5); }",
         steps=[({}, 8)], traces={1: 1, 2: 6, 3: 1}, out={I.A: 100}),
    Case(("rule:6.4",),
         "int x = 5; function x2(x) { return x * 3; }\ncombo x3 { wait(10); }\nmain { set_val(TRACE_1, x2(2)); set_val(TRACE_2, x); }",
         traces={1: 6, 2: 5}),
    Case(("rule:6.5",),
         "int k; combo unused { set_val(XB1_B, 100); wait(10); }\nfcombo fc { set_val(XB1_Y, 100); wait(3000); }\n"
         "main { if (0) { k = 9; } if (event_press(XB1_X)) combo_run(fc); set_val(TRACE_1, k); }",
         steps=[({I.X: 100}, 3)], traces={1: 0}, out={I.Y: 100, I.B: 0}),
    Case(("rule:7.3",),
         # D-037 tick order: main runs before the combos of the same tick, so a combo's set_val wins
         "combo c { set_val(XB1_A, 100); wait(3000); }\nmain { if (event_press(XB1_X)) combo_run(c); set_val(XB1_A, 0); }",
         steps=[({I.X: 100}, 4)], out={I.A: 100}),
]


# ------------------------------------------------------------------ traces
TRACES = [
    Case(tuple(f"trace:TRACE_{n}" for n in range(1, 7)),
         "main { set_val(TRACE_1, 100001); set_val(TRACE_2, -2); set_val(TRACE_3, 3); set_val(TRACE_4, 4);"
         " set_val(TRACE_5, -5); set_val(TRACE_6, 70000); }",
         traces={1: 100001, 2: -2, 3: 3, 4: 4, 5: -5, 6: 4464}),      # TRACE_4..6 wrap to 16 bits (AL-009)
]


# ------------------------------------------------------------------ constant groups (generated)
def _lit(v: int) -> str:
    """A GPC literal for v as a signed 32-bit int (2**31 masks are negative; no literal spells -2**31)."""
    v = ((v + 2**31) & 0xFFFFFFFF) - 2**31
    return "(-2147483647 - 1)" if v == -2**31 else str(v)


def _const_cases():
    """One case per group: every constant's runtime value equals IDENTIFIERS.json.
    TRACE_1 = count of matches, TRACE_2 = count checked (mismatch => TRACE_1 < TRACE_2)."""
    ids = _ids()
    groups: dict[str, list] = {}
    for name, c in ids["constants"].items():
        groups.setdefault(c["group"], []).append((name, c))
    cases = []
    for g, items in sorted(groups.items()):
        for bits in (32, 16):
            usable = [(n, c) for n, c in items
                      if c.get("bits") in (None, bits, "both") and isinstance(c.get("value"), int)
                      and (bits == 32 or -32768 <= c["value"] <= 32767)]
            if not usable:
                continue
            body = " ".join(f"if ({n} == {_lit(c['value'])}) ok++;" for n, c in usable)
            src = f"int ok; main {{ ok = 0; {body} set_val(TRACE_1, ok); set_val(TRACE_2, {len(usable)}); }}"
            cases.append(Case((f"const:{g}",), src, traces={1: len(usable), 2: len(usable)}, bits=bits,
                              name=f"const:{g}/{bits}"))
            break
    return cases


# ------------------------------------------------------------------ identifier families (generated)
def _family_cases():
    """Each identifier of a family is written through set_val(<name>, v) and must land in the
    working value at its documented index; buttons/triggers get 100, axes -50. Aliases (a second
    name for the same index) are checked to equal that index."""
    ids = _ids()
    cases = []
    for fam in ids["families"]:
        idents = [x for x in fam["identifiers"] if isinstance(x.get("index"), int) and x["index"] < I.SLOTS]
        seen, stmts, expect = set(), [], {}
        for x in idents:
            if x["index"] in seen:                    # alias of an index already written: same value
                stmts.append(f"if ({x['name']} == {x['index']}) ok++;")
                continue
            seen.add(x["index"])
            v = -50 if "-100" in str(x.get("range", "")) else 100
            stmts.append(f"set_val({x['name']}, {v}); if (get_val({x['index']}) == {v}) ok++;")
            expect[x["index"]] = v
        src = f"int ok; main {{ ok = 0; {' '.join(stmts)} set_val(TRACE_1, ok); }}"
        cases.append(Case((f"fam:{fam['id']}",), src, traces={1: len(stmts)}, name=f"fam:{fam['id']}"))
    return cases


def all_cases():
    return FUNCTIONS + RULES + TRACES + _const_cases() + _family_cases()
