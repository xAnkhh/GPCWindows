"""Lightbar and adaptive triggers on a physical DS4/DualSense (4.4.2, 4.4.4).

Writes go through the pad's hidraw node as output reports that set only
our valid flags, so hid-playstation's own reports (rumble, player LEDs)
are untouched. Layouts: docs/raw/kernel/hid-playstation.c:270-325 and
:508-539. The trigger-effect bytes (common offsets 10 and 21, valid_flag0
bits 2/3) aren't named in the kernel (reserved2[27]); they follow SDL's
HIDAPI PS5 driver, provisional until the Phase 10 hardware check (D-033).

The hidraw fd is opened before hidraw_guard revokes the user's access;
revoking doesn't close open fds (hidraw_guard.py docstring).

On close the pad is put back: the lightbar gets its previous colour and
both triggers get "off" (user rule: nothing outlives GPCWindows).

In the engine the writes run on a thread (AsyncWriter): over USB a hidraw
output report is a synchronous interrupt transfer (hidraw_send_report ->
usbhid_output_report -> usb_interrupt_msg, USB_CTRL_SET_TIMEOUT = 5 s),
which must never block the RT tick.
"""
import glob
import os
import struct
import threading
import zlib

from ..output import DS4, DUALSENSE

BUS_USB, BUS_BLUETOOTH = 0x03, 0x05
ADT_LEN = 11                         # PS5_ADT_* fields 0..10
PS5_R2, PS5_L2 = 4, 7                # trigger arguments of get_adt/set_adt
TRIGGER_OFF = bytes(ADT_LEN)         # mode 0x00 = no resistance
DUALSENSE_DEFAULT_RGB = (0, 0, 128)  # dualsense_probe: dualsense_set_lightbar(ds, 0, 0, 128)

# valid flags
DS4_FLAG0_LED = 0x02
DS_FLAG0_RIGHT_TRIGGER, DS_FLAG0_LEFT_TRIGGER = 0x04, 0x08
DS_FLAG1_LIGHTBAR = 0x04
# DualSense common-section offsets
DS_RIGHT_ADT, DS_LEFT_ADT, DS_FLAG2, DS_RGB = 10, 21, 38, 44


def _crc_tail(report):
    """Bluetooth output reports end in CRC32 over 0xA2 + report (seed PS_OUTPUT_CRC32_SEED)."""
    return report + struct.pack("<I", zlib.crc32(b"\xa2" + report))


def ds4_report(bus, rgb):
    common = bytes((DS4_FLAG0_LED, 0, 0, 0, 0, *rgb, 0, 0))          # 10 bytes
    if bus == BUS_BLUETOOTH:
        # hw_control = HID | CRC32 (0x80 | 0x40), audio_control 0.
        return _crc_tail(bytes((0x11, 0xC0, 0)) + common + bytes(61))  # 78
    return bytes((0x05,)) + common + bytes(21)                          # 32


def dualsense_common(rgb=None, right=None, left=None):
    c = bytearray(47)
    if rgb is not None:
        c[1] |= DS_FLAG1_LIGHTBAR
        c[DS_RGB:DS_RGB + 3] = bytes(rgb)
    if right is not None:
        c[0] |= DS_FLAG0_RIGHT_TRIGGER
        c[DS_RIGHT_ADT:DS_RIGHT_ADT + ADT_LEN] = right
    if left is not None:
        c[0] |= DS_FLAG0_LEFT_TRIGGER
        c[DS_LEFT_ADT:DS_LEFT_ADT + ADT_LEN] = left
    return bytes(c)


def dualsense_report(bus, common, seq=0):
    if bus == BUS_BLUETOOTH:
        # seq in the high nibble, tag 0x10 (DS_OUTPUT_TAG).
        return _crc_tail(bytes((0x31, (seq & 0x0F) << 4, 0x10)) + common + bytes(24))  # 78
    return bytes((0x02,)) + common + bytes(15)                                         # 63


