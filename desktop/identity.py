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
    "terminal": "M2 4H22V20H2ZM6 9 9 12 6 15M12 15H17",
    "settings": "M4 6H9M13 6H20M4 12H14M18 12H20M4 18H6M10 18H20"
                "M9 4H13V8H9ZM14 10H18V14H14ZM6 16H10V20H6Z",
    "profiles": "M2 8 12 3 22 8 12 13ZM3 12 12 17 21 12M3 16 12 21 21 16",
    "packages": "M3 7 12 2 21 7V17L12 22 3 17ZM3 7 12 12 21 7M12 12V22M8 5 16 9",
    "monitor": "M2 4H22V18H2ZM5 12H8L10 8 13 15 15 11H19M12 18V21M8 21H16",
    "desks": "M3 4H11V11H3ZM15 4H21V11H15ZM3 15H11V20H3ZM15 15H21V20H15Z",
    "window": "M3 4H21V20H3ZM3 9H21M6 6.5H6.1M9 6.5H9.1",
    "minimized": "M4 20H20M12 3V15M7 10 12 15 17 10",
    "sound": "M3 9H7L12 4V20L7 15H3ZM16 9Q19 12 16 15M19 6Q25 12 19 18",
    "network": "M2 8Q12 -1 22 8M5 12Q12 5 19 12M8 16Q12 12 16 16M12 19V20",
    "controls": "M6 20V14M6 10V4M12 20V9M12 5V4M18 20V17M18 13V4M4 12H8M10 7H14M16 15H20",
    "notice": "M4 17H20L18 14V10Q18 4 12 4T6 10V14ZM10 20Q12 22 14 20M12 2V4",
    "lock": "M5 10H19V21H5ZM8 10V7A4 4 0 0 1 16 7V10M12 14V17",
    "exit": "M8 4A9 9 0 1 0 16 4M12 2V11",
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
