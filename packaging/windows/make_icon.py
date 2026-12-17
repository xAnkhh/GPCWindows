"""Render packaging/desktop/gpcwindows.svg into a multi-size gpcwindows.ico (Windows app icon).

    python packaging/windows/make_icon.py
"""
import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

HERE = Path(__file__).resolve().parent
SVG = HERE.parent / "desktop" / "gpcwindows.svg"
SIZES = (16, 24, 32, 48, 64, 128, 256)


def png(renderer, size):
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(p)
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def main():
    app = QGuiApplication(sys.argv)          # noqa: F841  (Qt needs one for painting)
    r = QSvgRenderer(str(SVG))
    images = [(s, png(r, s)) for s in SIZES]
    out = bytearray(struct.pack("<HHH", 0, 1, len(images)))
    offset = 6 + 16 * len(images)
    for s, data in images:
        out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    for _, data in images:
        out += data
    (HERE / "gpcwindows.ico").write_bytes(out)
    (HERE / "gpcwindows.png").write_bytes(images[-1][1])
    print("wrote", HERE / "gpcwindows.ico")


if __name__ == "__main__":
    main()