def parse_dualsense_triggers(data):
    """Virtual DualSense USB output report 0x02 -> {"adt_r": bytes, "adt_l": bytes}."""
    out = {}
    if len(data) >= 1 + DS_LEFT_ADT + ADT_LEN and data[0] == 0x02:
        c = data[1:]
        if c[0] & DS_FLAG0_RIGHT_TRIGGER:
            out["adt_r"] = bytes(c[DS_RIGHT_ADT:DS_RIGHT_ADT + ADT_LEN])
        if c[0] & DS_FLAG0_LEFT_TRIGGER:
            out["adt_l"] = bytes(c[DS_LEFT_ADT:DS_LEFT_ADT + ADT_LEN])
    return out


def _read_int(path, default=0):
    try:
        with open(path) as f:
            return int(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return default


def current_lightbar(kind, hid_sys_path):
    """The colour the kernel shows now, read from the LED class (world-readable).

    DS4 has separate :red/:green/:blue/:global LEDs whose brightness reads the
    driver's state. The DualSense multicolour LED only knows what was written
    through sysfs; if that's nothing, the pad shows the probe colour.
    """
    leds = os.path.join(hid_sys_path or "", "leds")
    if kind == DS4:
        def one(suffix):
            m = glob.glob(os.path.join(leds, f"*:{suffix}"))
            return _read_int(os.path.join(m[0], "brightness")) if m else 0
        if glob.glob(os.path.join(leds, "*:global")) and not one("global"):
            return (0, 0, 0)
        return (one("red"), one("green"), one("blue"))
    m = glob.glob(os.path.join(leds, "*:rgb:indicator"))
    if m:
        try:
            with open(os.path.join(m[0], "multi_intensity")) as f:
                inten = [int(v) for v in f.read().split()[:3]]
        except (OSError, ValueError):
            inten = [0, 0, 0]
        bright = _read_int(os.path.join(m[0], "brightness"), 255)
        rgb = tuple(v * bright // 255 for v in inten)
        if any(rgb):
            return rgb
    return DUALSENSE_DEFAULT_RGB


class AdtState:
    """GPC adaptive-trigger view (emulator-behavior-proposals.md §2, get_adt..)."""

    def __init__(self):
        self.game = {PS5_R2: TRIGGER_OFF, PS5_L2: TRIGGER_OFF}
        self.over = {PS5_R2: {}, PS5_L2: {}}        # field -> byte
        self.game_seen = False

    def from_game(self, parsed):
        if "adt_r" in parsed:
            self.game[PS5_R2] = parsed["adt_r"]
            self.game_seen = True
        if "adt_l" in parsed:
            self.game[PS5_L2] = parsed["adt_l"]
            self.game_seen = True

    def get(self, trigger, field):
        if trigger not in self.game or not 0 <= field < ADT_LEN or not self.game_seen:
            return 0
        return self.game[trigger][field]

    def set(self, trigger, field, value):
        if trigger in self.over and 0 <= field < ADT_LEN:
            self.over[trigger][field] = value & 0xFF

    def setx(self, trigger, record):
        if trigger in self.over:
            for i, v in enumerate(bytes(record)[:ADT_LEN]):
                self.over[trigger][i] = v

    def off(self, trigger=None):
        for t in ((trigger,) if trigger is not None else (PS5_R2, PS5_L2)):
            if t in self.over:
                self.over[t].clear()
                self.game[t] = TRIGGER_OFF

    def forwarded(self, trigger):
        eff = bytearray(self.game[trigger])
        for i, v in self.over[trigger].items():
            eff[i] = v
        return bytes(eff)

    def cmp(self, trigger, record):
        return trigger in self.game and self.forwarded(trigger) == bytes(record)[:ADT_LEN].ljust(ADT_LEN, b"\0")


class AsyncWriter:
    """hidraw writes off the caller's thread. Keeps only the newest pending
    report per slot ("rgb", "adt"), so a stalled pad can't grow a backlog.
    Works on its own dup of the fd: the caller may close its fd at any time
    without a late write landing on a reused fd number."""

    def __init__(self, fd, write=os.write):
        self._fd = os.dup(fd)
        self._write = write
        self._cv = threading.Condition()
        self._pending = {}
        self._closing = False
        self.ok = True
        self._t = threading.Thread(target=self._run, name="hidraw-writer", daemon=True)
        self._t.start()

    def put(self, slot, report):
        with self._cv:
            if not self._closing:
                self._pending[slot] = report
                self._cv.notify()

    def _run(self):
        try:
            while True:
                with self._cv:
                    while not self._pending and not self._closing:
                        self._cv.wait()
                    if not self._pending:
                        return
                    slot = next(iter(self._pending))
                    report = self._pending.pop(slot)
                try:
                    self._write(self._fd, report)
                except OSError:
                    self.ok = False       # pad gone; capture handles the unplug
                    with self._cv:
                        self._pending.clear()
        finally:
            os.close(self._fd)

    def close(self, timeout=1.0, drain=True):
        """Finish the pending writes (drain) or drop them, then stop."""
        with self._cv:
            if not drain:
                self._pending.clear()
            self._closing = True
            self._cv.notify()
        if timeout:
            self._t.join(timeout)


class PhysicalPS:
    """Lightbar + trigger writer for one physical DS4/DualSense hidraw fd.
    async_io=True (the engine) sends through an AsyncWriter."""

    def __init__(self, kind, bus, fd, hid_sys_path=None, writer=os.write, async_io=False):
        self.kind, self.bus, self.fd = kind, bus, fd
        self._write = writer
        self._async = AsyncWriter(fd, writer) if async_io else None
        self.seq = 0
        self.saved_rgb = current_lightbar(kind, hid_sys_path)
        self.rgb = None                       # what we last sent
        self.adt = {PS5_R2: None, PS5_L2: None}
        self.ok = True

    def _send(self, report, slot):
        if not self.ok:
            return
        if self._async is not None:
            if self._async.ok:
                self._async.put(slot, report)
            else:
                self.ok = False
            return
        try:
            self._write(self.fd, report)
        except OSError:
            self.ok = False                   # pad gone; capture handles the unplug

    def _dualsense(self, slot, **kw):
        self._send(dualsense_report(self.bus, dualsense_common(**kw), self.seq), slot)
        self.seq = (self.seq + 1) & 0x0F

    def set_lightbar(self, rgb):
        rgb = tuple(min(max(int(v), 0), 255) for v in rgb)
        if rgb == self.rgb:
            return
        self.rgb = rgb
        if self.kind == DS4:
            self._send(ds4_report(self.bus, rgb), "rgb")
        else:
            self._dualsense("rgb", rgb=rgb)

    def set_triggers(self, right, left):
        """Only a DualSense has adaptive triggers; bytes are sent on change."""
        if self.kind != DUALSENSE:
            return
        r = right if right != self.adt[PS5_R2] else None
        l = left if left != self.adt[PS5_L2] else None
        if r is None and l is None:
            return
        self.adt[PS5_R2] = right
        self.adt[PS5_L2] = left
        self._dualsense("adt", right=r, left=l)

    def close(self, force=False, wait=True):
        """Put the pad back the way GPCWindows found it. force=True sends the
        restore even when we don't know what was changed (control, after
        the engine died: D-034). wait=False lets the writer thread finish
        the restore on its own fd dup while the caller goes on (pad switch)."""
        if self.kind == DUALSENSE and (force or any(v not in (None, TRIGGER_OFF)
                                                    for v in self.adt.values())):
            self._dualsense("adt", right=TRIGGER_OFF, left=TRIGGER_OFF)
        if force or (self.rgb is not None and self.rgb != self.saved_rgb):
            if self.kind == DS4:
                self._send(ds4_report(self.bus, self.saved_rgb), "rgb")
            else:
                self._dualsense("rgb", rgb=self.saved_rgb)
        self.rgb = None
        self.adt = {PS5_R2: None, PS5_L2: None}
        if self._async is not None:
            self._async.close(timeout=1.0 if wait else 0)

    def abandon(self):
        """Pad unplugged: drop pending writes, stop the writer, don't wait."""
        if self._async is not None:
            self._async.close(timeout=0, drain=False)
