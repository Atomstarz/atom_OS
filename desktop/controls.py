"""Atom's control center. Workers exist only while this window is open."""
import os
import shutil

from PyQt5.QtCore import Qt, QProcess, QThread, QTimer, QSize
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QSlider,
                             QTabWidget, QShortcut, QMessageBox, QListWidget, QListWidgetItem,
                             QPlainTextEdit, QLineEdit, QScrollArea)

import control_backend as backend
import terminal

LABELS = {"sound": "Звук", "mic": "Микрофон", "brightness": "Яркость экрана",
          "wifi": "Wi-Fi", "bluetooth": "Bluetooth", "notifications": "Не беспокоить"}
WARNINGS = {"wifi": "Соединение Wi-Fi прервётся на всём компьютере.",
            "bluetooth": "На всём компьютере отключатся Bluetooth-устройства, включая мышь и клавиатуру."}


def label(value="", kind="dim"):
    widget = QLabel(value)
    widget.setObjectName(kind)
    widget.setTextFormat(Qt.PlainText)
    widget.setWordWrap(True)
    return widget


class Task(QThread):
    def __init__(self, parent, key, action, value, confirmed, device):
        super().__init__(parent)
        self.args = key, action, value, confirmed, device
        self.error = ""
        self.state = None

    def run(self):
        try:
            self.state = backend.operate(*self.args)
        except (backend.Unavailable, ValueError, OSError) as exc:
            self.error = str(exc)
        except Exception:
            # Do not log notifications or device metadata in session logs.
            self.error = "Служба вернула неожиданный ответ"


