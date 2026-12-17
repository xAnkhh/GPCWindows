"""Physical pads on Windows through XInput (ctypes, no extra package).

GameSir pads (and most modern ones) present as XInput devices. Values are put
in the same canonical form the Linux evdev decoder produces (devices/state.py):
sticks int16 with Y negative = up, triggers 0..32767, buttons 0/1 in `raw` and
0/100 in `val`.
"""
import ctypes
from ctypes import wintypes

from ..devices import indices as I
from ..devices.normalize import RAW_MAX, RAW_MIN, button_val, clamp, raw_to_val, trigger_to_raw

ERROR_SUCCESS = 0
MAX_PADS = 4

BTN = {  # XInput wButtons bit -> index
    0x0001: I.UP, 0x0002: I.DOWN, 0x0004: I.LEFT, 0x0008: I.RIGHT,
    0x0010: I.START, 0x0020: I.BACK, 0x0040: I.LS, 0x0080: I.RS,
    0x0100: I.LB, 0x0200: I.RB, 0x0400: I.GUIDE,
    0x1000: I.A, 0x2000: I.B, 0x4000: I.X, 0x8000: I.Y,
}


class _Gamepad(ctypes.Structure):
    _fields_ = [("wButtons", wintypes.WORD), ("bLeftTrigger", ctypes.c_ubyte),
                ("bRightTrigger", ctypes.c_ubyte), ("sThumbLX", ctypes.c_short),
                ("sThumbLY", ctypes.c_short), ("sThumbRX", ctypes.c_short),
                ("sThumbRY", ctypes.c_short)]


class _State(ctypes.Structure):
    _fields_ = [("dwPacketNumber", wintypes.DWORD), ("Gamepad", _Gamepad)]


class _Vibration(ctypes.Structure):
    _fields_ = [("wLeftMotorSpeed", wintypes.WORD), ("wRightMotorSpeed", wintypes.WORD)]


def _load():
    try:
        dll = ctypes.WinDLL("xinput1_4.dll")
    except OSError:
        dll = ctypes.WinDLL("xinput9_1_0.dll")
    get = None
    try:        # ordinal 100 = XInputGetStateEx: same as GetState plus the Guide button
        get = dll[100]
        get.argtypes = [wintypes.DWORD, ctypes.POINTER(_State)]
        get.restype = wintypes.DWORD
    except (AttributeError, OSError):
        get = None
    if get is None:
        get = dll.XInputGetState
        get.argtypes = [wintypes.DWORD, ctypes.POINTER(_State)]
        get.restype = wintypes.DWORD
    setv = dll.XInputSetState
    setv.argtypes = [wintypes.DWORD, ctypes.POINTER(_Vibration)]
    setv.restype = wintypes.DWORD
    return get, setv


_get, _set = _load()


def connected():
    """Slot numbers that currently have a pad."""
    st = _State()
    return [i for i in range(MAX_PADS) if _get(i, ctypes.byref(st)) == ERROR_SUCCESS]


class Pad:
    """One XInput slot. poll() returns False when the pad is gone."""

    def __init__(self, slot):
        self.slot = slot
        self._st = _State()
        self.packet = -1

    def poll(self, state):
        """Fill `state` (an InputState). Returns (alive, changed)."""
        if _get(self.slot, ctypes.byref(self._st)) != ERROR_SUCCESS:
            return False, False
        if self._st.dwPacketNumber == self.packet:
            return True, False
        self.packet = self._st.dwPacketNumber
        g = self._st.Gamepad
        val, raw = state.val, state.raw
        for bit, idx in BTN.items():
            on = bool(g.wButtons & bit)
            val[idx] = button_val(on)
            raw[idx] = 1 if on else 0
        for idx, v in ((I.LX, g.sThumbLX), (I.LY, -g.sThumbLY), (I.RX, g.sThumbRX), (I.RY, -g.sThumbRY)):
            r = clamp(v, RAW_MIN, RAW_MAX)
            raw[idx] = r
            val[idx] = raw_to_val(r)
        for idx, v in ((I.LT, g.bLeftTrigger), (I.RT, g.bRightTrigger)):
            r = trigger_to_raw(v, 0, 255)
            raw[idx] = r
            val[idx] = raw_to_val(r)
        return True, True

    def rumble(self, strong, weak):
        """0..65535 each. Quietly ignored if the pad is gone."""
        v = _Vibration(strong, weak)
        _set(self.slot, ctypes.byref(v))
