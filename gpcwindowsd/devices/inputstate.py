"""InputState: the pad value arrays shared by the Linux and Windows device layers."""
from . import indices as I


class InputState:
    """Cronus-range values (`val`) and full-resolution values (`raw`) per index."""
    __slots__ = ("val", "raw")

    def __init__(self):
        self.val = [0] * I.SLOTS
        self.raw = [0] * I.SLOTS

    def set(self, idx, val, raw):
        self.val[idx] = val
        self.raw[idx] = raw

    def neutral(self):
        """Every button released, every axis centred, triggers at 0."""
        for i in range(I.SLOTS):
            self.val[i] = 0
            self.raw[i] = 0

    def copy(self):
        s = InputState()
        s.val[:] = self.val
        s.raw[:] = self.raw
        return s
