"""Atom Files. All mutations are explicit, with no overwrite or permanent delete."""
import os
from pathlib import Path
import stat
import tempfile
import time

import places
import terminal
from identity import Mark, Tool
from file_navigation import EntryDelegate, Location, PlaceDelegate

from PyQt5.QtCore import QDir, QEvent, QModelIndex, QMimeData, QProcess, QThread, QTimer, QUrl, Qt, pyqtSignal
from PyQt5.QtGui import QDesktopServices, QDrag, QKeySequence
from PyQt5.QtWidgets import (QApplication, QFrame, QFileSystemModel, QHBoxLayout, QInputDialog,
                             QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QShortcut,
                             QHeaderView, QListWidget, QListWidgetItem, QSplitter,
                             QTabWidget, QTreeView, QVBoxLayout, QWidget)

CUT = "application/x-atom-cut"


def child(parent, name):
    if not name.strip() or name in (".", "..") or "/" in name or "\0" in name:
        raise ValueError("Укажи одно имя без пути.")
    dest = parent / name
    if os.path.lexists(dest):
        raise FileExistsError(f"Имя «{name}» уже занято.")
    return dest


def gio(path):
    from gi.repository import Gio
    return Gio.File.new_for_path(os.fspath(path))


def rename(source, dest):
    # No OVERWRITE and no copy+remove fallback across device boundaries.
    from gi.repository import Gio
    flags = Gio.FileCopyFlags.NOFOLLOW_SYMLINKS | Gio.FileCopyFlags.NO_FALLBACK_FOR_MOVE
    gio(source).move(gio(dest), flags, None, None, None)


def copy_entry(source, dest, progress=None):
    if progress:
        progress.check_cancelled()
    mode = source.lstat().st_mode
    if stat.S_ISDIR(mode):
        dest.mkdir(mode=0o700)
        for path in source.iterdir():
            copy_entry(path, dest / path.name, progress)
    elif stat.S_ISREG(mode) or stat.S_ISLNK(mode):
        from gi.repository import Gio
        flags = Gio.FileCopyFlags.NOFOLLOW_SYMLINKS
        if progress:
            def report(done, total, _):
                progress.report(source.name, done, total)
            gio(source).copy(gio(dest), flags, progress.cancel, report, None)
        else:
            gio(source).copy(gio(dest), flags, None, None, None)
    else:
        raise ValueError(f"Специальные файлы нельзя копировать: {source.name}")


def transfer(paths, folder, move=False, progress=None):
    # Check every source and name before changing anything in the destination.
    targets = {}
    folder = folder.resolve(strict=True)
    device = folder.stat().st_dev
    for src in paths:
        if not src.is_absolute() or not src.name:
            raise ValueError("Нужен абсолютный путь к файлу или папке")
        target = child(folder, src.name)
        if target in targets:
            raise FileExistsError("Среди выбранных файлов есть одинаковые имена.")
        info = src.lstat()
        if stat.S_ISDIR(info.st_mode) and folder.is_relative_to(src.resolve(strict=True)):
            raise ValueError("Нельзя поместить папку внутрь себя.")
        if move and info.st_dev != device:
            raise ValueError("Для переноса на другой диск используй копирование.")
        targets[target] = src
    if move:
        for dst, src in targets.items():
            rename(src, dst)
        return
    # Stage on the destination filesystem. No partial file gets its final name.
    with tempfile.TemporaryDirectory(dir=folder, prefix=".atom-copy-") as work:
        for dst, src in targets.items():
            copy_entry(src, Path(work) / dst.name, progress)
        if progress:
            progress.check_cancelled()
        for dst in targets:
            child(folder, dst.name)
        for dst in targets:
            rename(Path(work) / dst.name, dst)


def trash(paths):
    for path in paths:
        # If trash is not available on the mount, fail without unlinking.
        if not gio(path).trash(None):
            raise OSError("Корзина недоступна")


