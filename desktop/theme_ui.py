"""Color chooser, Qt palette and classic QSS fallbacks for Atom clients."""
import re

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PyQt5.QtWidgets import QApplication, QComboBox, QHBoxLayout, QWidget

import themes


def chips(palette):
    pix = QPixmap(72, 18)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    for i, color in enumerate(palette.chips):
        painter.fillRect(i*18, 0, 18, 18, QColor(color))
    painter.end()
    return QIcon(pix)


class PaletteBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setPen(self.palette().color(QPalette.ButtonText))
        x, y = self.width()-15, self.height()//2
        painter.drawLine(x-4, y-2, x, y+2)
        painter.drawLine(x, y+2, x+4, y-2)
        painter.end()


class Picker(QWidget):
    changed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.palette_box = PaletteBox()
        self.palette_box.setAccessibleName("Палитра Atom")
        self.palette_box.setToolTip("Классика или одно из сочетаний Сандзо Вады")
        self.palette_box.setIconSize(QSize(72, 18))
        self.palette_box.setMaxVisibleItems(13)
        self.palette_box.addItem(themes.NAMES[themes.CLASSIC], None)
        for number, p in themes.PALETTES.items():
            self.palette_box.addItem(chips(p), f"{number} · {p.name}", number)
        self.mode = PaletteBox()
        self.mode.setAccessibleName("Светлая или тёмная тема")
        self.mode.setToolTip("День — светлая тема, Ночь — тёмная. Режим не меняется по часам.")
        for key, name in themes.MODES.items():
            self.mode.addItem(name, key)
        row.addWidget(self.palette_box, 1)
        row.addWidget(self.mode)
        self.palette_box.activated.connect(self.choose)
        self.mode.activated.connect(self.switch)
        self.set_theme(themes.CLASSIC)

    def set_theme(self, key):
        if key == themes.CLASSIC:
            self.palette_box.setCurrentIndex(0)
            self.mode.hide()
        else:
            _, number, mode = key.split("-")
            self.palette_box.setCurrentIndex(self.palette_box.findData(int(number)))
            self.mode.setCurrentIndex(self.mode.findData(mode))
            self.mode.show()

    def choose(self, index):
        number = self.palette_box.itemData(index)
        if number is None:
            self.changed.emit(themes.CLASSIC)
        else:
            mode = self.mode.currentData() if not self.mode.isHidden() else themes.PALETTES[number].initial
            self.changed.emit(f"wada-{number}-{mode}")

    def switch(self, index):
        number = self.palette_box.currentData()
        if number is not None:
            self.changed.emit(f"wada-{number}-{self.mode.itemData(index)}")


# Group the original QSS literals by role. A single substitution avoids treating
# the newly inserted palette colors as another token.
CLASSIC_COLORS = {
    "base": "151e22 162125 1c272c 112620 141e22 19262b 1c292f 111c21 111b20 121d23",
    "rail": "10181c 223037 1a2429 1c2a30 233339 152025 0f181c 1b292e 121c20 1e2c32 1b282e",
    "selected": "2c3d44 394e55 34484a 233337 2c3a40 223335 243439 40575e 28443e 336453 253b3c 2c4542 33464d 354a4e",
    "text": "e2ebea d0dde0 afc0c5 afc1c6 d7e3e3 c0d3d4 c7d7d9 e4ffef",
    "dim": "8da1a7 9daeb4 73878e 91aaa6",
    "edge": "29363b 2a383d 334249 263539 42545b 34454c 34474d 35454b 35474c 293b40",
    "accent": "425359 49625f",
    "alert": "efb6ac 80524f",
}
ROLES = {"#"+c: role for role, codes in CLASSIC_COLORS.items() for c in codes.split()}


def apply(cfg, sheet):
    app = QApplication.instance()
    theme = themes.get(cfg["theme"])
    palette = app.style().standardPalette()
    if theme:
        for role, value in (
            (QPalette.Window, theme.base), (QPalette.Base, theme.base),
            (QPalette.AlternateBase, theme.rail), (QPalette.Button, theme.rail),
            (QPalette.Highlight, theme.selected), (QPalette.HighlightedText, theme.accent),
            (QPalette.Text, theme.text), (QPalette.WindowText, theme.text),
            (QPalette.ButtonText, theme.text), (QPalette.Link, theme.accent),
            (QPalette.PlaceholderText, theme.dim)
        ):
            palette.setColor(role, QColor(value))

        def replace(match):
            code = match.group()
            return getattr(theme, ROLES[code]) if code in ROLES else code

        sheet = re.sub(r"#[a-f0-9]{6}", replace, sheet)
        sheet += "\nQWidget { selection-color: ACCENT; selection-background-color: " + theme.selected + "; }"
    app.setPalette(palette)
    app.setStyleSheet(sheet.replace("ACCENT", theme.accent if theme else cfg["accent"]))
