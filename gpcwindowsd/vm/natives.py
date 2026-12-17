"""Built-in functions for the VM. NATIVES maps a name to a factory(vm, arg_ir) → closure.

Semantics: docs/spec/functions.json, emulator-behavior-proposals.md and the
chosen ambiguity resolutions cited per function. Hardware that GPCWindows doesn't
have returns the documented neutral value (proposals "General principles").
"""
from __future__ import annotations

import colorsys
import math

from gpcwindows.gpc import intops
from gpcwindowsd.devices.normalize import RAW_MAX, RAW_MIN, clamp, raw_to_val, rdiv, val_to_raw_axis

from .machine import ANALOG_AXIS, PAD_IDS, POLAR_AXIS, STICK_IDS, TRIGGER_IDS, VMError, kind

NATIVES: dict = {}
DZ_CIRCLE = 101
POLAR_STICKS = {2: (9, 10), 4: (11, 12)}      # POLAR_RS → (RX, RY), POLAR_LS → (LX, LY)
POLAR_GHOST = 6
SIN = [int(32767 * math.sin(math.radians(a))) for a in range(360)]    # truncated table (AF-33 golden 4999/-8660)
COS = [int(32767 * math.cos(math.radians(a))) for a in range(360)]
TAN_CLAMP = 572900                            # tan(89°)×10000: value at 90°/270° is undocumented (D-037)


def _round(x: float) -> int:
    return int(x + 0.5) if x >= 0 else -int(-x + 0.5)


def plain(*names):
    """Register fn(vm, *args) for built-ins whose arguments are ordinary values."""
    def deco(fn):
        def factory(vm, args):
            cs = [vm.cx(a) for a in args]
            W = vm.W                   # every result fits the script's int width (M4)
            if not cs:
                return lambda: W(fn(vm))
            if len(cs) == 1:
                a, = cs
                return lambda: W(fn(vm, a()))
            if len(cs) == 2:
                a, b = cs
                return lambda: W(fn(vm, a(), b()))
            if len(cs) == 3:
                a, b, c = cs
                return lambda: W(fn(vm, a(), b(), c()))
            return lambda: W(fn(vm, *[c() for c in cs]))
        for n in names:
            NATIVES[n] = factory
        return fn
    return deco


def combo_native(*names):
    def deco(fn):
        def factory(vm, args):
            idx = args[0][1] if args else None
            return lambda: fn(vm, idx)
        for n in names:
            NATIVES[n] = factory
        return fn
    return deco


def ref_native(name):
    """First argument is a variable passed by reference: ('ref', lvalue)."""
    def deco(fn):
        def factory(vm, args):
            read, write = vm.store(args[0][1])
            rest = [vm.cx(a) for a in args[1:]]
            return lambda: fn(vm, read, write, *[c() for c in rest])
        NATIVES[name] = factory
        return fn
    return deco


# ---------------------------------------------------------------- math and bits
@plain("abs")
def _abs(vm, x): return vm.W(abs(x))


@plain("inv")
def _inv(vm, x): return vm.W(-x)


@plain("pow")
def _pow(vm, b, e):
    if e < 0:                      # integer result of b**e for negative e (undocumented)
        return 1 if b == 1 else (1 if e % 2 == 0 else -1) if b == -1 else 0
    return intops.wrap(pow(b, e, 1 << vm.bits), vm.bits)


@plain("isqrt")
def _isqrt(vm, x): return math.isqrt(x) if x > 0 else 0


@plain("random")
def _random(vm, lo, hi):
    if lo > hi:                    # AF-05: inclusive, swapped when reversed
        lo, hi = hi, lo
    x = vm.rng
    x ^= (x << 13) & 0xFFFFFFFF
    x ^= x >> 17
    x ^= (x << 5) & 0xFFFFFFFF
    vm.rng = x
    return lo + x % (hi - lo + 1)


@plain("clamp")
def _clamp(vm, v, lo, hi): return lo if v < lo else hi if v > hi else v


@plain("min")
def _min(vm, a, b): return a if a < b else b


@plain("max")
def _max(vm, a, b): return a if a > b else b


