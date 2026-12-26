"""Keyboard-first launcher, window list and explicit session exit."""
from pathlib import Path
import os
import shutil
import subprocess

from gi.repository import Gio, GLib
from PyQt5.QtCore import Qt, QEvent, QProcess, QSize
from PyQt5.QtGui import QIcon, QKeySequence
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QComboBox, QLineEdit, QListWidget, QListWidgetItem, QShortcut)
import atom_profile as prefs
import sway_ipc

HERE = Path(__file__).resolve().parent
BUILTINS = (
    ("Терминал", "terminal shell foot консоль", "utilities-terminal", ("foot",)),
    ("Файлы", "files папки", "system-file-manager", ("atom-ui", "files")),
    ("Настройки", "settings клавиши оформление", "preferences-system", ("atom-ui", "settings")),
    ("Монитор системы", "monitor процессы память cpu", "utilities-system-monitor", ("atom-ui", "monitor")),
    ("Окна", "windows переключить", "preferences-system-windows", ("atom-ui", "windows")),
    ("Звук", "audio volume микрофон", "audio-volume-high", ("pavucontrol",)),
    ("Сеть и Wi-Fi", "network интернет", "network-wireless", ("foot", "nmtui")),
    ("Последнее уведомление", "mako история", "dialog-information", ("makoctl", "restore")),
    ("Заблокировать экран", "lock", "system-lock-screen", ("swaylock", "-c", "10191d")),
    ("Выход из Atom", "logout", "system-log-out", ("atom-ui", "logout")),
)


def programs():
    for name, terms, icon, command in BUILTINS:
        if command[0] == "atom-ui":
            if command[-1] in ("logout", "windows") and not prefs.runtime():
                continue
            if command[-1] == "logout" and os.getenv("ATOM_KIND") == "login":
                terms += " выключить питание poweroff"
                if not Path("/etc/atom-live").exists():
                    terms += " перезагрузить reboot"
            command = (str(HERE / "atom-ui"), *command[1:])
        if command[0] == "swaylock" and (
                os.getenv("ATOM_KIND") != "login" or Path("/etc/atom-live").exists()):
            continue
        if not shutil.which(command[0]) or ("nmtui" in command and not shutil.which("nmtui")):
            continue
        yield name, terms, icon, command
    # GLib resolves localized names, overrides, Exec field codes and DBus launch.
    apps = sorted(Gio.AppInfo.get_all(), key=lambda a: a.get_display_name().casefold())
    for app in apps:
        if not app.should_show() or app.get_id() in {"atom-settings.desktop", "foot.desktop"}:
            continue
        icon = app.get_icon()
        names = icon.get_names() if isinstance(icon, Gio.ThemedIcon) else []
        terms = " ".join(s or "" for s in (app.get_name(), app.get_executable(), app.get_description()))
        yield app.get_display_name(), terms, next(iter(names), "application-x-executable"), app


def windows(tree, space=""):
    if tree.get("name") == "__i3_scratch":
        return
    if tree.get("type") == "workspace":
        space = tree.get("name") or ""
    if (tree.get("app_id") or tree.get("window")) and tree.get("app_id") != "atom-windows":
        if type(tree.get("id")) is int:
            title = tree.get("name") or tree.get("app_id") or "Окно"
            yield f"{space}   /   {title}", tree.get("app_id") or "", "window", tree["id"]
    for child in tree.get("nodes", []) + tree.get("floating_nodes", []):
        yield from windows(child, space)


def matches(entries, query):
    tokens = query.casefold().split()
    return [entry for entry in entries if all(
        term in (entry[0]+" "+entry[1]).casefold() for term in tokens)]


