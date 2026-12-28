"""Draw the application icon (an open book) and save it as .icns and .ico."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen


def draw_icon(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 1024, size / 1024)
    gradient = QLinearGradient(0, 100, 0, 924)
    gradient.setColorAt(0, QColor("#4C82F0"))
    gradient.setColorAt(1, QColor("#1F4FB8"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawRoundedRect(QRectF(100, 100, 824, 824), 185, 185)
    for side in (-1, 1):
        page = QPainterPath()
        page.moveTo(512, 370)
        page.quadTo(512 + side * 130, 290, 512 + side * 290, 330)
        page.lineTo(512 + side * 290, 690)
        page.quadTo(512 + side * 130, 650, 512, 730)
        page.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#FFFFFF" if side < 0 else "#E6EDFC"))
        painter.drawPath(page)
        painter.setPen(QPen(QColor("#4C82F0"), 20, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for row in range(3):
            y = 440 + row * 80
            line = QPainterPath()
            line.moveTo(512 + side * 70, y)
            line.quadTo(512 + side * 150, y - 32, 512 + side * 235, y - 22)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(line)
    painter.end()
    return image


def main(directory: Path) -> Path:
    """Write the icon for this operating system; returns its path."""
    application = QGuiApplication.instance() or QGuiApplication([])
    directory.mkdir(parents=True, exist_ok=True)
    if sys.platform != "darwin":
        path = directory / "ShodhKosha.ico"
        if not draw_icon(256).save(str(path)):
            raise RuntimeError("Could not write the icon.")
        return path
    path = directory / "ShodhKosha.icns"
    with tempfile.TemporaryDirectory() as temporary:
        icon_set = Path(temporary) / "ShodhKosha.iconset"
        icon_set.mkdir()
        for size in (16, 32, 128, 256, 512):
            draw_icon(size).save(str(icon_set / f"icon_{size}x{size}.png"))
            draw_icon(size * 2).save(str(icon_set / f"icon_{size}x{size}@2x.png"))
        subprocess.run(["iconutil", "-c", "icns", str(icon_set), "-o", str(path)], check=True)
    del application
    return path


if __name__ == "__main__":
    print(main(Path(sys.argv[1])))
