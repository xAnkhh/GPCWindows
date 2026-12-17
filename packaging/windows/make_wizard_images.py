"""Render the installer's wizard images (black and red, with the app icon) from packaging/desktop/gpcwindows.svg.

    python packaging/windows/make_wizard_images.py

Writes wizard.png / wizard@2x.png (large image, left of the Welcome and Finished pages, 164x314 at 100%)
and wizard-small.png / wizard-small@2x.png (top right of the other pages, 58x58 at 100%).
"""
import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QPen
from PySide6.QtSvg import QSvgRenderer

HERE = Path(__file__).resolve().parent
SVG = HERE.parent / "desktop" / "gpcwindows.svg"
BG, PANEL, BRAND, ACCENT, TEXT, MUTED = "#0b0b0d", "#141418", "#56040a", "#c41e2a", "#e8e8ea", "#8a8a93"


def _image(w, h):
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor(BG))
    return img


def large(scale):
    w, h = 164 * scale, 314 * scale
    img = _image(w, h)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    g = QLinearGradient(QPointF(0, 0), QPointF(0, h))
    g.setColorAt(0, QColor(PANEL))
    g.setColorAt(0.55, QColor(BG))
    g.setColorAt(1, QColor("#1a0305"))
    p.fillRect(QRectF(0, 0, w, h), g)
    # diagonal red slashes, bottom left
    for i, (alpha, off) in enumerate(((90, 0), (55, 22), (30, 44))):
        c = QColor(ACCENT)
        c.setAlpha(alpha)
        pen = QPen(c, 6 * scale)
        p.setPen(pen)
        y0 = h - (40 + off) * scale
        p.drawLine(QPointF(-10 * scale, y0 + 60 * scale), QPointF(w + 10 * scale, y0 - 40 * scale))
    p.fillRect(QRectF(w - 3 * scale, 0, 3 * scale, h), QColor(BRAND))      # red edge next to the page
    icon = 96 * scale
    QSvgRenderer(str(SVG)).render(p, QRectF((w - icon) / 2, 46 * scale, icon, icon))
    f = QFont("Segoe UI Variable Display", 1)
    f.setPixelSize(19 * scale)
    f.setWeight(QFont.Weight.Bold)
    p.setFont(f)
    p.setPen(QColor(TEXT))
    p.drawText(QRectF(0, 156 * scale, w, 26 * scale), int(Qt.AlignmentFlag.AlignCenter), "GPCWindows")
    f.setPixelSize(10 * scale)
    f.setWeight(QFont.Weight.Normal)
    f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.5 * scale)
    p.setFont(f)
    p.setPen(QColor(MUTED))
    p.drawText(QRectF(0, 184 * scale, w, 16 * scale), int(Qt.AlignmentFlag.AlignCenter), "GPC SCRIPT ENGINE")
    p.fillRect(QRectF((w - 28 * scale) / 2, 206 * scale, 28 * scale, 2 * scale), QColor(ACCENT))
    p.end()
    return img


def small(scale):
    s = 58 * scale
    img = QImage(s, s, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(str(SVG)).render(p, QRectF(0, 0, s, s))
    p.end()
    return img


def main():
    app = QGuiApplication(sys.argv)          # noqa: F841  (Qt needs one for painting)
    for name, img in (("wizard.png", large(1)), ("wizard@2x.png", large(2)),
                      ("wizard-small.png", small(1)), ("wizard-small@2x.png", small(2))):
        img.save(str(HERE / name), "PNG")
    print("wrote wizard images to", HERE)


if __name__ == "__main__":
    main()
