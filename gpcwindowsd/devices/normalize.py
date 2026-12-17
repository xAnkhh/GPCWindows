"""Value normalization between kernel ranges, raw values and Cronus ranges.

Every analog input is kept twice (directions.md 4.1.4):
- `raw`: full resolution on a canonical scale that doesn't depend on the pad:
  sticks, motion and touch axes are int16 (-32768..32767), triggers are
  0..32767. get_ipolar and the 32-bit polar functions read this.
- `val`: the Cronus value (buttons 0/100, triggers 0..100, sticks -100..100).

The kernel -> raw step is linear over the device's absinfo range. For the
xpad range (-32768..32767) it is the identity, and for 0..255 pads it is
exactly reversible, so passthrough is bit-exact after normalization
(Gate 4.1). Rounding is half away from zero everywhere (D-029).
"""

RAW_MIN = -32768
RAW_MAX = 32767
SPAN16 = RAW_MAX - RAW_MIN  # 65535


def rdiv(n, d):
    """n / d rounded half away from zero, in integers (d > 0)."""
    q, r = divmod(abs(n), d)
    if 2 * r >= d:
        q += 1
    return q if n >= 0 else -q


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


# --- kernel value -> raw -------------------------------------------------

def axis_to_raw(v, lo, hi):
    """Bipolar axis (stick/motion/touch) -> int16. lo maps to -32768, hi to 32767."""
    if hi <= lo:
        return 0
    v = clamp(v, lo, hi)
    return rdiv((v - lo) * SPAN16, hi - lo) + RAW_MIN


def trigger_to_raw(v, lo, hi):
    """Unipolar axis (trigger) -> 0..32767."""
    if hi <= lo:
        return 0
    v = clamp(v, lo, hi)
    return rdiv((v - lo) * RAW_MAX, hi - lo)


# --- raw -> kernel value (output side) ------------------------------------

def raw_to_axis(raw, lo, hi):
    """Inverse of axis_to_raw for an output device's range."""
    return rdiv((clamp(raw, RAW_MIN, RAW_MAX) - RAW_MIN) * (hi - lo), SPAN16) + lo


def raw_to_trigger(raw, lo, hi):
    return rdiv(clamp(raw, 0, RAW_MAX) * (hi - lo), RAW_MAX) + lo


# --- raw <-> Cronus value -------------------------------------------------

def raw_to_val(raw, full_scale=100):
    """int16 (or 0..32767) raw -> Cronus value. 32767 maps to full_scale."""
    return clamp(rdiv(raw * full_scale, RAW_MAX), -full_scale, full_scale)


def val_to_raw_axis(val):
    """Cronus -100..100 -> int16. -100 reaches -32768 so full deflection is full."""
    val = clamp(val, -100, 100)
    if val == -100:
        return RAW_MIN
    return rdiv(val * RAW_MAX, 100)


def val_to_raw_trigger(val):
    return rdiv(clamp(val, 0, 100) * RAW_MAX, 100)


def button_val(pressed):
    return 100 if pressed else 0