class Operation(QThread):
    status = pyqtSignal(str)

    def __init__(self, func, parent, copying=False):
        super().__init__(parent)
        self.func = func
        self.error = ""
        from gi.repository import Gio
        self.cancel = Gio.Cancellable() if copying else None
        self.last_report = 0

    def check_cancelled(self):
        if self.cancel.is_cancelled():
            raise RuntimeError("Копирование отменено")

    def report(self, name, done, total):
        now = time.monotonic()
        if now - self.last_report >= .15:
            self.last_report = now
            size = f" · {100 * done // total}%" if total > 0 else ""
            self.status.emit(f"Копирование · {name[:64]}{size}")

    def run(self):
        from gi.repository import GLib
        try:
            if self.cancel:
                self.func(self)
            else:
                self.func()
        except (OSError, ValueError, GLib.Error, RuntimeError) as err:
            self.error = "Копирование отменено" if self.cancel and self.cancel.is_cancelled() else str(err)


def name_pattern(text):
    # QFileSystemModel uses glob patterns. A typed "*", "?" or bracket is literal.
    return "*" + "".join("[" + c + "]" if c in "*?[]" else c for c in text) + "*"


class DirectoryModel(QFileSystemModel):
    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole and 0 <= section < 4:
            return ("Имя", "Размер", "Тип", "Изменён")[section]
        return super().headerData(section, orientation, role)


class FileList(QTreeView):
    """Only our sibling pane can accept a drag. The model never moves files."""
    dropped = pyqtSignal(object, bool)
    drag_type = "application/x-atom-pane"

    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QTreeView.DragDrop)
        self.setDropIndicatorShown(False)
        self.peer = None
        self.compact = None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.model():
            return
        width = self.width()
        # The sidebar consumes part of the window. Keep full columns when a
        # single pane still has enough room, while dual panes remain compact.
        compact = width < 600
        if self.compact != compact:
            self.compact = compact
            header = self.header()
            header.setStretchLastSection(not compact)
            for col in (2, 3):
                self.setColumnHidden(col, compact)
            header.setSectionResizeMode(0, QHeaderView.Stretch if compact else QHeaderView.Interactive)
            if not compact:
                self.setColumnWidth(0, 265)
                self.setColumnWidth(2, 85)
        self.setColumnHidden(1, width < 300)

    def startDrag(self, actions):
        if not self.peer or not self.peer() or not self.selectionModel().hasSelection():
            return
        data = QMimeData()
        data.setData(self.drag_type, b"files")
        drag = QDrag(self)
        drag.setMimeData(data)
        # Ignore the return value. Only transfer() may change the filesystem.
        drag.exec_(Qt.CopyAction | Qt.MoveAction, Qt.CopyAction)
        drag.deleteLater()

    def dragEnterEvent(self, event):
        if (self.peer and event.source() is not None and event.source() is self.peer()
                and event.mimeData().hasFormat(self.drag_type)):
            event.setDropAction(Qt.MoveAction if event.keyboardModifiers() & Qt.ShiftModifier
                                else Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, event):
        self.dragEnterEvent(event)
        if event.isAccepted():
            self.dropped.emit(event.source(), event.dropAction() == Qt.MoveAction)


