"""Draws the app icon (hideouthelper/assets/icon.png + icon.ico). Run: python -m tools.make_icon"""
import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath, QPen

OUT = Path(__file__).resolve().parent.parent / "hideouthelper" / "assets"
BG, FRAME, GOLD, CYAN = "#141615", "#3a3c3a", "#d9b45a", "#9fd8e3"


def draw(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 256, size / 256)
    # dark tile, lit at two corners like the game's item frames
    p.setPen(QPen(QColor(FRAME), 6))
    p.setBrush(QColor(BG))
    p.drawRoundedRect(QRectF(8, 8, 240, 240), 34, 34)
    corner = QPen(QColor(CYAN), 12, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(corner)
    p.setBrush(Qt.NoBrush)
    for pts in (((14, 78), (14, 40), (40, 14), (78, 14)), ((242, 178), (242, 216), (216, 242), (178, 242))):
        path = QPainterPath(QPointF(*pts[0]))
        path.lineTo(*pts[1])
        path.quadTo(QPointF(pts[1][0], pts[2][1]), QPointF(*pts[2]))
        path.lineTo(*pts[3])
        p.drawPath(path)
    # a bunker / house in gold
    p.setPen(QPen(QColor(GOLD), 16, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    house = QPainterPath(QPointF(56, 120))
    for x, y in ((128, 58), (200, 120)):
        house.lineTo(x, y)
    p.drawPath(house)
    body = QPainterPath(QPointF(74, 112))
    for x, y in ((74, 198), (182, 198), (182, 112)):
        body.lineTo(x, y)
    p.drawPath(body)
    # a check mark: ready to build
    p.setPen(QPen(QColor(CYAN), 18, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    check = QPainterPath(QPointF(100, 152))
    check.lineTo(122, 174)
    check.lineTo(160, 130)
    p.drawPath(check)
    p.end()
    return img


def png_bytes(img: QImage) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba)


def main():
    QGuiApplication(sys.argv)
    OUT.mkdir(parents=True, exist_ok=True)
    draw(256).save(str(OUT / "icon.png"))
    sizes = (16, 24, 32, 48, 64, 128, 256)
    pngs = [png_bytes(draw(s)) for s in sizes]
    # .ico with PNG images inside (Windows Vista and later read these)
    head = struct.pack("<HHH", 0, 1, len(sizes))
    off = 6 + 16 * len(sizes)
    entries = b""
    for s, data in zip(sizes, pngs):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), off)
        off += len(data)
    (OUT / "icon.ico").write_bytes(head + entries + b"".join(pngs))
    print("wrote", OUT / "icon.ico")


if __name__ == "__main__":
    main()