@plain("sin")
def _sin(vm, d): return _round(10000 * math.sin(math.radians(d % 360)))


@plain("cos")
def _cos(vm, d): return _round(10000 * math.cos(math.radians(d % 360)))


@plain("tan")
def _tan(vm, d):
    d %= 360
    if d in (90, 270):
        return TAN_CLAMP if d == 90 else -TAN_CLAMP
    return clamp(_round(10000 * math.tan(math.radians(d))), -TAN_CLAMP, TAN_CLAMP)


@plain("asin")
def _asin(vm, v): return _round(math.degrees(math.asin(clamp(v, -10000, 10000) / 10000)))


@plain("acos")
def _acos(vm, v): return _round(math.degrees(math.acos(clamp(v, -10000, 10000) / 10000)))


@plain("atan2")
def _atan2(vm, y, x): return _round(math.degrees(math.atan2(y, x))) if (x or y) else 0


@ref_native("set_bit")
def _set_bit(vm, read, write, i): write(vm.W(read() | (1 << (i & (vm.bits - 1))))); return 0


@ref_native("clear_bit")
def _clear_bit(vm, read, write, i): write(vm.W(read() & ~(1 << (i & (vm.bits - 1))))); return 0


@ref_native("set_bits")
def _set_bits(vm, read, write, value, i, mask):
    i &= vm.bits - 1
    write(vm.W((read() & ~(mask << i)) | ((value & mask) << i)))   # AF-39
    return 0


@plain("test_bit")
def _test_bit(vm, v, i): return (v >> (i & (vm.bits - 1))) & 1


@plain("get_bits")
def _get_bits(vm, v, i, mask): return vm.W((v >> (i & (vm.bits - 1))) & mask)


# ---------------------------------------------------------------- identifiers
@plain("get_val")
def _get_val(vm, i): return vm.get_val(i)


@plain("get_ival")
def _get_ival(vm, i): return vm.get_ival(i)


@plain("get_lval")
def _get_lval(vm, i): return vm.lval[i] if 0 <= i < len(vm.lval) else vm.oob("identifier", i)


def _pad(vm, i):
    return 0 <= i < len(vm.pressed)


@plain("get_ptime")
def _get_ptime(vm, i): return vm.ptime[i] if _pad(vm, i) else vm.oob("identifier", i)


@plain("get_brtime")
def _get_brtime(vm, i): return vm.brtime[i] if _pad(vm, i) else vm.oob("identifier", i)


@plain("event_press")
def _event_press(vm, i): return 1 if _pad(vm, i) and vm.ev_press[i] else 0


@plain("event_release")
def _event_release(vm, i): return 1 if _pad(vm, i) and vm.ev_release[i] else 0


@plain("set_val")
def _set_val(vm, i, v): vm.set_val(i, v); return 0


@plain("swap")
def _swap(vm, a, b):
    if _pad(vm, a) and _pad(vm, b):
        w = vm.w
        w[a], w[b] = w[b], w[a]
        if kind(a, vm.host.motion) == kind(b, vm.host.motion):
            vm.wr[a], vm.wr[b] = vm.wr[b], vm.wr[a]
        else:
            vm.wr[a], vm.wr[b] = vm.raw_for(a, w[a]), vm.raw_for(b, w[b])
    return 0


@plain("block")
def _block(vm, i, ms):
    if _pad(vm, i) and i not in vm.block_until:     # AF-28 (b): no restart while active or expired
        vm.block_until[i] = vm.now_ms + max(1, ms)
    return 0


@plain("block_all_inputs")
def _block_all(vm): vm.block_all = True; return 0


def _put(vm, i, v):
    """Write a Cronus value back after a stick/trigger transform."""
    vm.w[i] = v
    vm.wr[i] = vm.raw_for(i, v)


@plain("sensitivity")
def _sensitivity(vm, i, mid, sens):
    """AF-37: optional piecewise-linear curve through (mid, 50), then the multiplier (approximate)."""
    if not _pad(vm, i):
        return 0
    v = vm.w[i]
    a = abs(v)
    if 0 < mid < 100:
        a = rdiv(a * 50, mid) if a <= mid else 50 + rdiv((a - mid) * 50, 100 - mid)
    a = min(100, rdiv(a * sens, 100))
    _put(vm, i, -a if v < 0 else a)
    return 0


