"""Small, palette-aware vector marks shared by the desktop clients."""
from functools import lru_cache
from pathlib import Path

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon, QPainter, QPixmap
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import QLabel, QPushButton

MARK = Path(__file__).with_name("atom.svg").read_text()
PATHS = {
    "home": "M3 10 12 3 21 10V20H15V14H9V20H3Z",
    "downloads": "M12 3V15M7 10L12 15 17 10M4 16V20H20V16",
    "documents": "M6 3H14L19 8V21H6ZM14 3V8H19M9 12H16M9 16H14",
    "pictures": "M3 5H21V19H3ZM3 17 9 11 14 16 17 13 21 17M15 9H16",
    "folder": "M2 6Q2 4 4 4H10L13 7H20Q22 7 22 9V18Q22 20 20 20H4Q2 20 2 18ZM3 10H21",
    "back": "M15 5 8 12 15 19",
    "forward": "M9 5 16 12 9 19",
    "up": "M5 11 12 4 19 11M12 4V20",
    "reload": "M20 5V11H14M20 11A8 8 0 1 0 19 16",
    "star": "M12 2 15 9 22 10 17 15 18 22 12 18 6 22 7 15 2 10 9 9Z",
    "search": "M16 16 21 21M18 10.5A7.5 7.5 0 1 1 3 10.5A7.5 7.5 0 0 1 18 10.5",
    "add": "M4 12H20M12 4V20",
    "split": "M4 4H20Q22 4 22 6V18Q22 20 20 20H4Q2 20 2 18V6Q2 4 4 4ZM12 4V20",
    "menu": "M4 6H20M4 12H20M4 18H20",
}


@lru_cache(maxsize=128)
def icon(name, color):
    if name == "atom":
        svg = MARK.replace("#9ad9bc", color).replace('fill="#10181c"', 'fill="none"')
    else:
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
               f'stroke="{color}" stroke-width="1.8" stroke-linecap="round" '
               f'stroke-linejoin="round"><path d="{PATHS[name]}"/></svg>')
    size = 80 if name == "atom" else 36
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    result = QIcon(pix)
    result.addPixmap(pix, QIcon.Selected)
    return result


class Mark(QLabel):
    def __init__(self):
        super().__init__()
        self.setObjectName("mark")
        self.setFixedSize(40, 40)
        self.setAccessibleName("Atom")

    def paintEvent(self, event):
        painter = QPainter(self)
        icon("atom", self.palette().windowText().color().name()).paint(painter, self.rect())


class Tool(QPushButton):
    def __init__(self, symbol, hint, callback):
        super().__init__()
        self.symbol = symbol
        self.setObjectName("fileTool")
        self.setToolTip(hint)
        self.setAccessibleName(hint.split("   ")[0].split("\n")[0])
        self.setFixedSize(32, 34)
        self.clicked.connect(lambda: callback())

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        if not self.isEnabled():
            painter.setOpacity(.4)
        glyph = icon(self.symbol, self.palette().buttonText().color().name())
        glyph.paint(painter, self.rect().adjusted(7, 8, -7, -8))
