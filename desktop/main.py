"""Native Atom Control Center. Run through ../atom or the nested Sway session."""
import copy
import os
from pathlib import Path
import platform
import sys

from PyQt5.QtCore import Qt, QDir, QSize, QFileSystemWatcher, QTimer, QThread
from PyQt5.QtGui import QIcon, QPixmap, QPainter
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import (QApplication, QButtonGroup, QComboBox, QFileSystemModel,
                             QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                             QScrollArea, QSlider, QStackedWidget, QTreeView,
                             QVBoxLayout, QWidget)
import atom_profile as prefs
from scene import Playground, wallpaper

HERE = Path(__file__).resolve().parent
STYLE = (HERE / "style.qss").read_text()
NAMES = ("Окна", "Оформление", "Горячие клавиши", "Система")
SYMBOLS = (
    '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M12 4v16m0-8h9"/>',
    '<path d="M12 3a9 9 0 0 0 0 18h1a2 2 0 0 0 2-2c0-1-2-2-1-3 1-2 7 0 7-5a9 9 0 0 0-9-8Z"/><circle cx="7" cy="12" r="1"/><circle cx="11" cy="8" r="1"/><circle cx="16" cy="9" r="1"/>',
    '<rect x="2" y="5" width="20" height="14" rx="3"/><path d="M6 9h.1m3.9 0h.1m3.9 0h.1m3.9 0h.1M6 12h.1m3.9 0h.1m3.9 0h.1m3.9 0h.1M8 15h8"/>',
    '<rect x="2" y="3" width="20" height="15" rx="3"/><path d="M8 21h8m-4-3v3M5 11h3l2-4 3 7 2-4h4"/>',
)


def glyph(index, color):
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
           f'stroke="{color}" stroke-width="1.7" stroke-linecap="round">{SYMBOLS[index]}</svg>')
    pix = QPixmap(36, 36)
    pix.fill(Qt.transparent)
    pen = QPainter(pix)
    QSvgRenderer(svg.encode()).render(pen)
    pen.end()
    return QIcon(pix)


def text(value, kind="", wrap=False):
    label = QLabel(value)
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(kind)
    label.setWordWrap(wrap)
    return label


def button(name, callback, kind=""):
    b = QPushButton(name)
    b.setObjectName(kind)
    b.clicked.connect(lambda: callback())
    return b


def line(*items):
    layout = QHBoxLayout()
    layout.setSpacing(10)
    for item in items:
        if item is None:
            layout.addStretch()
        else:
            layout.addWidget(item)
    return layout


def card():
    frame = QFrame()
    frame.setObjectName("box")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 13, 16, 13)
    layout.setSpacing(10)
    return frame, layout


def style(cfg):
    QApplication.instance().setStyleSheet(STYLE.replace("ACCENT", cfg["accent"]))


class ApplyJob(QThread):
    """Bounded IPC waits cannot block the window's event loop."""
    def __init__(self, draft, base, parent):
        super().__init__(parent)
        self.draft = copy.deepcopy(draft)
        self.base = copy.deepcopy(base)
        self.error = None

    def run(self):
        try:
            prefs.save(self.draft, self.base)
        except Exception as err:
            self.error = str(err)


