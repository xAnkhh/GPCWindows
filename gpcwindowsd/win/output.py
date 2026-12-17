"""Virtual Xbox 360 pad on Windows through ViGEmBus (vgamepad).

Same interface as output/xbox360.py: write(state) reads `raw`, neutral(),
close(). Game rumble arrives on a ViGEm callback thread, which stores the
latest (large, small) pair in `rumble`; the engine loop reads it every pass.
"""
import ctypes
import time

import vgamepad as vg

from ..devices import indices as I
from . import xinput
from ..devices.normalize import RAW_MAX, RAW_MIN, clamp, raw_to_trigger

B = vg.XUSB_BUTTON
BUTTONS = {
    I.A: B.XUSB_GAMEPAD_A, I.B: B.XUSB_GAMEPAD_B, I.X: B.XUSB_GAMEPAD_X, I.Y: B.XUSB_GAMEPAD_Y,
    I.START: B.XUSB_GAMEPAD_START, I.BACK: B.XUSB_GAMEPAD_BACK,
    I.LS: B.XUSB_GAMEPAD_LEFT_THUMB, I.RS: B.XUSB_GAMEPAD_RIGHT_THUMB,
    I.LB: B.XUSB_GAMEPAD_LEFT_SHOULDER, I.RB: B.XUSB_GAMEPAD_RIGHT_SHOULDER,
    I.GUIDE: B.XUSB_GAMEPAD_GUIDE,
    I.UP: B.XUSB_GAMEPAD_DPAD_UP, I.DOWN: B.XUSB_GAMEPAD_DPAD_DOWN,
    I.LEFT: B.XUSB_GAMEPAD_DPAD_LEFT, I.RIGHT: B.XUSB_GAMEPAD_DPAD_RIGHT,
}


def _axis(v):
    return clamp(v, RAW_MIN, RAW_MAX)


class ViGEmXbox360:
    kind = "xbox360"

    # Stick values (LX, LY, RX, RY) the new pad shows briefly, to find its XInput slot. No physical pad
    # reports exactly these; games see a 1-2 count twitch for a few ms. Two of them, sent in turn:
    # ViGEm drops a report identical to the last one submitted, and the first report after plug-in is
    # lost while Windows brings the pad up, so repeating one mark would never get through.
    MARKS = ((1, 0, 0, -2), (2, 0, 0, -1))

    def __init__(self, slot=0):
        before = set(xinput.connected())
        self.pad = vg.VX360Gamepad()
        self.rumble = (0, 0)           # latest (large, small) 0..255 from the game
        self.pad.register_notification(self._on_rumble)
        self._last = None
        # The mark report does two jobs. A new ViGEm pad serves leftover memory (stick offsets of several
        # percent) until a report that differs from all-zeros arrives (an all-zero first report is
        # ignored), and vgamepad's get_index() is not the XInput slot (it said 1 while the pad sat on
        # slot 0). Telling slots apart by which one appeared would pick a real pad that connects at the
        # same moment, so look for the slot that shows the mark instead.
        self._index = self._find_slot(before)
        self.neutral()

    def locate(self, timeout=0.3):
        """Try again to find our slot (after a failed detection); then put the last report back."""
        if self._index is None:
            r = self.pad.report
            fields = ("wButtons", "bLeftTrigger", "bRightTrigger", "sThumbLX", "sThumbLY", "sThumbRX", "sThumbRY")
            saved = [getattr(r, k) for k in fields]
            self._index = self._find_slot(set(), timeout)
            for k, v in zip(fields, saved):          # _find_slot left a mark in the report: put the state back
                setattr(r, k, v)
            self.pad.update()
        return self._index

    def _find_slot(self, before, timeout=3.0):
        st = xinput._State()
        r = self.pad.report
        deadline = time.monotonic() + timeout
        resend = 0.0
        k = 0
        while time.monotonic() < deadline:
            if time.monotonic() >= resend:
                # The whole report is the mark: buttons and triggers released too, so a pad that is
                # holding something (locate() on a live pad) still matches.
                r.wButtons = 0
                r.bLeftTrigger = r.bRightTrigger = 0
                r.sThumbLX, r.sThumbLY, r.sThumbRX, r.sThumbRY = self.MARKS[k % 2]
                self.pad.update()
                k += 1
                resend = time.monotonic() + 0.05
            for s in range(xinput.MAX_PADS):
                # No `before` filter: a new pad can reuse the slot a just-closed pad still appeared in.
                # The mark alone identifies it; no physical pad reports those exact values.
                if xinput._get(s, ctypes.byref(st)) != xinput.ERROR_SUCCESS:
                    continue
                g = st.Gamepad
                if (g.sThumbLX, g.sThumbLY, g.sThumbRX, g.sThumbRY) in self.MARKS and g.wButtons == 0:
                    return s
            time.sleep(0.01)
        return None

    def _on_rumble(self, client, target, large_motor, small_motor, led_number, user_data):
        self.rumble = (int(large_motor), int(small_motor))

    @property
    def index(self):
        """XInput slot of the virtual pad, so the physical reader never reads it."""
        return self._index

    def write(self, state):
        raw = state.raw
        key = tuple(raw[:38])
        if key == self._last:
            return
        p = self.pad
        mask = 0
        for idx, bit in BUTTONS.items():
            if raw[idx]:
                mask |= bit
        p.report.wButtons = mask
        p.report.bLeftTrigger = raw_to_trigger(raw[I.LT], 0, 255)
        p.report.bRightTrigger = raw_to_trigger(raw[I.RT], 0, 255)
        p.report.sThumbLX = _axis(raw[I.LX])
        p.report.sThumbLY = _axis(-raw[I.LY])        # canonical Y is negative = up
        p.report.sThumbRX = _axis(raw[I.RX])
        p.report.sThumbRY = _axis(-raw[I.RY])
        p.update()
        self._last = key

    def neutral(self):
        self._last = None
        self.pad.reset()
        self.pad.update()

    def close(self):
        try:
            self.neutral()
        finally:
            try:
                self.pad.unregister_notification()
            except Exception:
                pass
            del self.pad