@plain("deadzone")
def _deadzone(vm, ix, iy, dx, dy):
    """AF-37: push non-zero input outward by dz; DZ_CIRCLE acts on the vector length (approximate)."""
    if dx == DZ_CIRCLE:
        if not (_pad(vm, ix) and _pad(vm, iy)):
            return 0
        x, y = vm.w[ix], vm.w[iy]
        m = math.hypot(x, y)
        if m > 0:
            k = min(100.0, m + dy) / m
            _put(vm, ix, clamp(_round(x * k), -100, 100))
            _put(vm, iy, clamp(_round(y * k), -100, 100))
        return 0
    for i, dz in ((ix, dx), (iy, dy)):
        if _pad(vm, i) and i and vm.w[i]:
            v = vm.w[i]
            a = min(100, abs(v) + dz)
            _put(vm, i, -a if v < 0 else a)
    return 0


@plain("stickize")
def _stickize(vm, ix, iy, radius):
    """AF-37 (ZL note): clamp the vector length to `radius` percent; 141 and above = no clamp."""
    ax = POLAR_AXIS.get(ix, ANALOG_AXIS.get(ix, ix))
    ay = POLAR_AXIS.get(iy, ANALOG_AXIS.get(iy, iy))
    if not (ax in STICK_IDS and ay in STICK_IDS) or radius >= 141:
        return 0
    x, y = vm.wr[ax], vm.wr[ay]
    m = math.hypot(x, y)
    lim = RAW_MAX * max(0, radius) / 100
    if m > lim:
        k = lim / m
        for a, v in ((ax, x), (ay, y)):
            vm.wr[a] = clamp(int(v * k), RAW_MIN, RAW_MAX)
            vm.w[a] = raw_to_val(vm.wr[a])
    return 0


# ---------------------------------------------------------------- polar (AF-33, A-011, A-020)
def _polar_read(x, y, what):
    if what == 0:        # POLAR_RADIUS
        return min(RAW_MAX, math.isqrt(x * x + y * y))
    if x == 0 and y == 0:
        return 0
    return _round(math.degrees(math.atan2(-y, x))) % 360


def _xy(angle, radius):
    a = angle % 360
    return int(radius * COS[a] / 32767), -int(radius * SIN[a] / 32767)


@plain("get_polar")
def _get_polar(vm, stick, what):
    if stick == POLAR_GHOST:
        return _polar_read(vm.ghost[0], vm.ghost[1], what)
    ax = POLAR_STICKS.get(stick)
    return _polar_read(vm.wr[ax[0]], vm.wr[ax[1]], what) if ax else 0


@plain("get_ipolar")
def _get_ipolar(vm, stick, what):
    if stick == POLAR_GHOST:
        return _polar_read(vm.ghost[0], vm.ghost[1], what)
    ax = POLAR_STICKS.get(stick)
    return _polar_read(vm.iraw[ax[0]], vm.iraw[ax[1]], what) if ax else 0


@plain("set_polar")
def _set_polar(vm, stick, angle, radius):
    x, y = _xy(angle, radius)
    if stick == POLAR_GHOST:
        vm.ghost[:] = [x, y]
        return 0
    ax = POLAR_STICKS.get(stick)
    if ax:
        for a, v in zip(ax, (x, y)):
            vm.wr[a] = clamp(v, RAW_MIN, RAW_MAX)
            vm.w[a] = raw_to_val(vm.wr[a])
    return 0


@plain("set_polar2")
def _set_polar2(vm, stick, angle, radius):
    vm.ghost[:] = list(_xy(angle, radius))     # read back with get_val(ANALOG_GHOSTX/Y)
    return 0


# ---------------------------------------------------------------- combos
@combo_native("combo_run")
def _combo_run(vm, i): vm.combo_run(i); return 0


@combo_native("combo_stop")
def _combo_stop(vm, i): vm.combo_stop(i); return 0