class Center(QWidget):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = copy.deepcopy(cfg)
        self.committed = copy.deepcopy(cfg)
        self.job = None
        self.incoming = None
        self.setObjectName("root")
        self.setWindowTitle("atom   /   Настройки")
        self.setMinimumSize(540, 380)
        self.resize(924, 636)
        frame = QHBoxLayout(self)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.setSpacing(0)
        rail = self.rail = QFrame()
        rail.setObjectName("rail")
        frame.addWidget(rail)
        nav = QVBoxLayout(rail)
        nav.setContentsMargins(12, 24, 12, 20)
        nav.setSpacing(6)
        logo = text("")
        logo.setPixmap(QIcon(str(HERE / "atom.svg")).pixmap(40, 40))
        self.word = text("atom", "brand")
        nav.addLayout(line(logo, self.word, None))
        nav.addSpacing(23)
        self.legend = text("  НАСТРОЙКИ", "caption")
        nav.addWidget(self.legend)
        nav.addSpacing(4)
        self.nav = QButtonGroup(self)
        self.stack = QStackedWidget()
        for i, name in enumerate(NAMES):
            b = button("  "+name, lambda i=i: self.select(i), "nav")
            b.setCheckable(True)
            b.setToolTip(name)
            b.setIconSize(QSize(18, 18))
            self.nav.addButton(b, i)
            nav.addWidget(b)
        nav.addStretch()
        self.version = text("  ATOM   /   0.1.0", "caption")
        nav.addWidget(self.version)
        column = QVBoxLayout()
        column.setContentsMargins(20, 20, 20, 17)
        frame.addLayout(column, 1)
        column.addWidget(self.stack, 1)
        for build in (self.windows, self.appearance, self.keys, self.system):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            content = QWidget()
            content.setObjectName("root")
            box = QVBoxLayout(content)
            box.setContentsMargins(4, 0, 9, 8)
            box.setSpacing(13)
            build(box)
            box.addStretch()
            scroll.setWidget(content)
            self.stack.addWidget(scroll)
        self.message = text("", "dim", True)
        self.undo = button("Отменить", self.discard)
        self.commit = button("Применить" if prefs.runtime() else "Сохранить", self.save, "primary")
        self.factory = button("Сбросить", lambda: self.reset(prefs.defaults()))
        self.factory.setToolTip("Вернуть начальные настройки всех разделов")
        column.addLayout(line(self.message, None, self.factory, self.undo, self.commit))
        self.reset(cfg)
        self.select(0)
        self.watcher = QFileSystemWatcher(self)
        # A profile is replaced atomically. Watch its directory, not the old inode.
        parent = prefs.profile_path().parent
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.watcher.addPath(str(parent))
        self.sync_timer = QTimer(self)
        self.sync_timer.setSingleShot(True)
        self.sync_timer.setInterval(60)
        self.sync_timer.timeout.connect(self.sync)
        self.watcher.directoryChanged.connect(lambda: self.sync_timer.start())

    def discard(self):
        if self.incoming is not None:
            self.committed = self.incoming
            self.incoming = None
        self.reset(self.committed)

    def sync(self):
        if self.job is not None:
            return
        try:
            latest = prefs.load()
        except (ValueError, OSError):
            self.message.setText("Ошибка чтения профиля")
            return
        if latest == self.committed:
            if self.incoming is not None:
                self.incoming = None
                self.update_state()
            return
        try:
            merged = prefs.merge(self.committed, self.cfg, latest)
        except ValueError:
            self.incoming = latest
            self.update_state()
            return
        self.incoming = None
        self.committed = latest
        self.reset(merged)

    def resizeEvent(self, event):
        compact = self.width() < 810
        self.rail.setFixedWidth(69 if compact else 205)
        for widget in (self.legend, self.word, self.version):
            widget.setVisible(not compact)
        for i, name in enumerate(NAMES):
            self.nav.button(i).setText("" if compact else "  "+name)
        super().resizeEvent(event)

    def select(self, index):
        self.stack.setCurrentIndex(index)
        self.nav.button(index).setChecked(True)
        for i in range(len(NAMES)):
            color = self.cfg["accent"] if i == index else "#adbec4"
            self.nav.button(i).setIcon(glyph(i, color))

    def windows(self, box):
        box.addWidget(text("Управление окнами", "h1"))
        box.addWidget(text("Попробуй разные раскладки прямо здесь. Перетаскивай окна мышью.", "dim", True))
        self.demo = Playground(self.cfg)
        self.demo.setMinimumHeight(215)
        box.addWidget(self.demo)
        self.modes = QButtonGroup(self)
        row = QHBoxLayout()
        for i, name in enumerate(prefs.MODES):
            b = button(name, lambda i=i: self.change("mode", i), "mode")
            b.setCheckable(True)
            self.modes.addButton(b, i)
            row.addWidget(b, 1)
        box.addLayout(row)
        self.description = text("", "hint", True)
        self.description.setMinimumHeight(36)
        box.addWidget(self.description)
        frame, inside = card()
        self.counter = text("", "value")
        inside.addLayout(line(text("Расстояние между окнами", "label"), None, self.counter))
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 32)
        self.slider.valueChanged.connect(lambda value: self.change("gap", value))
        inside.addWidget(self.slider)
        inside.addWidget(text("Меньше отступы — больше места для приложений в сетке.", "dim", True))
        box.addWidget(frame)

    def appearance(self, box):
        box.addWidget(text("Оформление", "h1"))
        box.addWidget(text("Акцент меняет цвет элементов Atom, рамку активного окна и панель Sway.", "dim", True))
        self.colors = []
        row = QHBoxLayout()
        for col in prefs.ACCENTS:
            b = button("", lambda col=col: self.change("accent", col), "color")
            b.setFixedSize(34, 34)
            b.setToolTip(col)
            b.setAccessibleName(col)
            row.addWidget(b)
            self.colors.append(b)
        row.addStretch()
        box.addLayout(row)
        box.addSpacing(6)
        box.addWidget(text("Обои рабочего стола", "label"))
        self.landscape = text("")
        self.landscape.setMinimumSize(0, 130)
        self.landscape.setFixedHeight(182)
        self.landscape.setScaledContents(True)
        from PyQt5.QtWidgets import QSizePolicy
        self.landscape.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        box.addWidget(self.landscape)
        self.scenes = QButtonGroup(self)
        row = QHBoxLayout()
        for i, name in enumerate(prefs.SCENES):
            b = button(name, lambda i=i: self.change("scene", i), "mode")
            b.setCheckable(True)
            self.scenes.addButton(b, i)
            row.addWidget(b)
        box.addLayout(row)

    def keys(self, box):
        box.addWidget(text("Горячие клавиши", "h1"))
        box.addWidget(text("Внутри сеанса Atom удерживай Alt и нажми выбранную клавишу. "
                           "Сочетания KDE могут иметь приоритет.", "dim", True))
        self.combos = {}
        frame, content = card()
        for action, (title, _, _) in prefs.ACTIONS.items():
            combo = QComboBox()
            combo.addItems(["Alt + " + c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"])
            combo.setAccessibleName(title)
            combo.activated[int].connect(lambda n, k=action: self.key(k, chr(65+n)))
            self.combos[action] = combo
            content.addLayout(line(text(title, "", True), None, combo))
        box.addWidget(frame)
        box.addWidget(text("Alt + 1…4   ·   Рабочие пространства       Alt + Enter   ·   Терминал", "dim", True))
        box.addWidget(text("Alt + Shift + Esc   ·   Завершить вложенный сеанс", "hint", True))

    def system(self, box):
        box.addWidget(text("Система", "h1"))
        box.addWidget(text("Atom Desktop   /   0.1.0", "hint"))
        frame, content = card()
        for title, value in (("Компьютер", platform.node()), ("Ядро Linux", platform.release()),
                             ("Архитектура", platform.machine()),
                             ("Запуск", "Сеанс Atom" if prefs.runtime() else "Обычное приложение")):
            content.addLayout(line(text(title), None, text(value, "value", True)))
        box.addWidget(frame)
        box.addWidget(text("Профиль пользователя", "label"))
        path = text(str(prefs.profile_path()), "value", True)
        path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(path)
        box.addWidget(text("Текущая версия использует Sway в отдельном окне. "
                           "Настройки не меняют раскладку рабочего стола KDE. "
                           "Чтобы попробовать управление настоящими окнами, запусти ./atom session в каталоге проекта.", "dim", True))
        box.addWidget(text("Alt + перетаскивание левой кнопкой мыши перемещает плавающие окна. "
                           "Правая кнопка меняет их размер.", "dim", True))

    def key(self, action, letter):
        keys = self.cfg["keys"]
        for other, value in keys.items():
            if other != action and value == letter:
                self.combos[action].setCurrentIndex(ord(keys[action])-65)
                self.message.setText("Занято: " + prefs.ACTIONS[other][0])
                return
        keys[action] = letter
        self.update_state()

    def change(self, name, value):
        self.cfg[name] = value
        if name == "accent":
            style(self.cfg)
            self.select(self.stack.currentIndex())
        self.update_state()

    def reset(self, cfg):
        self.cfg.update(copy.deepcopy(cfg))
        self.slider.setValue(self.cfg["gap"])
        for action, combo in self.combos.items():
            combo.setCurrentIndex(ord(self.cfg["keys"][action])-65)
        style(self.cfg)
        self.select(self.stack.currentIndex())
        self.update_state()

    def update_state(self):
        mode = self.cfg["mode"]
        self.modes.button(mode).setChecked(True)
        self.scenes.button(self.cfg["scene"]).setChecked(True)
        self.description.setText((
            "Свободный режим. Перемещай окна независимо друг от друга. Отступы сетки не используются.",
            "Тайлинг. Окна делят доступное место. В предпросмотре перетащи одно на другое, чтобы поменять их местами.",
            "Гибридный режим. Терминал и файлы занимают сетку. Окно настроек свободно перемещается поверх них.",
        )[mode])
        self.counter.setText(f"{self.cfg['gap']} px")
        self.slider.setEnabled(mode != 0)
        if self.demo.last_mode != mode:
            self.demo.content = [0, 1, 2]
            self.demo.last_mode = mode
        self.demo.update()
        if getattr(self, "scene", None) != self.cfg["scene"]:
            self.scene = self.cfg["scene"]
            self.landscape.setPixmap(QPixmap.fromImage(wallpaper(self.scene, 1440, 480)))
        for b, col in zip(self.colors, prefs.ACCENTS):
            border = "3px solid white" if self.cfg["accent"] == col else "2px solid #192327"
            b.setStyleSheet(f"background:{col}; border:{border};border-radius:16px; padding:0px;")
        dirty = self.cfg != self.committed
        if self.incoming is not None:
            self.message.setText("Конфликт правок. «Отменить» загрузит сохранённый профиль.")
            self.commit.setEnabled(False)
            self.undo.setEnabled(True)
            return
        pending = False
        if prefs.runtime():
            try:
                pending = prefs.read_profile(prefs.runtime() / "active.json") != self.committed
            except (ValueError, OSError):
                self.message.setText("Сеанс недоступен")
                self.commit.setEnabled(False)
                return
        self.undo.setEnabled(dirty)
        self.commit.setEnabled(dirty or pending)
        if pending:
            self.message.setText("В сеансе другие настройки")
        else:
            self.message.setText("Есть изменения" if dirty else ("Сеанс Atom" if prefs.runtime() else "Локальный профиль"))

    def save(self):
        if self.job or self.incoming is not None:
            return
        if prefs.runtime():
            self.job = ApplyJob(self.cfg, self.committed, self)
            self.job.finished.connect(self.finish_apply)
            self.setEnabled(False)
            self.message.setText("Применение…")
            self.job.start()
            return
        try:
            prefs.save(self.cfg, self.committed)
        except (ValueError, OSError) as err:
            self.sync()
            QMessageBox.warning(self, "Не удалось сохранить", str(err))
            return
        self.committed = copy.deepcopy(self.cfg)
        self.update_state()
        self.message.setText("Сохранено для Atom")

    def finish_apply(self):
        job = self.job
        self.job = None
        job.deleteLater()
        self.setEnabled(True)
        if job.error is not None:
            self.sync()
            QMessageBox.warning(self, "Не удалось применить", job.error)
            return
        self.committed = job.draft
        self.update_state()
        self.message.setText("Применено")
        self.sync()

    def closeEvent(self, event):
        if self.job is not None:
            event.ignore()
            return
        if self.cfg != self.committed:
            answer = QMessageBox.question(self, "Atom", "Закрыть без сохранения изменений?",
                                          QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                event.ignore()
                return
        event.accept()


class Files(QWidget):
    """Read-only navigator, with no shell or file execution."""
    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("atom   /   Файлы")
        self.resize(700, 460)
        layout = QVBoxLayout(self)
        self.path = text("", "hint", True)
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addLayout(line(button("↑", lambda: self.go(self.current.parent)),
                              button("Домой", lambda: self.go(Path.home())), self.path, None))
        self.model = QFileSystemModel(self)
        self.model.setReadOnly(True)
        self.model.setFilter(QDir.AllEntries | QDir.NoDotAndDotDot)
        view = self.view = QTreeView()
        view.setModel(self.model)
        view.setRootIsDecorated(False)
        view.setItemsExpandable(False)
        view.setColumnWidth(0, 285)
        view.setSortingEnabled(True)
        view.sortByColumn(0, Qt.AscendingOrder)
        view.doubleClicked.connect(self.enter)
        layout.addWidget(view)
        self.note = text("Только просмотр   ·   Открой папку двойным нажатием", "dim")
        layout.addWidget(self.note)
        self.go(Path.home())

    def enter(self, index):
        path = Path(self.model.filePath(index))
        if path.is_dir():
            self.go(path)
        else:
            self.note.setText(f"{path.name}    ·    {self.model.size(index)} байт")

    def go(self, path):
        if not os.access(path, os.R_OK | os.X_OK):
            self.note.setText("Нет доступа к этой папке")
            return
        self.current = path
        self.path.setText(str(path))
        self.view.setRootIndex(self.model.setRootPath(str(path)))
        self.note.setText("Только просмотр   ·   Открой папку двойным нажатием")


def main(argv):
    action = argv[0] if argv else "settings"
    if action not in ("prepare", "settings", "files"):
        return 2
    try:
        cfg = prefs.load()
        app = QApplication(["atom-" + action])
        app.setStyle("Fusion")
        app.setDesktopFileName("atom-" + action)
        app.setApplicationName("atom-" + action)
        app.setWindowIcon(QIcon(str(HERE / "atom.svg")))
        if action == "prepare":
            runtime = prefs.runtime()
            if runtime is None:
                raise ValueError("Нет каталога сеанса")
            for n in range(len(prefs.SCENES)):
                if not wallpaper(n, 1920, 1080).save(str(runtime / f"scene{n}.png")):
                    raise OSError("Не удалось сохранить обои")
            prefs.prepare(cfg, runtime)
            return 0
        style(cfg)
        window = Files() if action == "files" else Center(cfg)
        window.show()
        return app.exec_()
    except (OSError, ValueError) as err:
        print(f"Atom: {err}", file=sys.stderr)
        return 1