class Controls(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("atom   /   Центр управления")
        self.setObjectName("root")
        self.resize(576, 584)
        self.setMinimumSize(398, 342)
        self.tasks = {}
        self.states = {}
        self.sliders = {}
        self.switches = {}
        self.info = {}
        self.pending = {}
        self.closing = False
        self.messages = ()
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(label("Центр управления", "h1"), 1)
        refresh = QPushButton("Обновить")
        refresh.setToolTip("Обновить показания · F5")
        refresh.clicked.connect(self.refresh)
        top.addWidget(refresh)
        root.addLayout(top)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        self.devices()
        self.notices()
        self.tabs.currentChanged.connect(self.refresh)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self.close)
        QShortcut(QKeySequence(Qt.Key_F5), self, activated=self.refresh)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(6000)
        self.refresh()

    def devices(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        pane = QWidget()
        pane.setObjectName("devicesPane")
        scroll.setWidget(pane)
        self.tabs.addTab(scroll, "Устройства")
        box = QVBoxLayout(pane)
        box.setContentsMargins(14, 14, 14, 10)
        box.setSpacing(12)
        if os.getenv("ATOM_KIND") == "nested":
            box.addWidget(label("Звук, микрофон, яркость, Wi-Fi и Bluetooth общие с KDE.", "hint"))
        else:
            box.addWidget(label("Изменения применяются сразу для всего компьютера.", "hint"))
        for key in LABELS:
            if key == "notifications":
                continue
            self.row(box, key)
            if key in ("sound", "mic", "brightness"):
                slider = QSlider(Qt.Horizontal)
                slider.setAccessibleName(LABELS[key])
                slider.setRange(5 if key == "brightness" else 0, 100)
                slider.setTracking(False)
                slider.setEnabled(False)
                slider.sliderMoved.connect(lambda n, k=key: self.info[k].setText(f"{n}%"))
                slider.valueChanged.connect(lambda n, k=key: self.submit(k, "level", n))
                self.sliders[key] = slider
                box.addWidget(slider)
        box.addStretch()
        extra = QHBoxLayout()
        for title, args in (("Аудиоустройства", ("pavucontrol",)), ("Сети", ("foot", "nmtui")),
                            ("Сопряжение", ("blueman-manager",))):
            if all(shutil.which(exe) for exe in args):
                btn = QPushButton(title)
                btn.clicked.connect(lambda _, cmd=args: self.open_tool(cmd))
                extra.addWidget(btn)
        box.addLayout(extra)

    def row(self, box, key):
        line = QHBoxLayout()
        line.addWidget(label(LABELS[key], "label"))
        self.info[key] = label("Проверяю…")
        self.info[key].setMaximumHeight(46)
        line.addWidget(self.info[key], 1)
        if key != "brightness":
            switch = QPushButton("Включить")
            switch.setEnabled(False)
            switch.setMinimumWidth(114)
            switch.clicked.connect(lambda _, k=key: self.toggle(k))
            self.switches[key] = switch
            line.addWidget(switch)
        box.addLayout(line)

    def notices(self):
        pane = QWidget()
        box = QVBoxLayout(pane)
        box.setContentsMargins(14, 14, 14, 10)
        box.setSpacing(10)
        self.tabs.addTab(pane, "Уведомления")
        self.row(box, "notifications")
        box.addWidget(label("Срочные уведомления остаются видны даже в тихом режиме.", "hint"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск по приложению и тексту")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        box.addWidget(self.search)
        self.listing = QListWidget()
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.listing.setTextElideMode(Qt.ElideRight)
        self.listing.currentRowChanged.connect(self.selection)
        box.addWidget(self.listing, 2)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Здесь будут уведомления текущего сеанса Atom")
        self.detail.setMinimumHeight(64)
        box.addWidget(self.detail, 1)
        bottom = QHBoxLayout()
        self.total = label()
        bottom.addWidget(self.total, 1)
        self.dismiss = QPushButton("Закрыть уведомление")
        self.dismiss.setEnabled(False)
        self.dismiss.clicked.connect(self.dismiss_current)
        bottom.addWidget(self.dismiss)
        box.addLayout(bottom)

    def open_tool(self, args):
        if args[0] == "foot":
            args = ("foot", *terminal.session_options(), *args[1:])
        if not QProcess.startDetached(args[0], list(args[1:])):
            QMessageBox.warning(self, "Atom", "Не удалось открыть приложение")

    def poll(self):
        if self.isActiveWindow() and self.isVisible() and not self.closing:
            self.refresh()

    def refresh(self):
        for key in LABELS:
            if (self.tabs.currentIndex() == 1) == (key == "notifications"):
                self.submit(key)

    def submit(self, key, action="read", value=None, confirmed=False):
        if self.closing and action != "level":
            return
        if key in self.tasks:
            if action == "level":
                self.pending[key] = value
            return
        if key in self.sliders and self.sliders[key].isSliderDown() and action == "read":
            return
        state = self.states.get(key, backend.State())
        job = Task(self, key, action, value, confirmed, state.device)
        self.tasks[key] = job
        if key in self.switches:
            self.switches[key].setEnabled(False)
        if key == "notifications":
            self.dismiss.setEnabled(False)
        if action != "read":
            self.info[key].setText("Применяю…")
        job.finished.connect(self.finished)
        job.start()

    def finished(self):
        job = self.sender()
        key, action, value, _, _ = job.args
        self.tasks.pop(key)
        job.deleteLater()
        # A quick close after dragging must still apply the last released value.
        if key in self.pending:
            self.submit(key, "level", self.pending.pop(key))
            return
        if self.closing:
            if not self.tasks:
                self.close()
            return
        state = job.state or backend.State(job.error)
        self.states[key] = state
        summary = state.description
        if key in self.sliders:
            slider = self.sliders[key]
            slider.setEnabled(state.level is not None)
            if state.level is not None:
                if not slider.isSliderDown():
                    slider.blockSignals(True)
                    slider.setValue(state.level)
                    slider.blockSignals(False)
                summary = f"{state.level}%" + (" · без звука" if state.enabled is False else "")
        if key in self.switches:
            control = self.switches[key]
            control.setEnabled(state.enabled is not None)
            control.setText("Выключить" if state.enabled else "Включить")
            if state.enabled is None:
                control.setText("Недоступно")
            control.setAccessibleName(LABELS[key] + " · " + control.text())
        if key == "notifications":
            if state.enabled is not None:
                summary = "Включён" if state.enabled else "Выключен"
            if self.messages != state.messages:
                self.messages = state.messages
                self.filter()
            else:
                self.selection()
        if action == "switch" and state.enabled is not None and value != state.enabled:
            summary = "Состояние ещё не изменилось"
        self.info[key].setText(summary)

    def toggle(self, key):
        state = self.states.get(key)
        if key in self.tasks or state is None or state.enabled is None:
            return
        enable = not state.enabled
        confirmed = False
        if not enable and key in WARNINGS:
            polling = self.timer.isActive()
            self.timer.stop()
            answer = QMessageBox.question(self, f"Выключить {LABELS[key]}?", WARNINGS[key],
                                          QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if polling:
                self.timer.start()
            if answer != QMessageBox.Yes:
                return
            confirmed = True
        self.submit(key, "switch", enable, confirmed)

    def filter(self):
        previous = self.current()
        search = self.search.text().casefold().split()
        self.listing.blockSignals(True)
        self.listing.clear()
        selected = 0
        for item in self.messages:
            text = f"{item.app} {item.summary} {item.body}".casefold()
            if not all(token in text for token in search):
                continue
            prefix = "Срочно" if item.critical else "Сейчас"
            if not item.active:
                prefix = "История"
            title = " ".join((item.summary or item.body).split())
            line = QListWidgetItem(f"{prefix}   ·   {item.app}   /   {title}")
            line.setData(Qt.UserRole, item)
            line.setSizeHint(QSize(0, 35))
            if previous and item.ident == previous.ident:
                selected = self.listing.count()
            self.listing.addItem(line)
        self.listing.setCurrentRow(selected)
        self.listing.blockSignals(False)
        self.total.setText(f"Показано {self.listing.count()} из {len(self.messages)}")
        self.selection()

    def current(self):
        item = self.listing.currentItem()
        return item.data(Qt.UserRole) if item else None

    def selection(self):
        item = self.current()
        self.dismiss.setEnabled(bool(item and item.active and "notifications" not in self.tasks))
        text = f"{item.app}   ·   {item.summary}\n{item.body}" if item else ""
        if self.detail.toPlainText() != text:
            self.detail.setPlainText(text)

    def dismiss_current(self):
        item = self.current()
        if item and item.active:
            self.submit("notifications", "dismiss", item.ident)

    def closeEvent(self, event):
        self.timer.stop()
        self.closing = True
        if self.tasks:
            self.setEnabled(False)
            event.ignore()
        else:
            event.accept()
