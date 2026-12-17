"""Controller visualizer (directions 8.3.1-8.3.2) and identifier picker (8.1.5).

Draws the art from padart (D-055): the static shell, then every part by its
`b<index>` element. Sticks move their cap, pressed parts are tinted with a mask
of their own shape, triggers fill from the bottom. Every part has a Cronus
index, so the same widget lights up from a 51-value array and reports clicks
for the picker.
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QObject, QPointF, QRect, QRectF, QSettings, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import padart as PA

FOOT = 46.0                  # readout + title strip under the art (art units)
TF1X, TF1Y, TF1, TF2X, TF2Y, TF2 = 28, 29, 30, 31, 32, 33
STICKS = {PA.LS: (11, 12), PA.RS: (9, 10)}        # cap index -> (x index, y index)
TRIGGERS = (PA.LT, PA.RT)


class PadStyles(QObject):
    """Black/white shell per model (`pad_color/<model>`) and per-device art override
    (`pad_model/<device id>`), shared by every PadView."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.settings = None

    def bind(self, settings: QSettings):
        self.settings = settings
        self.changed.emit()

    def _s(self):
        return self.settings if self.settings is not None else QSettings()

    def color(self, model: str) -> str:
        c = str(self._s().value(f"pad_color/{model}", "black"))
        return c if c in PA.COLORS else "black"

    def set_color(self, model: str, color: str):
        self._s().setValue(f"pad_color/{model}", color)
        self.changed.emit()

    def device_override(self, dev_id: str | None) -> str:
        """The art the user picked for this pad, or "" (follow the family)."""
        m = str(self._s().value(f"pad_model/{dev_id}", "")) if dev_id else ""
        return m if m in PA.MODELS else ""

    def model_for_device(self, dev_id: str | None, family: str | None) -> str:
        return self.device_override(dev_id) or PA.model_for(family)

    def set_device_model(self, dev_id: str, model: str | None):
        if model:
            self._s().setValue(f"pad_model/{dev_id}", model)
        else:
            self._s().remove(f"pad_model/{dev_id}")
        self.changed.emit()


STYLES = PadStyles()
_RENDERERS: dict = {}


def renderer(model: str, color: str) -> QSvgRenderer:
    key = (model, color)
    if key not in _RENDERERS:
        _RENDERERS[key] = QSvgRenderer(QByteArray(PA.svg(model, color).encode()))
    return _RENDERERS[key]


