"""Paint into a QImage. No QApplication, display server or font database needed."""
import math
import random
import themes

from PyQt5.QtCore import Qt, QRectF
from PyQt5.QtGui import (QColor, QImage, QLinearGradient, QPainter,
                         QPainterPath, QPen, QRadialGradient)

PALETTES = [
    "0d1921 31555c adccac 476969 314e53 233e44 172e35 11242a 0d1b20",
    "11172a 444972 b2acd0 535979 3b4765 293855 212d46 151f34 0c1628",
    "16191e 42494f c0c6c5 545e64 424d53 303b40 222b31 172126 10171b",
]


def wallpaper(scene, width, height):
    rng = random.Random(37)
    theme = themes.get(scene) if isinstance(scene, str) else None
    a = ([QColor(c) for c in theme.sky + theme.hills] if theme else
         [QColor("#" + c) for c in PALETTES[scene].split()])
    img = QImage(width, height, QImage.Format_RGB32)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(width/1200, height/600)
    sky = QLinearGradient(0, 0, 0, 435)
    for t, col in zip((0, .6, 1), a):
        sky.setColorAt(t, col)
    p.fillRect(0, 0, 1200, 600, sky)
    halo = QRadialGradient(936, 165, 310)
    halo.setColorAt(0, QColor(211, 251, 235, 43))
    halo.setColorAt(1, QColor(211, 251, 235, 0))
    p.fillRect(0, 0, 1200, 600, halo)
    p.setPen(Qt.NoPen)
    # Keep the moon circular even on an ultrawide output.
    ratio = (width/1200)/(height/600)
    p.setBrush(QColor(theme.sun) if theme else QColor(220, 244, 224, 185))
    p.drawEllipse(QRectF(910, 165-26*ratio, 52, 52*ratio))
    for _ in range(165):
        p.setBrush(QColor(224, 249, 235, rng.randint(40, 165)))
        p.drawEllipse(QRectF(rng.random()*1200, rng.random()*240, 1.8, 1.8))
    for j in range(6):
        path = QPainterPath()
        path.moveTo(0, 600)
        drift = 0
        for x in range(0, 1201, 2):
            drift = drift*.94 + (rng.random()-.5)*5
            y = (325 + j*47 + 48*math.sin(x/182 + j*1.7)
                 + 27*math.sin(x/82 + j) + 10*math.sin(x/29 + j*1.8) + drift)
            path.lineTo(x, y)
        path.lineTo(1200, 600)
        path.closeSubpath()
        p.fillPath(path, a[3+j])
    p.end()
    return img