@combo_native("combo_restart")
def _combo_restart(vm, i): vm.combo_restart(i); return 0


@combo_native("combo_running")
def _combo_running(vm, i): return 1 if vm.runs[i] is not None else 0


@combo_native("combo_suspend")
def _combo_suspend(vm, i):
    if vm.runs[i] is not None:
        vm.runs[i].suspended = True
    return 0


@combo_native("combo_suspended")
def _combo_suspended(vm, i): return 1 if vm.runs[i] is not None and vm.runs[i].suspended else 0


@combo_native("combo_resume")
def _combo_resume(vm, i):
    if vm.runs[i] is not None:             # ZL: resumes only a suspended combo (AL-032)
        vm.runs[i].suspended = False
    return 0


@combo_native("combo_current_step")
def _combo_current_step(vm, i): return vm.runs[i].step if vm.runs[i] is not None else -1   # AF-03


@combo_native("combo_step_time_left")
def _combo_step_time_left(vm, i):
    r = vm.runs[i]
    return max(0, r.left) if r is not None and r.entered else 0


@combo_native("combo_stop_all")
def _stop_all(vm, i): vm.runs[:] = [None] * len(vm.runs); return 0


@combo_native("combo_suspend_all")
def _suspend_all(vm, i):
    for r in vm.runs:
        if r is not None:
            r.suspended = True
    return 0


@combo_native("combo_resume_all")
def _resume_all(vm, i):
    for r in vm.runs:
        if r is not None:
            r.suspended = False
    return 0


# ---------------------------------------------------------------- device / VM
@plain("get_rtime")
def _get_rtime(vm): return vm.rtime


@plain("vm_tctrl")
def _vm_tctrl(vm, off): vm.next_offset = clamp(off, -9, 30); return 0     # AF-08, AL-028


@plain("get_slot")
def _get_slot(vm): return 1                                               # D-013


@plain("load_slot")
def _load_slot(vm, n):
    vm.warn_once("load_slot", "load_slot() does nothing on GPCWindows: there are no slots (D-013)")
    return 0


@plain("get_ctrlbutton")
def _get_ctrlbutton(vm): return 0


@plain("get_info")
def _get_info(vm, what): return vm.info_config if what in (0, 1) else 0   # HIP (directions 6.11)


@plain("save_eeprom")
def _save_eeprom(vm): return 0


@plain("set_remapper")
def _set_remapper(vm, frm, to):
    if frm not in PAD_IDS or to not in PAD_IDS:
        vm.oob("set_remapper identifier", to if frm in PAD_IDS else frm)
        return 0
    layer = vm.remapper
    for k in [k for k, v in layer.items() if v == frm]:     # a later call with the same `from` replaces (A-027)
        del layer[k]
    layer[to] = frm
    return 0


@plain("get_pvar")
def _get_pvar(vm, pid, lo, hi, default):
    v = vm.pvars.get(pid, 0)                                # never written = 0 (AF-25)
    return v if lo <= v <= hi else default


@plain("set_pvar")
def _set_pvar(vm, pid, v): vm.pvars[pid] = v if vm.bits == 32 else intops.wrap(v, 16); return 0


@plain("get_bvar")
def _get_bvar(vm, i): return vm.bvars[i] if 0 <= i < 1024 else vm.oob("bvar", i)


@plain("set_bvar")
def _set_bvar(vm, i, v):
    if 0 <= i < 1024:
        vm.bvars[i] = intops.wrap(v, 16)                    # A-016
    else:
        vm.oob("bvar", i)
    return 0


def _data(size, signed):
    def fn(vm, i):
        return vm.read_data(i, size, signed)
    return fn


plain("dint8", "dchar")(_data(1, True))
plain("duint8", "dbyte")(_data(1, False))
plain("dint16", "dword")(_data(2, True))
plain("duint16")(_data(2, False))
plain("dint32")(_data(4, True))


# ---------------------------------------------------------------- console and pad hardware
@plain("get_console")
def _get_console(vm): return vm.host.console


@plain("get_controller")
def _get_controller(vm): return vm.host.controller