class Browser(QWidget):
    changed = pyqtSignal()

    def __init__(self, folder):
        super().__init__()
        self.stack = []
        self.forward = []
        self.current = None
        self.model = DirectoryModel(self)
        self.model.setReadOnly(True)
        self.model.setNameFilterDisables(False)
        self.model.setFilter(QDir.AllEntries | QDir.NoDotAndDotDot)
        self.view = FileList()
        self.view.setModel(self.model)
        self.view.setItemDelegate(EntryDelegate(self.view))
        self.view.setIndentation(0)
        self.view.setUniformRowHeights(True)
        self.view.setRootIsDecorated(False)
        self.view.setItemsExpandable(False)
        self.view.setSelectionMode(QTreeView.ExtendedSelection)
        self.view.setSortingEnabled(True)
        self.view.sortByColumn(0, Qt.AscendingOrder)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.findbar = QWidget()
        row = QHBoxLayout(self.findbar)
        row.setContentsMargins(0, 3, 0, 3)
        self.query = QLineEdit()
        self.query.setClearButtonEnabled(True)
        self.query.setPlaceholderText("Часть имени в этой папке…")
        self.query.setAccessibleName("Фильтр по имени в текущей папке")
        self.query.setToolTip("Ищет файлы и папки без учёта регистра. Enter — к списку, Esc — сбросить.")
        row.addWidget(self.query, 1)
        self.found = QLabel()
        self.found.setObjectName("hint")
        row.addWidget(self.found)
        clear = QPushButton("Сбросить")
        clear.clicked.connect(self.dismiss)
        row.addWidget(clear)
        self.findbar.hide()
        layout.addWidget(self.findbar)
        layout.addWidget(self.view)
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.setInterval(110)
        self.delay.timeout.connect(self.apply_filter)
        self.await_layout = False
        self.loading = False
        self.request_select = False
        self.model.directoryLoaded.connect(self.folder_ready)
        self.model.layoutChanged.connect(self.filter_ready)
        self.query.textChanged.connect(self.queue_filter)
        self.query.returnPressed.connect(self.focus_results)
        self.escape = QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self.dismiss)
        self.escape.setContext(Qt.WidgetWithChildrenShortcut)
        self.escape.setEnabled(False)
        for signal in (self.model.rowsInserted, self.model.rowsRemoved, self.model.layoutChanged,
                       self.model.directoryLoaded):
            signal.connect(self.update_count)
        self.go(folder)

    def find(self):
        self.findbar.show()
        self.escape.setEnabled(True)
        self.update_count()
        self.query.setFocus()
        self.query.selectAll()

    def queue_filter(self, text):
        self.request_select = False
        self.view.clearSelection()
        if text:
            self.delay.start()
            self.found.setText("Поиск…")
        else:
            self.apply_filter()

    def apply_filter(self):
        self.delay.stop()
        text = self.query.text()
        filters = [name_pattern(text)] if text else []
        if filters != self.model.nameFilters():
            # A persistent current directory index can bypass Qt name filters.
            self.view.setCurrentIndex(QModelIndex())
            self.await_layout = True
            self.model.setNameFilters(filters)
        self.view.clearSelection()
        self.update_count()

    def update_count(self):
        if not self.findbar.isHidden() and not self.delay.isActive():
            count = self.model.rowCount(self.view.rootIndex())
            self.found.setText(f"В списке · {count}" if count else "Нет совпадений")

    def focus_results(self):
        self.apply_filter()
        self.request_select = True
        self.select_first()

    def folder_ready(self, path):
        if Path(path) == self.current:
            self.loading = False
            # Complete any queued sort before selecting from the last batch.
            if self.request_select:
                header = self.view.header()
                self.model.sort(header.sortIndicatorSection(), header.sortIndicatorOrder())
                self.select_first()

    def filter_ready(self):
        self.await_layout = False
        self.select_first()

    def select_first(self):
        # A filter layout can finish before the folder's first batch has arrived.
        if not self.request_select or self.loading or self.await_layout:
            return
        self.request_select = False
        if self.delay.isActive() or not self.query.hasFocus():
            return
        first = self.model.index(0, 0, self.view.rootIndex())
        if first.isValid() and self.query.text().casefold() in self.model.fileName(first).casefold():
            self.view.setCurrentIndex(first)
            self.view.setFocus()

    def dismiss(self):
        self.request_select = False
        self.findbar.hide()
        self.escape.setEnabled(False)
        self.query.clear()
        self.view.setFocus()

    def reload(self):
        """Re-read the current directory without changing its tab or history."""
        current = self.current
        self.request_select = False
        self.await_layout = False
        self.loading = True
        self.view.clearSelection()
        # Detach the watched directory first. Qt ignores setRootPath on the
        # same path, including "/" whose parent would still be "/".
        self.model.setRootPath("")
        self.view.setRootIndex(self.model.setRootPath(os.fspath(current)))
        if not self.findbar.isHidden():
            self.apply_filter()
        self.view.setFocus()
        self.changed.emit()

    def go(self, path, remember=True):
        if not path.is_dir() or not os.access(path, os.R_OK | os.X_OK):
            raise OSError(f"Папка недоступна: {path}")
        if remember and self.current and self.current != path:
            self.stack.append(self.current)
            self.forward.clear()
        if not self.findbar.isHidden():
            self.dismiss()
        if self.current != path:
            self.loading = True
        self.current = path
        self.view.setRootIndex(self.model.setRootPath(os.fspath(path)))
        self.view.clearSelection()
        self.changed.emit()


