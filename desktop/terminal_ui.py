"""Shared controls for the settings draft and portable profiles."""
from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLabel, QWidget

import terminal


class Options(QWidget):
    changed = pyqtSignal(dict)

    def __init__(self, value):
        super().__init__()
        layout = QFormLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.palette = QCheckBox("Использовать палитру Atom")
        self.palette.clicked.connect(self.edited)
        layout.addRow(self.palette)
        self.size = self.choice(layout, "Размер шрифта", terminal.SIZES)
        self.lines = self.choice(layout, "Прокрутка", terminal.LINES)
        tip = QLabel("Только для новых окон. Чем больше строк, тем больше памяти может занять "
                     "вывод команд. Личный foot.ini имеет приоритет.")
        tip.setObjectName("dim")
        tip.setWordWrap(True)
        layout.addRow(tip)
        self.reset(value)

    def choice(self, layout, title, values):
        box = QComboBox()
        box.setAccessibleName(title)
        for key, name in values.items():
            box.addItem(name, key)
        box.activated[int].connect(self.edited)
        layout.addRow(title, box)
        return box

    def reset(self, value):
        self.palette.setChecked(value["palette"])
        self.size.setCurrentIndex(self.size.findData(value["size"]))
        self.lines.setCurrentIndex(self.lines.findData(value["lines"]))

    def value(self):
        return dict(palette=self.palette.isChecked(), size=self.size.currentData(), lines=self.lines.currentData())

    def edited(self):
        self.changed.emit(self.value())