@plain("get_battery")
def _get_battery(vm): return vm.host.battery()


@plain("ps4_authtimeout")
def _ps4_auth(vm): return 17               # "not timing out" (proposals §1)


def _stub(name, value=0, note=""):
    def fn(vm, *args):
        vm.warn_once(name, f"{name}() {note or 'is not available on GPCWindows'}")
        return value
    return fn


plain("output_reconnection")(_stub("output_reconnection", note="does nothing on GPCWindows (no console link)"))
plain("output_protocol")(_stub("output_protocol", note="does nothing (not a function of the original device, AF-12)"))
plain("turn_off")(_stub("turn_off", note="does nothing on GPCWindows"))
plain("wiir_offscreen", "wii_offscreen")(_stub("wiir_offscreen", note="always FALSE (no Wiimote IR)"))
plain("get_keyboard")(_stub("get_keyboard", note="always 0 (no keyboard adapter)"))
plain("get_modifiers")(_stub("get_modifiers", note="always 0 (no keyboard adapter)"))
plain("get_mk", "set_mk")(_stub("get_mk", note="is not supported"))


@plain("ps4_touchpad")
def _ps4_touchpad(vm, c):
    t = vm.host.touch()
    return {1: t[0], 2: t[1], 3: t[2], 16: t[3], 32: t[4], 48: t[5]}.get(c, 0)


@plain("ps4_set_touchpad")
def _ps4_set_touchpad(vm, x, y):
    vm.touch_out = (clamp(x, -100, 100), clamp(y, -100, 100))
    return 0


# ---------------------------------------------------------------- rumble (feedback/rumble.py RumbleControl)
@plain("get_rumble")
def _get_rumble(vm, m): return vm.host.rumble.get(m)


@plain("set_rumble")
def _set_rumble(vm, m, v): vm.host.rumble.set(m, v); return 0


@plain("block_rumble")
def _block_rumble(vm): vm.host.rumble.block(); return 0


@plain("reset_rumble")
def _reset_rumble(vm): vm.host.rumble.reset(); return 0


# ---------------------------------------------------------------- LEDs and lightbar
@plain("set_led")
def _set_led(vm, led, state):
    if 0 <= led < 4:
        vm.leds[led] = clamp(state, 0, 3)
    return 0


@plain("get_led")
def _get_led(vm, led):
    if not 0 <= led < 4:
        return 0
    s = vm.leds[led]
    if vm.ledx is not None and vm.ledx[0] in (led, -1):
        return 1 if vm.ledx[3] else 0
    return s if s is not None else vm.host.game_led(led)


@plain("set_ledx")
def _set_ledx(vm, led, blinks):
    if led == -1:                          # LED_NONE: all blinking off
        vm.ledx = None
    elif 0 <= led < 4:
        vm.ledx = (led, max(0, blinks), vm.now_ms, False) if blinks > 0 else None
        if blinks <= 0:
            vm.leds[led] = 1               # a count of 0 leaves the LED on (ZL core-built-ins:981)
    return 0


@plain("get_ledx")
def _get_ledx(vm): return 1 if vm.ledx is not None else 0


@plain("reset_leds")
def _reset_leds(vm):
    vm.leds = [None] * 4
    vm.ledx = None
    return 0


def _lightbar(vm, r, g, b):
    vm.lightbar = (clamp(r, 0, 255), clamp(g, 0, 255), clamp(b, 0, 255))
    vm.host.set_lightbar(*vm.lightbar)


@plain("set_rgb")
def _set_rgb(vm, r, g, b): _lightbar(vm, r, g, b); return 0


@plain("set_hsb")
def _set_hsb(vm, h, s, br):
    r, g, b = colorsys.hsv_to_rgb((h % 360) / 360, clamp(s, 0, 100) / 100, clamp(br, 0, 100) / 100)
    _lightbar(vm, _round(r * 255), _round(g * 255), _round(b * 255))
    return 0


@plain("set_ps4_lbar")
def _set_ps4_lbar(vm, a, b, c):
    if vm.bits == 32:
        _lightbar(vm, a, b, c)             # RGB (ZL)
    else:
        _lightbar(vm, b, c, a)             # legacy BRG (A-006)
    return 0