class Files(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("atom   /   Файлы")
        self.resize(864, 530)
        self.job = None
        self.cut_token = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.sidebar = QFrame()
        self.sidebar.setObjectName("rail")
        layout.addWidget(self.sidebar)
        nav = QVBoxLayout(self.sidebar)
        nav.setContentsMargins(8, 12, 8, 8)
        nav.setSpacing(8)
        brand = QHBoxLayout()
        brand.setSpacing(5)
        brand.addWidget(Mark())
        self.word = QLabel("atom")
        self.word.setObjectName("brand")
        brand.addWidget(self.word)
        brand.addStretch()
        nav.addLayout(brand)
        self.legend = QLabel("   ПАПКИ")
        self.legend.setObjectName("caption")
        nav.addWidget(self.legend)
        self.sidebar_entries = None
        self.rail = QListWidget()
        self.rail.setObjectName("placesRail")
        self.rail.setAccessibleName("Боковая навигация файлов")
        self.rail.setItemDelegate(PlaceDelegate(self.rail))
        self.rail.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.rail.itemClicked.connect(self.open_sidebar)
        self.rail.setToolTip("Быстрый переход к основным папкам")
        self.rail.itemActivated.connect(self.open_sidebar)
        nav.addWidget(self.rail)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(12, 10, 12, 10)
        content_layout.setSpacing(8)
        layout.addWidget(content, 1)
        self.toolbar = QWidget()
        top = QHBoxLayout(self.toolbar)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(2)
        self.address = Location(self.navigate, self.go, lambda: self.page.view.setFocus())
        self.path = self.address.edit
        find = QShortcut(QKeySequence("Ctrl+F"), self.path, activated=lambda: self.page.find())
        find.setContext(Qt.WidgetShortcut)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(7)
        self.tabs = self.make_pane()
        self.other = None
        QApplication.instance().focusChanged.connect(self.focus_pane)
        self.note = QLabel()
        self.note.setObjectName("dim")
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        self.actions = [
            ("Открыть", "Return", self.open_selection),
            ("Обновить папку", "Ctrl+R", lambda: self.page.reload()),
            ("Найти в папке", "Ctrl+F", lambda: self.page.find()),
            ("Новая папка", "Ctrl+Shift+N", lambda: self.create(True)),
            ("Новый файл", "Ctrl+N", lambda: self.create(False)),
            ("Переименовать", "F2", self.rename),
            ("Копировать", "Ctrl+C", lambda: self.copy(False)),
            ("Вырезать", "Ctrl+X", lambda: self.copy(True)),
            ("Вставить", "Ctrl+V", self.paste),
            ("В корзину", "Delete", self.trash),
            ("Скрытые файлы", "Ctrl+H", self.hidden),
            ("Открыть терминал здесь", "F4", self.terminal),
        ]
        self.back_button = Tool("back", "Назад   Alt+←", self.back)
        self.next_button = Tool("forward", "Вперёд   Alt+→", self.forward)
        self.up_button = Tool("up", "Выше   Alt+↑", lambda: self.go(self.current.parent))
        self.reload_button = Tool("reload", "Обновить папку   Ctrl+R", lambda: self.page.reload())
        self.places = Tool("star", "Избранные папки   Ctrl+B", self.bookmarks)
        self.split = Tool("split", "Две панели   F3\nСкрытая панель сохраняет вкладки до закрытия окна.",
                          self.toggle_split)
        self.split.setCheckable(True)
        for tool in (self.back_button, self.next_button, self.up_button, self.reload_button):
            top.addWidget(tool)
        top.addWidget(self.address, 1)
        for tool in (self.places, Tool("search", "Найти в папке   Ctrl+F", lambda: self.page.find()),
                     Tool("add", "Новая вкладка   Ctrl+T", self.new_tab), self.split,
                     Tool("menu", "Действия с файлами", self.menu)):
            top.addWidget(tool)
        content_layout.addWidget(self.toolbar)
        content_layout.addWidget(self.splitter, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(self.note, 1)
        self.stop = self.button("Отменить", self.cancel_copy, "Прервать копирование   Esc")
        self.stop.hide()
        self.stay = self.button("Оставить открытым", self.keep_open,
                                "Окно закроется после успешного завершения операции")
        self.stay.hide()
        bottom.addWidget(self.stay)
        bottom.addWidget(self.stop)
        content_layout.addLayout(bottom)
        self.escape = QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self.cancel_copy)
        self.escape.setEnabled(False)
        self.new_tab()
        for key, fn in [("Ctrl+L", self.location), ("Alt+Up", lambda: self.go(self.current.parent)),
                        ("Alt+Left", self.back), ("Alt+Right", self.forward),
                        ("Ctrl+R", lambda: self.page.reload()),
                        ("F3", self.toggle_split),
                        ("Ctrl+B", self.bookmarks), ("Ctrl+D", lambda: self.pin(self.current, True)),
                        ("Ctrl+T", self.new_tab), ("Ctrl+Shift+T", self.reopen),
                        ("Ctrl+W", lambda: self.close_tab(self.tabs.currentIndex()))]:
            QShortcut(QKeySequence(key), self, activated=lambda callback=fn: None if self.job else callback())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 760
        self.sidebar.setFixedWidth(60 if compact else 178)
        self.word.setVisible(not compact)
        self.legend.setVisible(not compact)
        self.reload_button.setVisible(self.width() >= 560)

    @staticmethod
    def button(label, fn, hint):
        b = QPushButton(label)
        b.setToolTip(hint)
        b.clicked.connect(lambda: fn())
        return b

    @staticmethod
    def sidebar_places():
        home = Path.home()
        return (("Домой", home), ("Загрузки", home / "Downloads"),
                ("Документы", home / "Documents"), ("Снимки", home / "Pictures"))

    def rebuild_sidebar(self):
        """Keep the quick rail in sync with the same bookmark file as Ctrl+B."""
        static = self.sidebar_places()
        paths = {path for _, path in static}
        try:
            favorites = [path for path in places.read() if path not in paths]
        except (OSError, ValueError) as err:
            favorites = []
            if self.page is not None:
                self.note.setText(str(err))
        entries = [(title, path, symbol) for (title, path), symbol in
                   zip(static, ("home", "downloads", "documents", "pictures"))]
        if favorites:
            entries.append(("ИЗБРАННОЕ", None, None))
            entries.extend((path.name or "/", path, "star") for path in favorites)
        if self.sidebar_entries != entries:
            self.sidebar_entries = entries
            self.rail.clear()
            for title, path, symbol in entries:
                item = QListWidgetItem(title)
                if path is None:
                    item.setFlags(Qt.NoItemFlags)
                else:
                    item.setData(Qt.UserRole, os.fspath(path))
                    item.setData(Qt.UserRole + 1, symbol)
                    item.setToolTip(title + "   ·   " + os.fspath(path))
                self.rail.addItem(item)
        self.sync_sidebar()

    def open_sidebar(self, item):
        if self.job:
            return
        raw = item.data(Qt.UserRole)
        if not raw:
            return
        path = Path(raw)
        if path != self.current:
            self.go(path)
        self.sync_sidebar()

    def sync_sidebar(self):
        for i, (_, path, _) in enumerate(self.sidebar_entries):
            if path == self.current:
                self.rail.setCurrentRow(i)
                return
        self.rail.setCurrentRow(-1)

    def make_pane(self):
        pane = QTabWidget()
        pane.closed = []
        pane.setMinimumWidth(166)
        pane.setTabsClosable(True)
        pane.setTabBarAutoHide(True)
        pane.setMovable(True)
        pane.setElideMode(Qt.ElideMiddle)
        pane.tabCloseRequested.connect(lambda n: self.close_tab(n, pane))
        pane.currentChanged.connect(lambda _: self.activate_tab(pane))
        pane.tabBarClicked.connect(lambda _: self.activate_tab(pane))
        self.splitter.addWidget(pane)
        return pane

    def dual(self):
        return self.other is not None and not self.other.isHidden()

    def use_pane(self, pane):
        if self.dual() and pane is self.other and not self.job:
            self.tabs, self.other = self.other, self.tabs
            self.refresh()

    def focus_pane(self, previous, current):
        if current is not None and self.dual() and self.other.isAncestorOf(current):
            self.use_pane(self.other)

    def switch_pane(self):
        if self.dual() and not self.job:
            self.use_pane(self.other)
            self.page.view.setFocus()

    def toggle_split(self):
        if self.job:
            return
        if self.dual():
            self.other.hide()
        elif self.other is not None:
            self.other.show()
        else:
            try:
                page = Browser(self.current)
            except OSError as err:
                self.split.setChecked(False)
                self.note.setText(str(err))
                return
            self.other = self.make_pane()
            self.attach(self.other, page)
            self.other.show()
            self.splitter.setSizes([1, 1])
        self.refresh()
        self.page.view.setFocus()

    def peer_view(self, pane):
        if self.dual() and not self.job:
            peer = self.other if pane is self.tabs else self.tabs
            if peer.currentWidget():
                return peer.currentWidget().view

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.KeyPress and event.key() == Qt.Key_Tab
                and not event.modifiers() and self.dual() and watched is self.page.view):
            self.switch_pane()
            return True
        return super().eventFilter(watched, event)

    @property
    def page(self):
        return self.tabs.currentWidget()

    @property
    def model(self):
        return self.page.model

    @property
    def current(self):
        return self.page.current

    def new_tab(self, folder=None):
        try:
            tab = Browser(folder or (self.current if self.page else Path.home()))
        except OSError as err:
            if self.page is None:
                raise
            self.note.setText(str(err))
            return
        self.attach(self.tabs, tab)
        tab.view.setFocus()

    def attach(self, pane, tab):
        tab.changed.connect(self.refresh)
        tab.view.installEventFilter(self)
        tab.view.peer = lambda: self.peer_view(pane)
        tab.view.dropped.connect(lambda source, move: self.drop_into(tab, source, move))
        tab.view.doubleClicked.connect(self.enter)
        tab.view.customContextMenuRequested.connect(lambda _: self.menu(pane))
        for _, seq, fn in self.actions:
            if seq == "Ctrl+R":
                continue  # Already registered for the whole window, including the path field.
            owner = tab if seq in ("Ctrl+F", "Ctrl+H") else tab.view
            hotkey = QShortcut(QKeySequence(seq), owner, activated=fn)
            hotkey.setContext(Qt.WidgetWithChildrenShortcut)
        for key, fn in (("F5", lambda: self.send_to_other(False)),
                        ("F6", lambda: self.send_to_other(True))):
            QShortcut(QKeySequence(key), tab.view, activated=fn).setContext(Qt.WidgetShortcut)
        first_peer = pane is not self.tabs and not pane.count()
        if first_peer:
            pane.blockSignals(True)
        pane.setCurrentIndex(pane.addTab(tab, (tab.current.name or "/").replace("&", "&&")))
        if first_peer:
            pane.blockSignals(False)
        pane.setTabToolTip(pane.indexOf(tab), str(tab.current))

    def close_tab(self, n, pane=None):
        if self.job:
            return
        if pane is not None:
            self.use_pane(pane)
        if self.tabs.count() == 1:
            if self.dual():
                old, self.tabs = self.tabs, self.other
                self.other = None
                old.hide()
                old.deleteLater()
                self.refresh()
                self.page.view.setFocus()
                return
            self.close()
            return
        tab = self.tabs.widget(n)
        self.tabs.closed = self.tabs.closed[-9:] + [tab.current]
        self.tabs.removeTab(n)
        tab.deleteLater()

    def reopen(self):
        if self.tabs.closed:
            self.new_tab(self.tabs.closed.pop())

    def activate_tab(self, pane):
        self.use_pane(pane)
        if pane is self.tabs and self.page is not None:
            self.refresh()
            self.page.view.setFocus()

    def refresh(self):
        if self.page is None:
            return
        self.address.show_path(self.current)
        self.back_button.setEnabled(bool(self.page.stack))
        self.next_button.setEnabled(bool(self.page.forward))
        self.up_button.setEnabled(self.current != self.current.parent)
        self.rebuild_sidebar()
        self.tabs.setTabText(self.tabs.currentIndex(), (self.current.name or "/").replace("&", "&&"))
        self.tabs.setTabToolTip(self.tabs.currentIndex(), str(self.current))
        both = self.dual()
        self.split.setChecked(both)
        for pane in (self.tabs, self.other):
            name = "currentPane" if both and pane is self.tabs else ""
            if pane is not None and pane.objectName() != name:
                pane.setObjectName(name)
                pane.style().unpolish(pane)
                pane.style().polish(pane)
                pane.update()
        if both:
            side = "Левая" if self.splitter.indexOf(self.tabs) == 0 else "Правая"
            self.note.setText(side + " панель   ·   Tab  Сменить     F5  Копировать     F6  Переместить     F3  Скрыть вторую панель")
        else:
            self.note.setText("Ctrl+F  Найти      Ctrl+L  Путь      F3  Две панели      F4  Терминал")

    def location(self):
        self.address.begin()

    def navigate(self):
        try:
            dest = Path(self.path.text()).expanduser()
            self.go(Path(os.path.abspath(self.current / dest)))
        except (RuntimeError, ValueError) as err:
            self.note.setText(str(err))

    def go(self, path):
        try:
            self.page.go(path)
            self.page.view.setFocus()
        except OSError as err:
            self.note.setText(str(err))

    def travel(self, history, reverse):
        previous = self.current
        while history:
            try:
                self.page.go(history.pop(), False)
            except OSError as err:
                self.note.setText(str(err))
                continue
            reverse.append(previous)
            self.page.view.setFocus()
            break
        self.back_button.setEnabled(bool(self.page.stack))
        self.next_button.setEnabled(bool(self.page.forward))

    def back(self):
        self.travel(self.page.stack, self.page.forward)

    def forward(self):
        self.travel(self.page.forward, self.page.stack)

    def hidden(self):
        self.model.setFilter(self.model.filter() ^ QDir.Hidden)

    def selected(self):
        return [Path(self.model.filePath(index)) for index in self.page.view.selectionModel().selectedRows(0)]

    def pin(self, path, add):
        try:
            if add and not path.is_dir():
                raise ValueError("Папка недоступна.")
            changed = places.change(path, add)
        except (OSError, ValueError) as exc:
            self.note.setText(str(exc))
            return
        if changed:
            message = "Добавлено в избранное" if add else "Убрано из избранного. Папка сохранена"
        else:
            message = "Папка уже в избранном" if add else "Папка уже убрана из избранного"
        self.note.setText(message + " · " + (path.name or "/"))
        self.rebuild_sidebar()

    def bookmarks(self):
        try:
            folders = places.read()
        except (OSError, ValueError) as exc:
            self.note.setText(str(exc))
            return
        menu = QMenu(self)
        # Prevent wide, multi-column menus on small nested desktops.
        menu.setStyleSheet("QMenu { menu-scrollable: 1; }")
        here = self.current
        add = here not in folders
        toggle = menu.addAction("Добавить эту папку в избранное\tCtrl+D" if add else
                                "Убрать эту папку из избранного")
        toggle.triggered.connect(lambda: self.pin(here, add))
        if folders:
            menu.addSeparator()
            new = QMenu("Открыть в новой вкладке", menu)
            remove = QMenu("Убрать из избранного", menu)
            for i, folder in enumerate(folders, 1):
                title = menu.fontMetrics().elidedText(str(folder), Qt.ElideMiddle, 388).replace("&", "&&")
                title = f"{i}   {title}"
                menu.addAction(title).triggered.connect(lambda _, p=folder: self.go(p))
                new.addAction(title).triggered.connect(lambda _, p=folder: self.new_tab(p))
                remove.addAction(title).triggered.connect(lambda _, p=folder: self.pin(p, False))
            menu.addSeparator()
            menu.addMenu(new)
            menu.addMenu(remove)
        menu.exec_(self.places.mapToGlobal(self.places.rect().bottomLeft()))
        menu.deleteLater()

    def menu(self, pane=None):
        from PyQt5.QtGui import QCursor
        if pane is not None:
            self.use_pane(pane)
        menu = QMenu(self)
        count = len(self.selected())
        menu.addAction(("Скрыть вторую панель" if self.dual() else "Две панели") +
                       "\tF3").triggered.connect(self.toggle_split)
        if self.dual():
            for title, key in (("Копировать в соседнюю панель", "F5"),
                               ("Переместить в соседнюю панель", "F6")):
                action = menu.addAction(title + "\t" + key)
                action.setEnabled(bool(count))
                action.triggered.connect(lambda _, move=key == "F6": self.send_to_other(move))
        menu.addSeparator()
        for label, key, fn in self.actions:
            action = menu.addAction(label+"\t"+key)
            action.triggered.connect(lambda _, callback=fn: callback())
            if key in ("Return", "F2"):
                action.setEnabled(count == 1)
            elif key in ("Delete", "Ctrl+C", "Ctrl+X"):
                action.setEnabled(count > 0)
        menu.exec_(QCursor.pos())
        menu.deleteLater()

    def enter(self, index):
        self.open_path(Path(self.model.filePath(index)))

    def open_selection(self):
        entries = self.selected()
        if len(entries) == 1:
            self.open_path(entries[0])

    def open_path(self, path):
        if path.is_dir():
            self.go(path)
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.note.setText("Не удалось открыть файл в приложении по умолчанию")

    def create(self, folder):
        title = "Новая папка" if folder else "Новый файл"
        name, ok = QInputDialog.getText(self, title, "Имя")
        if ok:
            try:
                target = child(self.current, name)
                target.mkdir() if folder else target.touch(exist_ok=False)
                self.note.setText("Создано · " + name)
            except (OSError, ValueError) as err:
                self.note.setText(str(err))

    def rename(self):
        entries = self.selected()
        if len(entries) != 1:
            return
        src = entries[0]
        name, ok = QInputDialog.getText(self, "Переименовать", "Новое имя", text=src.name)
        if ok and name != src.name:
            from gi.repository import GLib
            try:
                rename(src, child(self.current, name))
                self.note.setText("Новое имя · " + name)
            except (ValueError, OSError, GLib.Error) as err:
                self.note.setText(str(err))

    def copy(self, cut):
        paths = self.selected()
        if paths:
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
            if cut:
                mime.setData(CUT, os.urandom(16))
            QApplication.clipboard().setMimeData(mime)
            self.note.setText(("К перемещению" if cut else "К копированию") + f" · {len(paths)}")

    def paste(self):
        data = QApplication.clipboard().mimeData()
        if not data or not data.hasUrls():
            self.note.setText("В буфере обмена нет файлов")
            return
        paths = [Path(url.toLocalFile()) for url in data.urls() if url.isLocalFile()]
        if not paths or len(paths) != len(data.urls()):
            self.note.setText("Поддерживаются только локальные файлы")
            return
        token = bytes(data.data(CUT)) if data.hasFormat(CUT) else None
        self.transfer_to(paths, self.current, token is not None, token)

    def drop_into(self, target, source, move):
        if not self.dual() or self.job:
            return
        for pane in (self.tabs, self.other):
            if target is pane.currentWidget() and source is self.peer_view(pane):
                model = source.model()
                paths = [Path(model.filePath(i)) for i in source.selectionModel().selectedRows(0)]
                self.transfer_to(paths, target.current, move)
                return

    def send_to_other(self, move):
        if not self.dual():
            self.note.setText("Сначала открой вторую панель клавишей F3.")
            return
        self.transfer_to(self.selected(), self.other.currentWidget().current, move)

    def transfer_to(self, paths, folder, move, token=None):
        if self.job or not paths:
            return
        if move and QMessageBox.question(self, "Переместить", f"Переместить {len(paths)} в {folder}?",
                                         QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if move:
            self.cut_token = token
            self.run(lambda: transfer(paths, folder, True))
        else:
            self.run(lambda progress: transfer(paths, folder, progress=progress), copying=True)

    def trash(self):
        paths = self.selected()
        if paths and QMessageBox.question(self, "Корзина", f"Переместить в корзину объектов: {len(paths)}?",
                                          QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.run(lambda: trash(paths))

    def terminal(self):
        args = [*terminal.session_options(), "--working-directory=" + str(self.current)]
        if not QProcess.startDetached("foot", args):
            self.note.setText("Не найден терминал foot")

    def run(self, fn, copying=False):
        if self.job:
            return
        self.job = Operation(fn, self, copying)
        self.job.finished.connect(self.finished)
        self.job.status.connect(self.note.setText)
        self.note.setText("Операция выполняется…")
        self.sidebar.setEnabled(False)
        self.toolbar.setEnabled(False)
        self.splitter.setEnabled(False)
        self.stop.setVisible(copying)
        self.escape.setEnabled(copying)
        self.job.start()

    def cancel_copy(self):
        if self.job and self.job.cancel:
            self.job.cancel.cancel()
            self.note.setText("Отмена копирования…")

    def finished(self):
        self.sidebar.setEnabled(True)
        self.toolbar.setEnabled(True)
        self.splitter.setEnabled(True)
        self.stop.hide()
        self.escape.setEnabled(False)
        self.page.view.setFocus()
        self.note.setText(self.job.error or "Готово")
        if not self.job.error and self.cut_token:
            data = QApplication.clipboard().mimeData()
            if data and bytes(data.data(CUT)) == self.cut_token:
                QApplication.clipboard().clear()
        self.cut_token = None
        close = not self.stay.isHidden() and not self.job.error
        self.stay.hide()
        self.job.deleteLater()
        self.job = None
        if close:
            self.close()

    def keep_open(self):
        self.stay.hide()
        self.note.setText("Операция выполняется…")

    def closeEvent(self, event):
        if self.job:
            self.stay.show()
            self.note.setText("Окно закроется после завершения операции")
            event.ignore()
        else:
            event.accept()
