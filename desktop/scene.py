"""One procedural wallpaper renderer for Sway and the layout playground."""
import math
import random

from PyQt5.QtCore import Qt, QRect, QRectF
from PyQt5.QtGui import (QColor, QFont, QImage, QLinearGradient, QPainter,
                         QPainterPath, QPen, QRadialGradient)
from PyQt5.QtWidgets import QWidget

PALETTES = [
    "0d1921 31555c adccac 476969 314e53 233e44 172e35 11242a 0d1b20",
    "11172a 444972 b2acd0 535979 3b4765 293855 212d46 151f34 0c1628",
    "16191e 42494f c0c6c5 545e64 424d53 303b40 222b31 172126 10171b",
]


def wallpaper(scene, width, height):
    rng = random.Random(37)
    a = [QColor("#" + c) for c in PALETTES[scene].split()]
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
    p.setBrush(QColor(220, 244, 224, 185))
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


class Playground(QWidget):
    """A local layout sandbox. Dragging never sends compositor commands."""
    def __init__(self, cfg):
        super().__init__()
        self.setMinimumHeight(174)
        self.cfg = cfg
        self.scene = -1
        self.drag = None
        self.last_mode = None
        self.content = [0, 1, 2]
        self.free = [(0.08, .20), (.52, .35), (.84, .64)]
        self.order = [0, 1, 2]
        self.setToolTip("Перетащи окно мышью. В тайлинге окна меняются местами.")

    def geometry_for(self, n):
        w, h = self.width(), self.height()
        gap = int(self.cfg["gap"]*.48) + 2
        area = QRect(13, 30, w-26, h-43)
        mode = self.cfg["mode"]
        if mode == 0 or (mode == 2 and n == 2):
            ww = int(w * (.41, .32, .29)[n])
            hh = int(h * (.63, .51, .55)[n])
            x, y = self.free[n]
            return QRect(int(x*(w-ww)), 22+int(y*(h-hh-22)), ww, hh)
        left = (area.width()-gap)//2
        if n == 0:
            return QRect(area.x(), area.y(), left, area.height())
        right = area.width()-gap-left
        size = area.height() if mode == 2 else (area.height()-gap)//2
        return QRect(area.x()+left+gap, area.y()+(n-1)*(size+gap), right, size)

    def mousePressEvent(self, e):
        order = self.order if self.cfg["mode"] != 2 else [0, 1, 2]
        for i in reversed(order):
            rect = self.geometry_for(i)
            if rect.contains(e.pos()):
                self.drag = i, e.pos() - rect.topLeft()
                self.order.remove(i)
                self.order.append(i)
                self.update()
                return

    def mouseMoveEvent(self, e):
        if self.drag is None:
            return
        i, offset = self.drag
        if self.cfg["mode"] == 0 or (self.cfg["mode"] == 2 and i == 2):
            box = self.geometry_for(i)
            origin = e.pos()-offset
            self.free[i] = (min(1, max(0, origin.x()/(self.width()-box.width()))),
                            min(1, max(0, (origin.y()-22)/(self.height()-22-box.height()))))
            self.update()

    def mouseReleaseEvent(self, e):
        if self.drag and self.cfg["mode"] == 1:
            i = self.drag[0]
            for k in range(3):
                if self.geometry_for(k).contains(e.pos()):
                    self.content[i], self.content[k] = self.content[k], self.content[i]
                    self.update()
                    break
        self.drag = None

    def paintEvent(self, event):
        if self.scene != self.cfg["scene"]:
            self.scene = self.cfg["scene"]
            self.sky = wallpaper(self.scene, 1440, 540)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 12, 12)
        p.setClipPath(clip)
        p.drawImage(self.rect(), self.sky)
        accent = QColor(self.cfg["accent"])
        p.fillRect(0, 0, self.width(), 21, QColor("#10191d"))
        p.setPen(accent)
        p.setFont(QFont("DejaVu Sans", 8, QFont.Bold))
        p.drawText(12, 15, "atom")
        p.setFont(QFont("DejaVu Sans", 8))
        p.drawText(65, 15, "1    2    3    4")
        p.setPen(QColor("#c7d7d9"))
        p.drawText(self.width()-110, 15, "Предпросмотр")
        order = self.order if self.cfg["mode"] != 2 else [0, 1, 2]
        for i in order:
            rect = self.geometry_for(i)
            n = self.content[i]
            p.save()
            p.translate(rect.topLeft())
            w, h = rect.width(), rect.height()
            p.setBrush(QColor("#131d21"))
            p.setPen(QPen(accent if i == order[-1] else QColor("#425459"), 1))
            p.drawRoundedRect(0, 0, w-1, h-1, 6, 6)
            p.setClipRect(2, 2, w-4, h-4)
            p.fillRect(1, 1, w-2, 21, QColor("#213036"))
            p.setPen(QColor("#c4d2d6"))
            p.drawText(9, 15, ("Терминал", "Файлы", "Настройки")[n])
            p.drawText(w-19, 15, "×")
            if n == 0:
                p.setFont(QFont("DejaVu Sans Mono", 8))
                p.setPen(accent)
                p.drawText(10, 41, "~ $ uname -s")
                p.setPen(QColor("#c9d3d5"))
                p.drawText(10, 58, "Linux")
                p.setPen(accent)
                p.drawText(10, 75, "~ $ ▏")
            elif n == 1:
                for x in range(12, w-24, 33):
                    p.fillRect(x, 35, 18, 12, QColor("#7eabbc"))
                    p.fillRect(x, 33, 8, 2, QColor("#7eabbc"))
                    p.fillRect(x, 53, 18, 2, QColor("#607780"))
            else:
                for j in range(3):
                    y = 33+20*j
                    p.fillRect(10, y, w//3, 3, QColor("#51666e"))
                    p.setBrush(accent if j != 1 else QColor("#44565d"))
                    p.setPen(Qt.NoPen)
                    p.drawRoundedRect(w-30, y-3, 18, 9, 4, 4)
            p.restore()
        p.end()
