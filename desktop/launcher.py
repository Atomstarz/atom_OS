"""Keyboard-first launcher, window list and explicit session exit."""
from pathlib import Path
import os
import shutil
import subprocess

from PyQt5.QtCore import Qt, QEvent, QProcess, QSize, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QIcon, QKeySequence
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QComboBox, QLineEdit, QListWidget, QListWidgetItem, QShortcut)
import atom_profile as prefs
import sway_ipc
import window_actions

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


def installed():
    # GLib resolves localized names, overrides, Exec field codes and DBus launch.
    from gi.repository import Gio
    apps = sorted(Gio.AppInfo.get_all(), key=lambda a: a.get_display_name().casefold())
    for app in apps:
        if not app.should_show() or app.get_id() in {"atom-settings.desktop", "foot.desktop"}:
            continue
        icon = app.get_icon()
        names = icon.get_names() if isinstance(icon, Gio.ThemedIcon) else []
        terms = " ".join(s or "" for s in (app.get_name(), app.get_executable(), app.get_description()))
        yield app.get_display_name(), terms, next(iter(names), "application-x-executable"), app


class Catalog(QThread):
    ready = pyqtSignal(object)

    def run(self):
        try:
            self.ready.emit(list(installed()))
        except (ImportError, OSError, RuntimeError) as err:
            self.ready.emit(str(err))


def windows(tree, include_hidden=False):
    for node, workspace, _ in window_actions.leaves(tree):
        app = node.get("app_id") or ""
        if app in window_actions.POPUPS:
            continue
        minimized = window_actions.hidden(workspace)
        if minimized and not include_hidden:
            continue
        label = "Свёрнуто" if minimized else workspace.get("name") or ""
        title = node.get("name") or app or "Окно"
        yield f"{label}   /   {title}", app, "minimized" if minimized else "window", node["id"]


def search_index(entries):
    return [(entry[0]+" "+entry[1]).casefold() for entry in entries]


def matches(entries, query, index=None):
    if index is None:
        index = search_index(entries)
    tokens = query.casefold().split()
    return [item for item, text in zip(entries, index) if all(token in text for token in tokens)]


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
        self.switch = switch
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
        if switch:
            self.resize(624, 490)
            tools = QHBoxLayout()
            self.tools = {}
            for action, label in (("focus", "Открыть"), ("minimize", "Свернуть"), ("maximize", "Развернуть"),
                                  ("more", "Ещё"), ("close", "Закрыть")):
                btn = QPushButton(label)
                btn.clicked.connect(lambda _, cmd=action: self.action(cmd))
                self.tools[action] = btn
                tools.addWidget(btn)
            layout.addLayout(tools)
            self.view.currentRowChanged.connect(self.selection)
            self.view.setContextMenuPolicy(Qt.CustomContextMenu)
            self.view.customContextMenuRequested.connect(self.context)
        self.note = QLabel()
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        self.note.setObjectName("dim")
        layout.addWidget(self.note)
        self.catalog = None
        self.loading = False
        if switch:
            if not prefs.runtime():
                raise ValueError("Список окон доступен внутри Atom.")
            with sway_ipc.session(prefs.runtime()) as wm:
                self.entries = list(windows(wm.request(sway_ipc.GET_TREE), include_hidden=True))
        else:
            self.entries = list(programs())
            # Show built-ins and accept typing while GIO reads the desktop files.
            self.loading = True
            self.catalog = Catalog(self)
            self.catalog.ready.connect(self.found)
            QTimer.singleShot(0, self.start_catalog)
        self.results = []
        self.index = search_index(self.entries)
        self.icons = {}
        self.default_icon = QIcon(str(HERE/"atom.svg"))
        self.refresh("")
        if not switch:
            self.view.itemClicked.connect(self.activate)
        self.view.itemActivated.connect(self.activate)
        self.search.textChanged.connect(self.refresh)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self.close)
        QShortcut(QKeySequence(Qt.Key_Return), self, activated=lambda: self.activate(self.view.currentItem()))
        self.search.setFocus()

    def start_catalog(self):
        if self.isVisible():
            self.catalog.start()

    def found(self, apps):
        self.loading = False
        if isinstance(apps, str):
            self.note.setText(apps)
            return
        selected = self.view.currentRow()
        self.entries.extend(apps)
        self.index.extend(search_index(apps))
        self.refresh(self.search.text())
        if selected >= 0:
            self.view.setCurrentRow(selected)

    def closeEvent(self, event):
        if self.catalog:
            self.catalog.wait()
        event.accept()

    def eventFilter(self, source, event):
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Down, Qt.Key_Up):
            step = 1 if event.key() == Qt.Key_Down else -1
            if self.view.count():
                self.view.setCurrentRow((self.view.currentRow()+step) % self.view.count())
            return True
        return super().eventFilter(source, event)

    def refresh(self, query):
        self.view.setUpdatesEnabled(False)
        self.view.clear()
        self.results = matches(self.entries, query, self.index)
        for title, _, icon, _ in self.results:
            if icon not in self.icons:
                self.icons[icon] = QIcon.fromTheme(icon, self.default_icon)
            item = QListWidgetItem(self.icons[icon], title)
            item.setSizeHint(QSize(0, 39))
            self.view.addItem(item)
        self.view.setCurrentRow(0)
        self.view.setUpdatesEnabled(True)
        if self.switch:
            self.selection(self.view.currentRow())
        self.note.setText("↑ ↓   Выбор      Enter   Открыть      Esc   Закрыть" if self.results
                          else "Загрузка приложений…" if self.loading else "Ничего не найдено")

    def selection(self, row):
        valid = 0 <= row < len(self.results)
        hidden = valid and self.results[row][2] == "minimized"
        self.tools["focus"].setText("Вернуть" if hidden else "Открыть")
        for key, btn in self.tools.items():
            btn.setEnabled(valid and (not hidden or key in ("focus", "close")))

    def context(self, position):
        row = self.view.indexAt(position).row()
        if row >= 0:
            self.view.setCurrentRow(row)
            if self.results[row][2] != "minimized":
                self.action("more")

    def action(self, action):
        row = self.view.currentRow()
        if not 0 <= row < len(self.results):
            return
        if action == "more":
            from titlebar import menu_for
            menu_for(self, self.action)
            return
        target = self.results[row][3]
        try:
            window_actions.perform(action, number=target)
        except (OSError, ValueError) as err:
            self.note.setText(str(err))
            return
        self.close()

    def activate(self, item):
        if not item or getattr(self, "launching", False):
            return
        self.launching = True
        target = self.results[self.view.row(item)][3]
        try:
            if isinstance(target, int):
                window_actions.perform("focus", number=target)
            elif isinstance(target, tuple):
                if not QProcess.startDetached(target[0], list(target[1:])):
                    raise OSError("Не удалось запустить приложение")
            else:
                from gi.repository import GLib
                try:
                    if not target.launch([], None):
                        raise OSError("Приложение отклонило запуск")
                except GLib.Error as err:
                    raise OSError(str(err)) from err
        except (OSError, ValueError) as err:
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