def pad_pixmap(model: str, color: str, width: int) -> QPixmap:
    """Static picture of a pad (device list icons, previews)."""
    r = renderer(model, color)
    vb = r.viewBoxF()
    h = round(width * vb.height() / vb.width())
    img = QImage(width, h, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r.render(p, QRectF(0, 0, width, h))
    p.end()
    return QPixmap.fromImage(img)


def pad_icon(model: str, color: str) -> QIcon:
    return QIcon(pad_pixmap(model, color, 64))


class PadView(QWidget):
    """Paints a pad from a 51-value array; `clicked(index)` in picker mode."""
    clicked = Signal(int)

    def __init__(self, theme: dict, family: str = "xb1", picker: bool = False, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.picker = picker
        self.values = [0] * 51
        self.title = ""
        self.readout = not picker
        self.hover = -1
        self.model_override = None
        self._masks = {}
        self.family = family
        self._load()
        STYLES.changed.connect(self._load)
        self.setMinimumSize(210, 160)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(picker)

    # --- model ---------------------------------------------------------------------------------
    @property
    def model(self) -> str:
        return self.model_override or PA.model_for(self.family)

    def set_family(self, family: str):
        self.family = family
        self._load()

    def set_model(self, model: str | None):
        """Force an art model (None = follow the family)."""
        self.model_override = model if model in PA.MODELS else None
        self._load()

    def _load(self):
        self.color = STYLES.color(self.model)
        self.svg = renderer(self.model, self.color)
        self.vb = self.svg.viewBoxF()
        self.parts = [(i, self.svg.boundsOnElement(f"b{i}")) for i in range(51)
                      if self.svg.elementExists(f"b{i}")]
        self._masks.clear()
        self.update()

    def set_values(self, values):
        if values != self.values:
            self.values = list(values)
            self.update()

    def set_theme(self, t):
        self.theme = t
        self._masks.clear()
        self.update()

    def heightForWidth(self, w):
        return int(w * self._h() / self.vb.width())

    def _h(self):
        return self.vb.height() + (FOOT if self.readout or self.title else 0)

    def _xf(self):
        s = min(self.width() / self.vb.width(), self.height() / self._h())
        ox = (self.width() - self.vb.width() * s) / 2
        oy = (self.height() - self._h() * s) / 2
        return s, ox, oy

    # --- input -----------------------------------------------------------------------------------
    def part_at(self, pos) -> int:
        s, ox, oy = self._xf()
        p = QPointF((pos.x() - ox) / s, (pos.y() - oy) / s)
        for idx, r in reversed(self.parts):
            if r.adjusted(-3, -3, 3, 3).contains(p):
                return idx
        return -1

    def mouseMoveEvent(self, e):
        if self.picker:
            h = self.part_at(e.position())
            if h != self.hover:
                self.hover = h
                self.setCursor(Qt.CursorShape.PointingHandCursor if h >= 0 else Qt.CursorShape.ArrowCursor)
                self.update()

    def leaveEvent(self, e):
        self.hover = -1
        self.update()

    def mousePressEvent(self, e):
        if self.picker and e.button() == Qt.MouseButton.LeftButton:
            i = self.part_at(e.position())
            if i >= 0:
                self.clicked.emit(i)

    # --- painting --------------------------------------------------------------------------------
    def _v(self, i):
        return self.values[i] if i < len(self.values) else 0

    def _mask(self, idx, r: QRectF, scale: float, color: QColor, frac: float = 1.0) -> QImage:
        """The part's own shape filled with `color` (bottom `frac` of it only, for triggers)."""
        w, h = max(1, round(r.width() * scale)), max(1, round(r.height() * scale))
        key = (idx, w, h, color.rgba(), round(frac * 100))
        img = self._masks.get(key)
        if img is None:
            if len(self._masks) > 400:
                self._masks.clear()
            img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(Qt.GlobalColor.transparent)
            q = QPainter(img)
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            self.svg.render(q, f"b{idx}", QRectF(0, 0, w, h))
            q.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
            fh = round(h * frac)
            q.fillRect(QRect(0, h - fh, w, fh), color)
            q.end()
            self._masks[key] = img
        return img

    def paintEvent(self, e):
        t = self.theme
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        s, ox, oy = self._xf()
        p.translate(ox, oy)
        p.scale(s, s)
        dpr = self.devicePixelRatioF()
        self.svg.render(p, "shell", self.svg.boundsOnElement("shell"))
        on = QColor(t["pad_on"])
        travel = PA.MODELS[self.model].stick_travel
        faces = PA.MODELS[self.model].faces
        for idx, r in self.parts:
            val = self._v(idx)
            if idx in STICKS:
                xi, yi = STICKS[idx]
                r = r.translated(self._v(xi) / 100 * travel, self._v(yi) / 100 * travel)
            self.svg.render(p, f"b{idx}", r)
            if idx in TRIGGERS and val:
                c = QColor(on)
                c.setAlpha(170)
                p.drawImage(r, self._mask(idx, r, s * dpr, c, max(0, min(100, val)) / 100))
            elif val or idx == self.hover:
                c = QColor(faces.get(idx, on.name()))
                c.setAlpha(150 if val else 90)
                p.drawImage(r, self._mask(idx, r, s * dpr, c))
        if self.model in ("ps4", "ps5"):
            tp = dict(self.parts).get(PA.TOUCH)
            if tp is not None:
                for fi, fx, fy in ((TF1, TF1X, TF1Y), (TF2, TF2X, TF2Y)):
                    if self._v(fi):
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(on)
                        p.drawEllipse(QPointF(tp.center().x() + self._v(fx) / 100 * tp.width() / 2,
                                              tp.center().y() + self._v(fy) / 100 * tp.height() / 2), 7, 7)
        font = QFont(self.font())
        font.setPixelSize(17)
        p.setFont(font)
        p.setPen(QColor(t["muted"]))
        y = self.vb.height()
        W = self.vb.width()
        if self.readout:
            v = self._v
            text = (f"LS {v(11):+d}, {v(12):+d}     RS {v(9):+d}, {v(10):+d}     "
                    f"LT {v(PA.LT)}     RT {v(PA.RT)}")
            p.drawText(QRectF(0, y + 2, W, 20), Qt.AlignmentFlag.AlignCenter, text)
        if self.title:
            font.setBold(True)
            p.setFont(font)
            p.drawText(QRectF(0, y + 24, W, 20), Qt.AlignmentFlag.AlignCenter, self.title)
        p.end()