class Launcher(QWidget):
    def __init__(self, switch=False):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("atom   /   " + ("Окна" if switch else "Приложения"))
        self.resize(550, 467)
        self.setMinimumSize(360, 240)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 17, 20, 16)
        layout.setSpacing(12)
        top = QHBoxLayout()
        logo = QLabel("atom")
        logo.setObjectName("brand")
        top.addWidget(logo)
        top.addStretch()
        desc = QLabel("ОКНА" if switch else "ПРИЛОЖЕНИЯ")
        desc.setObjectName("caption")
        top.addWidget(desc)
        layout.addLayout(top)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("Найти окно…" if switch else "Найти программу или действие…")
        self.search.installEventFilter(self)
        layout.addWidget(self.search)
        self.view = QListWidget()
        self.view.setIconSize(QSize(21, 21))
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setUniformItemSizes(True)
        self.view.setTextElideMode(Qt.ElideRight)
        layout.addWidget(self.view)
        self.note = QLabel()
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        self.note.setObjectName("dim")
        layout.addWidget(self.note)
        if switch:
            if not prefs.runtime():
                raise ValueError("Список окон доступен внутри Atom.")
            with sway_ipc.session(prefs.runtime()) as wm:
                self.entries = list(windows(wm.request(sway_ipc.GET_TREE)))
        else:
            self.entries = list(programs())
        self.refresh("")
        self.view.itemClicked.connect(self.activate)
        self.view.itemActivated.connect(self.activate)
        self.search.textChanged.connect(self.refresh)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self.close)
        QShortcut(QKeySequence(Qt.Key_Return), self, activated=lambda: self.activate(self.view.currentItem()))
        self.search.setFocus()

    def eventFilter(self, source, event):
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Down, Qt.Key_Up):
            step = 1 if event.key() == Qt.Key_Down else -1
            if self.view.count():
                self.view.setCurrentRow((self.view.currentRow()+step) % self.view.count())
            return True
        return super().eventFilter(source, event)

    def refresh(self, query):
        self.view.clear()
        self.results = matches(self.entries, query)
        default = QIcon(str(HERE/"atom.svg"))
        for title, _, icon, _ in self.results:
            item = QListWidgetItem(QIcon.fromTheme(icon, default), title)
            item.setSizeHint(QSize(0, 39))
            self.view.addItem(item)
        self.view.setCurrentRow(0)
        self.note.setText("↑ ↓   Выбор      Enter   Открыть      Esc   Закрыть" if self.results
                          else "Ничего не найдено")

    def activate(self, item):
        if not item or getattr(self, "launching", False):
            return
        self.launching = True
        target = self.results[self.view.row(item)][3]
        try:
            if isinstance(target, int):
                with sway_ipc.session(prefs.runtime()) as wm:
                    wm.command(f"[con_id={target}] focus")
            elif isinstance(target, tuple):
                if not QProcess.startDetached(target[0], list(target[1:])):
                    raise OSError("Не удалось запустить приложение")
            elif not target.launch([], None):
                raise OSError("Приложение отклонило запуск")
        except (OSError, ValueError, GLib.Error) as err:
            self.launching = False
            self.note.setText(str(err))
        else:
            self.close()


class ExitDialog(QWidget):
    def __init__(self):
        if not prefs.runtime():
            raise ValueError("Выход доступен только в сеансе Atom.")
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("atom   /   Выход")
        self.setFixedWidth(420)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 22, 22, 22)
        box.setSpacing(15)
        login = os.getenv("ATOM_KIND") == "login"
        live = login and Path("/etc/atom-live").exists()
        self.action = "poweroff" if live else "logout"
        title = QLabel("Выключить Live-систему?" if live else "Завершить сеанс Atom?")
        title.setObjectName("h1")
        title.setWordWrap(True)
        box.addWidget(title)
        if login and not live:
            choice = QComboBox()
            choice.setAccessibleName("Действие при выходе")
            choice.addItem("Вернуться на экран входа", "logout")
            choice.addItem("Перезагрузить компьютер", "reboot")
            choice.addItem("Выключить компьютер", "poweroff")
            choice.currentIndexChanged.connect(lambda i: self.select(choice.itemData(i)))
            box.addWidget(choice)
        self.note = QLabel("Все изменения на Live-диске исчезнут. Скопируй важное на постоянный носитель."
                           if live else "Все программы этого сеанса закроются. Сохрани изменения перед выходом.")
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        box.addWidget(self.note)
        buttons = QHBoxLayout()
        cancel = QPushButton("Отмена")
        cancel.clicked.connect(self.close)
        buttons.addWidget(cancel)
        self.ok = QPushButton("Выключить" if live else "Выйти")
        self.ok.setObjectName("primary")
        self.ok.clicked.connect(self.finish)
        buttons.addWidget(self.ok)
        box.addLayout(buttons)
        cancel.setFocus()
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self.close)

    def select(self, action):
        self.action = action
        self.ok.setText({"logout": "Выйти", "reboot": "Перезагрузить", "poweroff": "Выключить"}[action])
        self.note.setText("Все программы этого сеанса закроются. Сохрани изменения перед выходом."
                          if action == "logout" else "Действие затронет весь компьютер. Сохрани работу во всех сеансах.")

    def finish(self):
        try:
            with sway_ipc.session(prefs.runtime()) as wm:
                if self.action == "logout":
                    wm.command("exit")
                elif os.getenv("ATOM_KIND") == "login" and self.action in ("reboot", "poweroff"):
                    subprocess.run(["systemctl", self.action], check=True, timeout=5)
                else:
                    raise ValueError("Управление питанием доступно только в отдельном сеансе.")
        except (ValueError, OSError, subprocess.SubprocessError) as err:
            self.note.setText(str(err))
