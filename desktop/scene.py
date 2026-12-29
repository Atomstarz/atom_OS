"""One procedural wallpaper renderer for Sway and the layout playground."""
from PyQt5.QtCore import Qt, QRect, QRectF
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QPushButton, QWidget

from wallpaper import wallpaper
import themes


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
        self.closed = set()
        self.restore = QPushButton("Вернуть окна", self)
        self.restore.setGeometry(156, 0, 110, 21)
        self.restore.setStyleSheet("padding:0; border:0; border-radius:4px; font-size:11px")
        self.restore.clicked.connect(self.reset_windows)
        self.restore.hide()
        self.setToolTip("Миниатюры можно двигать и закрывать. Настоящие окна останутся открыты.")

    def reset_windows(self):
        self.content = [0, 1, 2]
        self.closed.clear()
        self.drag = None
        self.restore.hide()
        self.update()

    def visible_order(self):
        order = self.order if self.cfg["mode"] != 2 else [0, 1, 2]
        return [i for i in order if i not in self.closed]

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
        tiled = [i for i in range(2 if mode == 2 else 3) if i not in self.closed]
        if n not in tiled:
            return QRect()
        if len(tiled) == 1:
            return area
        left = (area.width()-gap)//2
        slot = tiled.index(n)
        if slot == 0:
            return QRect(area.x(), area.y(), left, area.height())
        right = area.width()-gap-left
        size = area.height() if len(tiled) == 2 else (area.height()-gap)//2
        return QRect(area.x()+left+gap, area.y()+(slot-1)*(size+gap), right, size)

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        for i in reversed(self.visible_order()):
            rect = self.geometry_for(i)
            if rect.contains(e.pos()):
                if QRect(rect.right()-23, rect.y(), 24, 22).contains(e.pos()):
                    self.closed.add(i)
                    self.restore.show()
                    self.update()
                    return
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
            for k in self.visible_order():
                if self.geometry_for(k).contains(e.pos()):
                    self.content[i], self.content[k] = self.content[k], self.content[i]
                    self.update()
                    break
        self.drag = None

    def paintEvent(self, event):
        if self.scene != themes.scene(self.cfg):
            self.scene = themes.scene(self.cfg)
            self.sky = wallpaper(self.scene, 1440, 540)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 12, 12)
        p.setClipPath(clip)
        p.drawImage(self.rect(), self.sky)
        theme = themes.get(self.cfg["theme"])
        accent = QColor(theme.accent if theme else self.cfg["accent"])
        p.fillRect(0, 0, self.width(), 21, QColor(theme.rail if theme else "#10191d"))
        p.setPen(accent)
        p.setFont(QFont("DejaVu Sans", 8, QFont.Bold))
        p.drawText(12, 15, "atom")
        p.setFont(QFont("DejaVu Sans", 8))
        if not self.closed:
            p.drawText(65, 15, "   ".join(str(i) for i in range(1, self.cfg["desks"]+1)))
        p.setPen(QColor(theme.text if theme else "#c7d7d9"))
        p.drawText(self.width()-110, 15, "Предпросмотр")
        order = self.visible_order()
        for i in order:
            rect = self.geometry_for(i)
            n = self.content[i]
            p.save()
            p.translate(rect.topLeft())
            w, h = rect.width(), rect.height()
            p.setBrush(QColor(theme.base if theme else "#131d21"))
            p.setPen(QPen(accent if i == order[-1] else QColor("#425459"), 1))
            p.drawRoundedRect(0, 0, w-1, h-1, 6, 6)
            p.setClipRect(2, 2, w-4, h-4)
            p.fillRect(1, 1, w-2, 21, QColor(theme.selected if theme else "#213036"))
            p.setPen(QColor(theme.text if theme else "#c4d2d6"))
            p.drawText(9, 15, ("Терминал", "Файлы", "Настройки")[n])
            p.drawText(w-19, 15, "×")
            if n == 0:
                p.setFont(QFont("DejaVu Sans Mono", 8))
                p.setPen(accent)
                p.drawText(10, 41, "~ $ uname -s")
                p.setPen(QColor(theme.text if theme else "#c9d3d5"))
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
