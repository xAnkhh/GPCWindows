"""Rumble: game request -> VM view -> physical pad (directions.md 4.4.1).

Three stages, all pure except PhysicalRumble:
- FFMixer turns the game's uinput force-feedback traffic on the virtual
  Xbox 360 pad into (strong, weak) 0..65535, the way ff-memless does for a
  real xpad pad: playing effects add up, gain scales, replay.length ends an
  effect (0 = until stopped).
- RumbleControl holds the GPC view (emulator-behavior-proposals.md §3):
  get_rumble = the game's request 0..100, set_rumble overrides a motor,
  block_rumble stops forwarding the game, reset_rumble clears both.
- PhysicalRumble plays the result on the grabbed pad through EV_FF on its
  evdev fd. Pads without EV_FF (the user's GameSir, A-030) are a no-op.

Motor numbers are the RUMBLE_* constants (docs/IDENTIFIERS.json).
"""
try:
    from evdev import ecodes as e, ff
except ImportError:      # Windows: no evdev; FFMixer/PhysicalRumble are Linux-only, RumbleControl is pure
    e = ff = None

RUMBLE_A, RUMBLE_B, RUMBLE_RT, RUMBLE_LT = 0, 1, 2, 3
MOTORS = (RUMBLE_A, RUMBLE_B, RUMBLE_RT, RUMBLE_LT)
MAG_MAX = 0xFFFF


def mag_to_pct(mag):
    return (min(max(mag, 0), MAG_MAX) * 100 + MAG_MAX // 2) // MAG_MAX


def pct_to_mag(pct):
    return min(max(pct, 0), 100) * MAG_MAX // 100


def byte_to_mag(b):
    return b * 257                       # 0..255 -> 0..65535 exactly


class FFMixer:
    """Game force feedback on the virtual Xbox 360 pad -> (strong, weak)."""

    def __init__(self):
        self.gain = MAG_MAX
        self.playing = {}                # effect id -> (strong, weak, end_ms or None)

    def feed(self, events, effects, now_ms):
        """events: Xbox360Output.handle_ff() output; effects: its .effects."""
        for ev in events:
            if ev[0] == "gain":
                self.gain = ev[1]
            elif ev[0] == "upload":
                # Re-uploading a playing effect changes it in place (ff-memless
                # applies the new magnitudes at once); keep its end time.
                eff = effects.get(ev[1])
                if ev[1] in self.playing and eff is not None and eff.type == e.FF_RUMBLE:
                    r = eff.u.ff_rumble_effect
                    self.playing[ev[1]] = (r.strong_magnitude, r.weak_magnitude,
                                           self.playing[ev[1]][2])
            elif ev[0] == "play":
                _, eid, count = ev
                eff = effects.get(eid)
                if count <= 0 or eff is None or eff.type != e.FF_RUMBLE:
                    self.playing.pop(eid, None)
                    continue
                r = eff.u.ff_rumble_effect
                length = eff.ff_replay.length
                end = now_ms + eff.ff_replay.delay + length * count if length else None
                self.playing[eid] = (r.strong_magnitude, r.weak_magnitude, end)
        # An erased effect is gone even if no stop came first.
        for eid in [i for i in self.playing if i not in effects]:
            del self.playing[eid]

    def level(self, now_ms):
        strong = weak = 0
        for eid, (s, w, end) in list(self.playing.items()):
            if end is not None and now_ms >= end:
                del self.playing[eid]
                continue
            strong += s
            weak += w
        g = self.gain
        return min(strong, MAG_MAX) * g // MAG_MAX, min(weak, MAG_MAX) * g // MAG_MAX

    def clear(self):
        self.playing.clear()


class RumbleControl:
    """The VM's rumble state. Values are 0..100 per RUMBLE_* motor."""

    def __init__(self):
        self.game = [0, 0, 0, 0]
        self.override = [None, None, None, None]
        self.blocked = False

    def from_game(self, strong_mag, weak_mag):
        self.game[RUMBLE_A] = mag_to_pct(strong_mag)
        self.game[RUMBLE_B] = mag_to_pct(weak_mag)

    def from_game_bytes(self, left, right):
        """uhid output reports carry 0..255 motors (left = strong)."""
        self.from_game(byte_to_mag(left), byte_to_mag(right))

    def get(self, motor):
        return self.game[motor] if motor in MOTORS else 0

    def set(self, motor, pct):
        if motor in MOTORS:
            self.override[motor] = min(max(pct, 0), 100)

    def block(self):
        self.blocked = True

    def reset(self):
        self.override = [None, None, None, None]
        self.blocked = False

    def physical(self):
        """(strong, weak) 0..65535 to play on the physical pad."""
        out = []
        for m in (RUMBLE_A, RUMBLE_B):
            if self.override[m] is not None:
                out.append(pct_to_mag(self.override[m]))
            else:
                out.append(0 if self.blocked else pct_to_mag(self.game[m]))
        return tuple(out)


class PhysicalRumble:
    """Plays (strong, weak) on a physical evdev device, only on change.

    One FF_RUMBLE effect is uploaded once and updated in place (EVIOCSFF
    with its id). ff_replay.length is 0xFFFF ms like SDL's Linux rumble, and
    set() re-plays it every REFRESH_MS so it never runs out.
    """
    LENGTH_MS = 0xFFFF
    REFRESH_MS = 30000

    def __init__(self, dev):
        self.dev = dev
        self.supported = e.EV_FF in dev.capabilities() and \
            e.FF_RUMBLE in dev.capabilities().get(e.EV_FF, [])
        self.eid = -1
        self.cur = (0, 0)
        self.played_at = 0

    def _effect(self, strong, weak):
        return ff.Effect(e.FF_RUMBLE, self.eid, 0, ff.Trigger(0, 0),
                         ff.Replay(self.LENGTH_MS, 0),
                         ff.EffectType(ff_rumble_effect=ff.Rumble(
                             strong_magnitude=strong, weak_magnitude=weak)))

    def set(self, strong, weak, now_ms):
        if not self.supported:
            return
        if (strong, weak) == self.cur and not (
                self.cur != (0, 0) and now_ms - self.played_at >= self.REFRESH_MS):
            return
        try:
            if (strong, weak) == (0, 0):
                if self.eid >= 0:
                    self.dev.write(e.EV_FF, self.eid, 0)
            else:
                self.eid = self.dev.upload_effect(self._effect(strong, weak))
                self.dev.write(e.EV_FF, self.eid, 1)
                self.played_at = now_ms
            self.cur = (strong, weak)
        except OSError:
            self.supported = False       # pad gone or driver refuses: stop trying

    def close(self):
        """Stop and remove our effect; the pad is left as it was (user rule)."""
        if self.eid >= 0:
            for op in (lambda: self.dev.write(e.EV_FF, self.eid, 0),
                       lambda: self.dev.erase_effect(self.eid)):
                try:
                    op()
                except OSError:
                    pass
        self.eid = -1
        self.cur = (0, 0)