@plain("get_ps4_lbar")
def _get_ps4_lbar(vm, ch):
    if 0 <= ch <= 2:                       # PS4_BLUE 0, PS4_RED 1, PS4_GREEN 2: the game's colour
        r, g, b = vm.host.game_lightbar()
        return (b, r, g)[ch]
    if 4 <= ch <= 6:                       # DS4_BLUE 4, DS4_RED 5, DS4_GREEN 6: what we send
        r, g, b = vm.lightbar or (0, 0, 0)
        return (b, r, g)[ch - 4]
    return 0


# ---------------------------------------------------------------- PS5 adaptive triggers (feedback/pspad.py AdtState)
def _record(vm, addr):
    return bytes(vm.data[addr:addr + 11]) if 0 <= addr and addr + 11 <= len(vm.data) else None


@plain("get_adt")
def _get_adt(vm, trig, field): return vm.host.adt.get(trig, field)


@plain("set_adt")
def _set_adt(vm, trig, field, value): vm.host.adt.set(trig, field, clamp(value, 0, 255)); return 0


@plain("adt_off")
def _adt_off(vm, *trig):
    vm.host.adt.off(trig[0] if trig else None)     # no argument: both triggers (A-008)
    return 0


@plain("adt_setx")
def _adt_setx(vm, trig, addr):
    rec = _record(vm, addr)
    if rec is None:
        return vm.oob("ps5adt record", addr)
    vm.host.adt.setx(trig, rec)
    return 0


@plain("adt_cmp")
def _adt_cmp(vm, trig, addr):
    rec = _record(vm, addr)
    return 1 if rec is not None and vm.host.adt.cmp(trig, rec) else 0


# ---------------------------------------------------------------- OLED (oled.py)
@plain("cls_oled")
def _cls(vm, color): vm.check_deadline(); vm.oled.cls(color); return 0


@plain("pixel_oled")
def _pixel(vm, x, y, color): vm.check_deadline(); vm.oled.pixel(x, y, color); return 0


@plain("line_oled")
def _line(vm, x, y, x2, y2, thick, color): vm.check_deadline(); vm.oled.line(x, y, x2, y2, thick, color); return 0


@plain("rect_oled")
def _rect(vm, x, y, w, h, fill, color): vm.check_deadline(); vm.oled.rect(x, y, w, h, fill, color); return 0


@plain("circle_oled")
def _circle(vm, x, y, r, fill, color): vm.check_deadline(); vm.oled.circle(x, y, r, fill, color); return 0


@plain("putc_oled")
def _putc(vm, pos, ch):
    if 1 <= pos <= len(vm.putc_buf):
        vm.putc_buf[pos - 1] = ch & 0xFF
    return 0


@plain("puts_oled")
def _puts(vm, x, y, font, length, color):
    vm.check_deadline()
    vm.oled.text(x, y, font, bytes(vm.putc_buf[:clamp(length, 0, len(vm.putc_buf))]), color)
    return 0


@plain("print", "printf")
def _print(vm, x, y, font, color, addr):
    vm.check_deadline()
    data = vm.data
    if not 0 <= addr < len(data):
        return vm.oob("string", addr)
    end = data.find(b"\0", addr)
    vm.oled.text(x, y, font, data[addr:end if end >= 0 else len(data)], color)
    return 0


@plain("image_oled")
def _image(vm, x, y, color, clear, addr):
    vm.check_deadline()
    data = vm.data
    if not (0 <= addr and addr + 2 <= len(data)):
        return vm.oob("image", addr)
    w, h = data[addr], data[addr + 1]
    vm.oled.image(x, y, w, h, data[addr + 2:addr + 2 + (w * h + 7) // 8], color, clear)
    return 0


def check_complete(names) -> list[str]:
    """Built-in names the VM has no implementation for (tests use this)."""
    return sorted(n for n in names if n not in NATIVES)


__all__ = ["NATIVES", "VMError", "check_complete", "val_to_raw_axis", "TRIGGER_IDS"]
