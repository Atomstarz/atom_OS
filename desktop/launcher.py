"""Keyboard-first launcher, window list and explicit session exit."""
from pathlib import Path
from typing import NamedTuple
import os
import shutil
import subprocess

from PyQt5.QtCore import Qt, QEvent, QProcess, QSize, QThread, QTimer, QMimeData, pyqtSignal
from PyQt5.QtGui import QIcon, QKeySequence, QDrag
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QComboBox, QLineEdit, QListWidget, QListWidgetItem, QShortcut, QGridLayout, QSizePolicy,
                             QStyledItemDelegate, QStyleOptionViewItem)
import atom_profile as prefs
import sway_ipc
import terminal
import window_actions
from identity import Mark, icon as glyph

HERE = Path(__file__).resolve().parent
BUILTINS = (
    ("Терминал", "terminal shell foot bash sudo консоль", "terminal", ("foot",)),
    ("Файлы", "files папки", "folder", ("atom-ui", "files")),
    ("Настройки", "settings клавиши оформление", "settings", ("atom-ui", "settings")),
    ("Профили", "profiles режимы автозапуск импорт экспорт",
     "profiles", ("atom-ui", "profiles")),
    ("Менеджер приложений", "apps packages apt программы магазин пакеты установить удалить обновления",
     "packages", ("atom-ui", "apps")),
    ("Монитор системы", "monitor процессы память cpu", "monitor", ("atom-ui", "monitor")),
    ("Рабочие столы и управление", "setup настроить управление", "desks", ("atom-ui", "setup")),
    ("Окна", "windows переключить столы", "window", ("atom-ui", "windows")),
    ("Звук", "audio volume микрофон", "sound", ("pavucontrol",)),
    ("Сеть и Wi-Fi", "network интернет", "network", ("foot", "nmtui")),
    ("Центр управления", "controls громкость звук микрофон яркость wi-fi сеть bluetooth уведомления",
     "controls", ("atom-ui", "controls")),
    ("Последнее уведомление", "mako история", "notice", ("makoctl", "restore")),
    ("Заблокировать экран", "lock", "lock", ("swaylock", "-c", "10191d")),
    ("Выход из Atom", "logout", "exit", ("atom-ui", "logout")),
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


class ProfileTarget(NamedTuple):
    binary: str
    action: str
    ident: str


def profile_results():
    # Keep names as display data. Only built-in keys and local UUIDs reach argv.
    import presets
    try:
        saved, _ = presets.library()
    except OSError:
        saved = {}
    names = {"developer": "Developer", "gaming": "Gaming", "daily": "Daily"}
    names.update((key, preset.name) for key, preset in saved.items())
    aliases = {"gaming": "игры игровой", "developer": "код разработка", "daily": "повседневный"}
    for key, name in names.items():
        yield ("Профиль  ·  " + name, "профили profiles " + aliases.get(key, ""), "profiles",
               ProfileTarget(str(HERE/"atom-ui"), "profiles", key))


class Catalog(QThread):
    ready = pyqtSignal(object)

    def run(self):
        try:
            self.ready.emit([*installed(), *profile_results()])
        except (ImportError, OSError, RuntimeError) as err:
            self.ready.emit(str(err))


def windows(tree, include_hidden=False, cfg=None):
    for node, workspace, _ in window_actions.leaves(tree):
        app = node.get("app_id") or ""
        if app in window_actions.POPUPS:
            continue
        minimized = window_actions.hidden(workspace)
        if minimized and not include_hidden:
            continue
        label = "Свёрнуто" if minimized else workspace.get("name") or ""
        if not minimized and cfg and type(workspace.get("num")) is int and workspace["num"] > 0:
            label = prefs.desk_name(cfg, workspace["num"])
        if not minimized and node.get("sticky"):
            label = "Все столы"
        title = node.get("name") or app or "Окно"
        yield f"{label}   /   {title}", app, "minimized" if minimized else "window", node["id"]


def search_index(entries):
    return [(entry[0]+" "+entry[1]).casefold() for entry in entries]


def matches(entries, query, index=None):
    if index is None:
        index = search_index(entries)
    tokens = query.casefold().split()
    return [item for item, text in zip(entries, index) if all(token in text for token in tokens)]


class ResultDelegate(QStyledItemDelegate):
    """Use the current palette even when a profile changes with the menu open."""
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        symbol = index.data(Qt.UserRole + 1)
        if symbol:
            color = self.parent().palette().highlightedText().color()
            option.icon = glyph(symbol, color.name())
            option.features |= QStyleOptionViewItem.HasDecoration


class WindowList(QListWidget):
    """Offer container IDs only inside this switcher. Never accept external drops."""
    mime = "application/x-atom-window-id"

    def startDrag(self, supported):
        item = self.currentItem()
        if not item or item.data(Qt.UserRole) is None:
            return
        data = QMimeData()
        data.setData(self.mime, str(item.data(Qt.UserRole)).encode())
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(self.viewport().grab(self.visualItemRect(item)))
        drag.exec_(Qt.MoveAction)


class DeskButton(QPushButton):
    moved = pyqtSignal(int)

    def __init__(self, number, name, count, current, view):
        super().__init__()
        self.view = view
        self.setObjectName("desk")
        self.setProperty("current", current)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(48)
        self.caption = f"{number}  {name}" if name else f"Стол {number}"
        self.count = f"  ·  {count}"
        self.setAcceptDrops(True)
        self.setAccessibleName(self.caption + f", открыто окон {count}")
        self.setToolTip(f"{self.caption} · окон {count}\nЩелчок — перейти. Перетащи сюда окно, чтобы перенести его.")
        self.setFixedHeight(39)

    def resizeEvent(self, event):
        available = self.width() - self.fontMetrics().horizontalAdvance(self.count) - 18
        label = self.fontMetrics().elidedText(self.caption, Qt.ElideRight, max(1, available))
        self.setText((label+self.count).replace("&", "&&"))
        super().resizeEvent(event)

    def accepts(self, event):
        item = self.view.currentItem()
        return (event.source() is self.view and item is not None and item.data(Qt.UserRole) is not None
                and bytes(event.mimeData().data(self.view.mime)) == str(item.data(Qt.UserRole)).encode())

    def dragEnterEvent(self, event):
        if self.accepts(event):
            self.setDown(True)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self.setDown(False)
        event.accept()

    def dropEvent(self, event):
        self.setDown(False)
        if self.accepts(event):
            event.acceptProposedAction()
            self.moved.emit(self.view.currentItem().data(Qt.UserRole))


class Launcher(QWidget):
    def __init__(self, switch=False, cfg=None):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("atom   /   " + ("Окна" if switch else "Приложения"))
        self.resize(550, 467)
        self.setMinimumSize(360, 240)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 17, 20, 16)
        layout.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(Mark())
        logo = QLabel("atom")
        logo.setObjectName("brand")
        top.addWidget(logo)
        top.addStretch()
        desc = QLabel("ОКНА" if switch else "ПРИЛОЖЕНИЯ")
        desc.setObjectName("caption")
        top.addWidget(desc)
        layout.addLayout(top)
        self.switch = switch
        self.view = WindowList() if switch else QListWidget()
        if switch:
            if not prefs.runtime():
                raise ValueError("Список окон доступен внутри Atom.")
            with sway_ipc.session(prefs.runtime()) as wm:
                tree = wm.request(sway_ipc.GET_TREE)
            cfg = cfg or prefs.load()
            self.entries = list(windows(tree, include_hidden=True, cfg=cfg))
            self.workspace_controls(layout, top, tree, cfg)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("Найти окно…" if switch else "Найти программу или действие…")
        self.search.installEventFilter(self)
        layout.addWidget(self.search)
        self.view.setObjectName("launcherResults")
        self.view.setItemDelegate(ResultDelegate(self.view))
        self.view.setIconSize(QSize(21, 21))
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setUniformItemSizes(True)
        self.view.setTextElideMode(Qt.ElideRight)
        layout.addWidget(self.view)
        if switch:
            self.view.setDragEnabled(True)
            self.resize(674, 525 + (cfg["desks"]-1)//4*42)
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
        if not switch:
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

    def workspace_controls(self, layout, top, tree, cfg):
        current = None
        counts = {}
        for node, space, _ in window_actions.leaves(tree):
            n = space.get("num")
            if node.get("focused"):
                current = n
            if node.get("app_id") not in window_actions.POPUPS and not node.get("sticky"):
                counts[n] = counts.get(n, 0) + 1
        for title, action in (("Назад", "back"), ("Показать стол / вернуть", "desktop")):
            control = QPushButton(title)
            control.setToolTip("Перейти на предыдущий рабочий стол" if action == "back" else
                               "Свернуть окна этого стола или вернуть свёрнутую группу")
            control.clicked.connect(lambda _, cmd=action: self.navigate(cmd))
            top.addWidget(control)
        self.desks = {}
        grid = QGridLayout()
        grid.setSpacing(6)
        total = cfg["desks"]
        columns = total if total <= 4 else (3 if total in (5, 6, 9) else 4)
        for i in range(total):
            n = i+1
            button = DeskButton(n, cfg["names"][str(n)].strip(), counts.get(n, 0), n == current, self.view)
            button.clicked.connect(lambda _, dest=n: self.navigate("go", dest))
            button.moved.connect(lambda ident, dest=n: self.navigate(f"workspace-{dest}", ident))
            self.desks[n] = button
            grid.addWidget(button, i//columns, i%columns)
            QShortcut(QKeySequence(f"Ctrl+{n}"), self, activated=button.click)
            QShortcut(QKeySequence(f"Ctrl+Shift+{n}"), self, activated=lambda dest=n: self.move_selected(dest))
        layout.addLayout(grid)

    def move_selected(self, dest):
        item = self.view.currentItem()
        if item and item.data(Qt.UserRole) is not None:
            self.navigate(f"workspace-{dest}", item.data(Qt.UserRole))

    def navigate(self, action, number=None):
        try:
            window_actions.perform(action, number=number)
        except (OSError, ValueError) as err:
            self.note.setText(str(err))
            return
        self.close()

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
        if not self.switch and not query.strip():
            # The normal application list has a single Profiles entry.
            self.results = [row for row in self.results if not isinstance(row[3], ProfileTarget)]
        for title, _, icon, target in self.results:
            if self.switch or isinstance(target, tuple):
                item = QListWidgetItem(title)
                item.setData(Qt.UserRole + 1, icon)
            else:
                # A GIO app can have the same icon name as a built-in action.
                if icon not in self.icons:
                    self.icons[icon] = QIcon.fromTheme(icon, self.default_icon)
                item = QListWidgetItem(self.icons[icon], title)
            if self.switch and icon != "minimized":
                item.setData(Qt.UserRole, target)
            item.setSizeHint(QSize(0, 39))
            self.view.addItem(item)
        self.view.setCurrentRow(0)
        self.view.setUpdatesEnabled(True)
        if self.switch:
            self.selection(self.view.currentRow())
        if self.results:
            self.note.setText("Перетащи окно на стол    ·    Ctrl + цифра   Перейти    ·    Enter   Открыть"
                              if self.switch else "↑ ↓   Выбор      Enter   Открыть      Esc   Закрыть")
        else:
            self.note.setText("Загрузка приложений…" if self.loading else "Ничего не найдено")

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
        self.navigate(action, self.results[row][3])

    def activate(self, item):
        if not item or getattr(self, "launching", False):
            return
        self.launching = True
        target = self.results[self.view.row(item)][3]
        try:
            if isinstance(target, int):
                window_actions.perform("focus", number=target)
            elif isinstance(target, tuple):
                if target[0] == "foot":
                    target = ("foot", *terminal.session_options(), *target[1:])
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
        self.note = QLabel("Файлы сеанса Live исчезнут. Записи на другие диски сохранятся."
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
