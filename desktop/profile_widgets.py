"""Shared controls for the profile library and draft dialogs."""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QLabel, QPushButton


def label(value="", kind="dim"):
    w = QLabel(value)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(kind)
    w.setWordWrap(True)
    return w


def button(name, fn, kind=""):
    w = QPushButton(name)
    w.setObjectName(kind)
    w.setAutoDefault(False)
    w.clicked.connect(lambda: fn())
    return w


def combo(options, index):
    w = QComboBox()
    w.addItems(options)
    w.setCurrentIndex(index)
    return w
