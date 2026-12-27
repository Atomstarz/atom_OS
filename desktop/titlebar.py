"""Small client controls for Atom apps. Other clients keep their own decorations."""
import os
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QMenu, QToolTip
from PyQt5.QtGui import QCursor

import atom_profile as prefs
import window_actions


def menu_for(parent, callback):
    menu = QMenu(parent)
    for label, action in (("Свободное окно / сетка", "float"), ("По центру", "center"),
                          ("Левая половина", "left"), ("Правая половина", "right"),
                          ("Развернуть / вернуть размер", "maximize"), ("Свернуть", "minimize"),
                          ("На всех столах / открепить", "pin"), ("Закрыть", "close")):
        menu.addAction(label).triggered.connect(lambda _, cmd=action: callback(cmd))
    spaces = menu.addMenu("Переместить на рабочий стол")
    try:
        cfg = prefs.load()
    except (OSError, ValueError):
        cfg = prefs.defaults()
    for number, action in enumerate(window_actions.WORKSPACES[:cfg["desks"]], 1):
        label = prefs.desk_name(cfg, number).replace("&", "&&")
        spaces.addAction(label).triggered.connect(lambda _, cmd=action: callback(cmd))
    menu.exec_(QCursor.pos())
    menu.deleteLater()


class TitleBar(QFrame):
    def __init__(self, owner, popup=False):
        super().__init__(owner)
        self.setObjectName("titlebar")
        self.popup = popup
        self.press = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 4, 2)
        layout.setSpacing(2)
        if not popup:
            self.add_button(layout, "⋯", "Действия с окном", self.menu)
        title = QLabel(owner.windowTitle())
        title.setAttribute(Qt.WA_TransparentForMouseEvents)
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("caption")
        layout.addWidget(title, 1)
        if not popup:
            self.add_button(layout, "−", "Свернуть", lambda: self.run("minimize"))
            self.add_button(layout, "□", "Развернуть или вернуть размер", lambda: self.run("maximize"))
        self.add_button(layout, "×", "Закрыть", owner.close, True)

    def add_button(self, layout, label, name, fn, close=False):
        button = QPushButton(label)
        button.setObjectName("closeWindow" if close else "windowAction")
        button.setToolTip(name)
        button.setAccessibleName(name)
        button.setFocusPolicy(Qt.NoFocus)
        button.setFixedSize(34, 26)
        button.clicked.connect(lambda: fn())
        layout.addWidget(button)

    def run(self, action):
        if action == "close":
            self.window().close()
            return
        try:
            window_actions.perform(action, pid=os.getpid())
        except (ValueError, OSError) as exc:
            QToolTip.showText(QCursor.pos(), str(exc), self)

    def menu(self):
        menu_for(self, self.run)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.press = event.pos()
        elif event.button() == Qt.RightButton and not self.popup:
            self.menu()

    def mouseMoveEvent(self, event):
        if self.press is None or not event.buttons() & Qt.LeftButton:
            return
        if (event.pos() - self.press).manhattanLength() >= QApplication.startDragDistance():
            self.press = None
            handle = self.window().windowHandle()
            if handle:
                handle.startSystemMove()

    def mouseReleaseEvent(self, event):
        self.press = None

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and not self.popup:
            self.run("maximize")
