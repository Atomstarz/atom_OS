"""Native Atom Control Center. Run through ../atom or the nested Sway session."""
import copy
import os
from pathlib import Path
import platform
import sys

from PyQt5.QtCore import Qt, QSize, QFileSystemWatcher, QTimer, QThread, QProcess, QTranslator, QLibraryInfo
from PyQt5.QtGui import QIcon, QPixmap, QPainter
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import (QApplication, QButtonGroup, QComboBox, QCheckBox, QGridLayout, QLineEdit,
                             QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                             QScrollArea, QSlider, QStackedWidget,
                             QVBoxLayout, QWidget)
import atom_profile as prefs
import packages
import shortcuts
import themes
import terminal
import terminal_ui
import theme_ui
from identity import Mark

HERE = Path(__file__).resolve().parent
STYLE = (HERE / "style.qss").read_text()
NAMES = ("Окна", "Оформление", "Горячие клавиши", "Система", "Рабочие столы")
SETUP = NAMES.index("Рабочие столы")
SYMBOLS = (
    '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M12 4v16m0-8h9"/>',
    '<path d="M12 3a9 9 0 0 0 0 18h1a2 2 0 0 0 2-2c0-1-2-2-1-3 1-2 7 0 7-5a9 9 0 0 0-9-8Z"/><circle cx="7" cy="12" r="1"/><circle cx="11" cy="8" r="1"/><circle cx="16" cy="9" r="1"/>',
    '<rect x="2" y="5" width="20" height="14" rx="3"/><path d="M6 9h.1m3.9 0h.1m3.9 0h.1m3.9 0h.1M6 12h.1m3.9 0h.1m3.9 0h.1m3.9 0h.1M8 15h8"/>',
    '<rect x="2" y="3" width="20" height="15" rx="3"/><path d="M8 21h8m-4-3v3M5 11h3l2-4 3 7 2-4h4"/>',
    '<rect x="3" y="4" width="8" height="7" rx="1"/><rect x="14" y="4" width="7" height="7" rx="1"/><rect x="3" y="14" width="8" height="6" rx="1"/><rect x="14" y="14" width="7" height="6" rx="1"/>',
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
    theme_ui.apply(cfg, STYLE)


def follow_style(app, directory, cfg):
    """Track only atomic replacements of the live profile, including trial rollback."""
    path = directory / "active.json"
    watcher = QFileSystemWatcher(app)
    current = (cfg["theme"], cfg["accent"])

    def refresh():
        nonlocal current
        if str(path) not in watcher.files():
            watcher.addPath(str(path))
        try:
            active = prefs.read_profile(path)
        except (OSError, ValueError):
            return
        colors = (active["theme"], active["accent"])
        if colors != current:
            style(active)
            current = colors

    watcher.fileChanged.connect(refresh)
    refresh()
    return watcher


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
    def __init__(self, cfg, setup=False):
        super().__init__()
        self.first = setup and not prefs.profile_path().exists() and not prefs.temporary_profile()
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
        logo = Mark()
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
        self.version = text("  ATOM   /   0.15.0", "caption")
        nav.addWidget(self.version)
        column = QVBoxLayout()
        column.setContentsMargins(20, 20, 20, 17)
        frame.addLayout(column, 1)
        if prefs.temporary_profile():
            column.addWidget(text("Временный профиль · Настройки сбросятся при выходе. "
                                  "Основной профиль не изменён. Файлы сохраняются как обычно.", "hint", True))
        column.addWidget(self.stack, 1)
        for build in (self.windows, self.appearance, self.keys, self.system, self.desktops):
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
        self.select(SETUP if setup else 0)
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
        theme = themes.get(self.cfg["theme"])
        active = theme.accent if theme else self.cfg["accent"]
        inactive = theme.dim if theme else "#adbec4"
        for i in range(len(NAMES)):
            self.nav.button(i).setIcon(glyph(i, active if i == index else inactive))

    def windows(self, box):
        box.addWidget(text("Управление окнами", "h1"))
        box.addWidget(text("Тяни окно за заголовок. В меню ⋯ можно выбрать половину экрана. "
                           "Свёрнутые окна найдёшь в «Окнах» на панели.", "dim", True))
        if prefs.runtime():
            box.addLayout(line(
                button("Приложения   Alt + Space", lambda: self.start_tool("launcher")),
                button("Файлы", lambda: self.start_tool("files")),
                button("Терминал", lambda: self.start_tool("foot")),
                None,
            ))
            if Path("/etc/atom-live").exists():
                box.addWidget(text(packages.live_hint(), "hint", True))
        from scene import Playground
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

    def start_tool(self, name):
        exe, args = ("foot", terminal.session_options()) if name == "foot" else (str(HERE/"atom-ui"), [name])
        if not QProcess.startDetached(exe, args):
            self.message.setText("Ошибка запуска · " + name)

    def preview_terminal(self):
        if not QProcess.startDetached("foot", terminal.options(self.cfg)):
            self.message.setText("Не удалось открыть терминал foot.")

    def theme_picker(self, box):
        frame, inside = card()
        inside.addWidget(text("Палитра · Atom и 12 сочетаний Сандзо Вады", "label", True))
        picker = theme_ui.Picker()
        picker.changed.connect(lambda key: self.change("theme", key))
        inside.addWidget(picker)
        inside.addWidget(text("Для палитр Вады выбери «День» или «Ночь». Сначала цвет меняется только здесь. "
                              "Изменятся окна Atom, панель, рамки, обои и новые терминалы без личного foot.ini. "
                              "Классика вернёт твои обои и акцент.", "dim", True))
        box.addWidget(frame)
        return picker

    def appearance(self, box):
        box.addLayout(line(text("Оформление", "h1"), None,
                           button("Настроить панель", self.edit_panel)))
        self.theme_picker_main = self.theme_picker(box)
        self.classic = QWidget()
        classic = QVBoxLayout(self.classic)
        classic.setContentsMargins(0, 0, 0, 0)
        classic.addWidget(text("Акцент меняет цвет элементов Atom, рамку активного окна и панель Sway.", "dim", True))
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
        classic.addLayout(row)
        box.addWidget(self.classic)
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

    def edit_panel(self):
        from panel import edit
        result = edit(self, self.cfg)
        if result is not None:
            self.change("panel", result)

    def desktops(self, box):
        box.addWidget(text("Настрой Atom под себя" if self.first else "Рабочие столы", "h1"))
        if Path("/etc/atom-live").exists():
            box.addWidget(text(packages.live_hint(), "hint", True))
        box.addWidget(text("Всё можно изменить позже. Настройки относятся только к твоему профилю Atom.", "dim", True))
        self.theme_picker_setup = self.theme_picker(box) if self.first else None
        frame, content = card()
        self.layout_mode = QComboBox()
        self.layout_mode.setAccessibleName("Размещение окон")
        self.layout_mode.addItems(prefs.MODES)
        self.layout_mode.activated[int].connect(lambda n: self.change("mode", n))
        self.desk_count = QComboBox()
        self.desk_count.setAccessibleName("Количество рабочих столов")
        self.desk_count.addItems([str(i) for i in range(1, prefs.MAX_DESKS+1)])
        self.desk_count.activated[int].connect(lambda i: self.change("desks", i+1))
        content.addLayout(line(text("Окна", "label"), self.layout_mode, None, text("Столы", "label"), self.desk_count))
        self.layout_note = text("", "dim", True)
        content.addWidget(self.layout_note)
        grid = QGridLayout()
        self.names = {}
        for i in range(prefs.MAX_DESKS):
            key = str(i+1)
            edit = QLineEdit()
            edit.setObjectName("deskName")
            edit.setMaxLength(24)
            edit.setPlaceholderText("Стол " + key)
            edit.setAccessibleName("Название стола " + key)
            edit.textEdited.connect(lambda value, k=key: self.rename_desk(k, value))
            grid.addWidget(edit, i//3, i%3)
            self.names[key] = edit
        content.addLayout(grid)
        content.addWidget(text("Впиши названия, например «Код» или «Игры». В меню «Окна» "
                               "перетаскивай окна на кнопки столов. Уменьшение числа столов не закрывает приложения.", "dim", True))
        box.addWidget(frame)
        frame, content = card()
        self.drag = QComboBox()
        self.drag.addItems(["Alt", "Super"])
        self.drag.setAccessibleName("Клавиша для перетаскивания")
        self.drag.activated[str].connect(lambda name: self.change("drag", name))
        content.addLayout(line(text("Клавиша для мыши", "label"), None, self.drag))
        content.addWidget(text("Удерживай её и тяни плавающее окно. Левая кнопка перемещает, правая меняет размер.", "dim", True))
        self.hover = QCheckBox("Активировать окно при наведении мыши")
        self.hover.clicked.connect(lambda on: self.change("hover", on))
        content.addWidget(self.hover)
        self.fixed = QCheckBox("Стандартные сочетания для окон и столов")
        self.fixed.clicked.connect(lambda on: self.change("fixed", on))
        content.addWidget(self.fixed)
        content.addWidget(text("Alt + Tab, Alt + F4, F9–F11 с Alt, цифры с Alt и стрелки с Super. "
                               "В окне KDE часть сочетаний может перехватывать Plasma.", "dim", True))
        self.letters = QCheckBox("Включить буквенные сочетания")
        self.letters.clicked.connect(lambda on: self.change("letters", on))
        content.addWidget(self.letters)
        content.addLayout(line(button("Только мышь", self.mouse_only),
                               button("Дополнить клавиши", self.extend_keys),
                               button("Настроить", lambda: self.select(2)), None))
        self.input_note = text("", "hint", True)
        content.addWidget(self.input_note)
        content.addWidget(text("Для доступа к приложениям, терминалу и выходу всегда остаются "
                               "Alt + Space, Alt + Enter и Alt + Shift + Esc.", "dim", True))
        box.addWidget(frame)
        self.start_center = QCheckBox("Открывать настройки при входе в Atom")
        self.start_center.clicked.connect(lambda on: self.change("welcome", on))
        box.addWidget(self.start_center)

    def rename_desk(self, key, value):
        if value and not value.isprintable():
            self.names[key].setText(self.cfg["names"][key])
            self.message.setText("Убери управляющие символы из названия")
            return
        self.cfg["names"][key] = value
        self.update_state()

    def mouse_only(self):
        self.reset(dict(self.cfg, fixed=False, letters=False))

    def extend_keys(self):
        keys = prefs.binding_preset(self.cfg["keys"], "Ctrl+Alt")
        self.reset(dict(self.cfg, letters=True, keys=keys))
        self.select(2)

    def keys(self, box):
        box.addWidget(text("Горячие клавиши", "h1"))
        box.addWidget(text("Выбери модификатор и букву для каждого действия. "
                           "Сочетания работают в обеих раскладках. Во вложенном окне KDE может перехватить клавиши.",
                           "dim", True))
        self.enable_letters = QCheckBox("Включить буквенные сочетания")
        self.enable_letters.clicked.connect(lambda on: self.change("letters", on))
        box.addWidget(self.enable_letters)
        self.combos = {}
        self.modifiers = {}
        frame, content = card()
        content.addLayout(line(text("Основные действия", "label"), None,
                               button("Вернуть стандартные", self.default_keys)))
        for action, (title, _, _) in prefs.BINDINGS.items():
            if action == "windows":
                box.addWidget(frame)
                frame, content = card()
                content.addLayout(line(text("Окна и столы", "label"), None, button("Дополнить", self.extend_keys)))
                content.addWidget(text("«Дополнить» назначает свободные сочетания Ctrl + Alt с буквами. "
                                       "Твои назначения сохранятся. Нажми «Отменить», чтобы вернуть прошлые настройки.", "dim", True))
            mods, combo = shortcuts.controls(action, self.read_key)
            self.combos[action] = combo
            self.modifiers[action] = mods
            content.addLayout(line(text(title, "", True), None, mods, combo))
        box.addWidget(frame)
        box.addWidget(text("Стандартные сочетания можно отключить в разделе «Рабочие столы».", "label", True))
        box.addWidget(text("Alt + F9   ·   Свернуть       Alt + Shift + F9   ·   Вернуть       Alt + F10   ·   Развернуть", "dim", True))
        box.addWidget(text("Alt + F11   ·   Полный экран       Alt + F4   ·   Закрыть. Внутри KDE используй × на панели Atom.", "dim", True))
        box.addWidget(text("Ctrl + Super + стрелки   ·   Размер       Добавь Shift к ← или →, чтобы занять половину экрана.", "dim", True))
        box.addWidget(text("Alt + цифра   ·   Рабочий стол       Alt + Enter   ·   Терминал", "dim", True))
        box.addWidget(text("Super + стрелки   ·   Выбрать окно       Super + Shift + стрелки   ·   Передвинуть", "dim", True))
        box.addWidget(text("Alt + Space   ·   Приложения       Alt + Tab   ·   Окна       Alt + Shift + Esc   ·   Выход", "hint", True))

    def system(self, box):
        box.addLayout(line(text("Система", "h1"), None,
                           button("Профили", lambda: self.start_tool("profiles"))))
        box.addWidget(text("Atom Desktop   /   0.15.0", "hint"))
        frame, content = card()
        for title, value in (("Компьютер", platform.node()), ("Ядро Linux", platform.release()),
                             ("Архитектура", platform.machine()),
                             ("Запуск", {"login": "Рабочий стол Atom", "nested": "Вложенный сеанс"}.get(os.getenv("ATOM_KIND"), "Обычное приложение"))):
            content.addLayout(line(text(title), None, text(value, "value", True)))
        box.addWidget(frame)
        frame, content = card()
        content.addLayout(line(text("Терминал", "label"), None,
                               button("Открыть для пробы", self.preview_terminal)))
        info = text(terminal.help_text(), "dim", True)
        info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        content.addWidget(info)
        self.terminal = terminal_ui.Options(self.cfg["terminal"])
        self.terminal.changed.connect(lambda value: self.change("terminal", value))
        content.addWidget(self.terminal)
        box.addWidget(frame)
        frame, content = card()
        self.power = QComboBox()
        self.power.setAccessibleName("Частота обновления показателей")
        self.power.addItems(["Авто", "Обычная", "Экономия"])
        self.power.activated[int].connect(lambda n: self.change("power", n))
        content.addLayout(line(text("Обновление показателей", "label", True), None, self.power))
        content.addWidget(text("Обычно панель обновляется каждые 2 с, монитор — каждые 3 с. "
                               "В экономии оба обновляются раз в 8 с. Авто включает экономию при разряде батареи.", "dim", True))
        self.pause_monitor = QCheckBox("Ставить монитор системы на паузу в фоне")
        self.pause_monitor.clicked.connect(lambda on: self.change("pause_monitor", on))
        content.addWidget(self.pause_monitor)
        content.addWidget(text("Когда другое окно активно, монитор перестаёт опрашивать процессы. "
                               "После возврата он продолжит сбор данных.", "dim", True))
        self.welcome = QCheckBox("Открывать настройки при входе в Atom")
        self.welcome.clicked.connect(lambda on: self.change("welcome", on))
        content.addWidget(self.welcome)
        content.addWidget(text("Сними галочку, чтобы запускать рабочий стол без дополнительного окна. "
                               "Настройки всегда доступны по щелчку на часы.", "dim", True))
        box.addWidget(frame)
        box.addLayout(line(
            button("Центр управления", lambda: self.start_tool("controls")),
            button("Менеджер приложений", lambda: self.start_tool("apps"))))
        box.addLayout(line(
            button("Монитор системы", lambda: self.start_tool("monitor")),
            button("Диагностика", self.diagnose), None))
        self.report = text("", "dim", True)
        self.report.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.report.hide()
        box.addWidget(self.report)
        box.addWidget(text("Профиль пользователя", "label"))
        path = text(str(prefs.profile_path()), "value", True)
        path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(path)
        box.addWidget(text("Alt + Space открывает меню приложений внутри Atom. "
                           "Выбирай окно на панели «Окна». Настройки Atom не меняют раскладку KDE.", "dim", True))
        box.addWidget(text("Клавиша для перемещения окон выбирается в разделе «Рабочие столы». "
                           "Правая кнопка меняет их размер.", "dim", True))

    def diagnose(self):
        if getattr(self, "doctor", None) and self.doctor.state() != QProcess.NotRunning:
            return
        self.report.show()
        self.report.setText("Проверка…")
        self.doctor = QProcess(self)
        self.doctor.setProcessChannelMode(QProcess.MergedChannels)
        self.doctor.finished.connect(self.diagnosed)
        self.doctor.start(sys.executable, [str(HERE/"maintenance.py"), "doctor"])

    def diagnosed(self):
        self.report.setText(bytes(self.doctor.readAllStandardOutput()).decode(errors="replace").strip())
        self.doctor.deleteLater()
        self.doctor = None

    def default_keys(self):
        self.reset(dict(self.cfg, fixed=True, letters=True, keys=prefs.defaults()["keys"]))

    def show_key(self, action):
        shortcuts.display(self.cfg["keys"], action, self.modifiers[action], self.combos[action])

    def read_key(self, action):
        self.key(action, shortcuts.binding(self.cfg["keys"], action, self.modifiers[action], self.combos[action]))

    def key(self, action, binding):
        draft = dict(self.cfg["keys"])
        draft[action] = binding
        try:
            prefs.validate_shortcuts(draft)
        except ValueError as err:
            self.show_key(action)
            self.message.setText(str(err))
            return
        self.cfg["keys"] = draft
        self.show_key(action)
        self.update_state()

    def change(self, name, value):
        self.cfg[name] = value
        if name in ("accent", "theme"):
            style(self.cfg)
            self.select(self.stack.currentIndex())
        self.update_state()

    def reset(self, cfg):
        self.cfg.update(copy.deepcopy(cfg))
        self.slider.setValue(self.cfg["gap"])
        for key, edit in self.names.items():
            edit.setText(self.cfg["names"][key])
        for action in self.combos:
            self.show_key(action)
        style(self.cfg)
        self.select(self.stack.currentIndex())
        self.update_state()

    def update_state(self):
        mode = self.cfg["mode"]
        self.layout_mode.setCurrentIndex(mode)
        self.desk_count.setCurrentIndex(self.cfg["desks"]-1)
        for key, edit in self.names.items():
            edit.setVisible(int(key) <= self.cfg["desks"])
        self.drag.setCurrentText(self.cfg["drag"])
        self.hover.setChecked(self.cfg["hover"])
        self.fixed.setChecked(self.cfg["fixed"])
        self.letters.setChecked(self.cfg["letters"])
        self.enable_letters.setChecked(self.cfg["letters"])
        self.start_center.setChecked(self.cfg["welcome"])
        count = sum(key != "Off" for key in self.cfg["keys"].values())
        self.input_note.setText(f"Назначено {count} из {len(prefs.BINDINGS)} буквенных сочетаний. "
                                + ("Мышь работает в любом режиме." if self.cfg["letters"] else
                                   "Сочетания отключены, назначения сохранены."))
        self.power.setCurrentIndex(self.cfg["power"])
        self.terminal.reset(self.cfg["terminal"])
        self.pause_monitor.setChecked(self.cfg["pause_monitor"])
        self.welcome.setChecked(self.cfg["welcome"])
        self.modes.button(mode).setChecked(True)
        self.scenes.button(self.cfg["scene"]).setChecked(True)
        self.description.setText((
            "Свободный режим. Перемещай окна независимо друг от друга. Отступы сетки не используются.",
            "Тайлинг. Окна делят доступное место. В предпросмотре перетащи одно на другое, чтобы поменять их местами.",
            "Гибридный режим. Терминал и файлы занимают сетку. Окно настроек свободно перемещается поверх них.",
        )[mode])
        self.layout_note.setText(("Окна можно свободно двигать и накладывать друг на друга.",
                                  "Окна автоматически делят экран без перекрытий.",
                                  "Настройки свободно перемещаются поверх сетки остальных окон.")[mode])
        self.counter.setText(f"{self.cfg['gap']} px")
        self.slider.setEnabled(mode != 0)
        if self.demo.last_mode != mode:
            self.demo.reset_windows()
            self.demo.last_mode = mode
        self.demo.update()
        key = self.cfg["theme"]
        self.theme_picker_main.set_theme(key)
        if self.theme_picker_setup is not None:
            self.theme_picker_setup.set_theme(key)
        self.classic.setVisible(key == themes.CLASSIC)
        for b in self.scenes.buttons():
            b.setVisible(key == themes.CLASSIC)
        if getattr(self, "scene", None) != themes.scene(self.cfg):
            self.scene = themes.scene(self.cfg)
            from wallpaper import wallpaper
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
        self.commit.setEnabled(dirty or pending or self.first)
        if pending:
            self.message.setText("В сеансе другие настройки")
        elif self.first:
            self.message.setText("Нажми «Применить», чтобы сохранить свой выбор." if prefs.runtime() else "Сохрани свой выбор для первого входа.")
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
        self.first = False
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
        self.first = False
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


def main(argv):
    action = argv[0] if argv else "settings"
    setup = action == "setup"
    if setup:
        action = "settings"
    if action not in ("settings", "profiles", "controls", "apps", "files", "launcher", "windows", "logout", "monitor"):
        return 2
    try:
        cfg = prefs.load()
        app = QApplication(["atom-" + action])
        app.setStyle("Fusion")
        if not QIcon.themeName():
            QIcon.setThemeName("Adwaita")
        qt_ru = QTranslator(app)
        if qt_ru.load("qtbase_ru", QLibraryInfo.location(QLibraryInfo.TranslationsPath)):
            app.installTranslator(qt_ru)
        app.setDesktopFileName("atom-" + action)
        app.setApplicationName("atom-" + action)
        app.setWindowIcon(QIcon(str(HERE / "atom.svg")))
        style(cfg)
        if prefs.runtime() and action != "settings":
            app.theme_watch = follow_style(app, prefs.runtime(), cfg)
        if action in ("launcher", "windows", "logout"):
            from launcher import Launcher, ExitDialog
            window = ExitDialog() if action == "logout" else Launcher(action == "windows", cfg)
        elif action == "controls":
            from controls import Controls
            window = Controls()
        elif action == "profiles":
            from profiles import Profiles
            window = Profiles(argv[1] if len(argv) == 2 else None)
        elif action == "apps":
            from apps import Apps
            window = Apps()
        elif action == "monitor":
            from monitor import Monitor
            window = Monitor()
        elif action == "files":
            from files import Files
            window = Files()
        else:
            first = prefs.runtime() and not prefs.profile_path().exists() and not prefs.temporary_profile()
            window = Center(cfg, setup=bool(setup or first))
        if prefs.runtime():
            from titlebar import TitleBar
            window.layout().setMenuBar(TitleBar(window, action in ("launcher", "windows", "logout", "controls")))
        window.show()
        return app.exec_()
    except (OSError, ValueError) as err:
        print(f"Atom: {err}", file=sys.stderr)
        return 1
