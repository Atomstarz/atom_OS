"""Atom's package browser. The UI only reads packages and reviews plans."""
from html import escape

from PyQt5.QtCore import Qt, QAbstractTableModel, QModelIndex, QProcess, QThread, QTimer
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (QAbstractItemView, QButtonGroup, QDialog, QFrame, QHBoxLayout,
                             QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                             QShortcut, QTableView, QVBoxLayout, QWidget)

import packages
import terminal

TABS = ("Все пакеты", "Установлены", "Обновления")


def label(text="", name="dim"):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(name)
    return widget


class Catalog(QAbstractTableModel):
    """No per-package widgets. Only render the visible rows."""
    def __init__(self, parent):
        super().__init__(parent)
        self.groups = ([], [], [])
        self.visible = []

    def load(self, rows):
        self.groups = (rows, [p for p in rows if p.version], [p for p in rows if p.update])

    def search(self, group, query):
        rows = self.groups[group]
        words = query.casefold().split()
        if words:
            first, other = [], []
            for pkg in rows:
                if all(word in pkg.name or word in pkg.summary.casefold() for word in words):
                    (first if pkg.name.startswith(words[0]) else other).append(pkg)
            rows = first + other
        self.beginResetModel()
        self.visible = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.visible)

    def columnCount(self, parent=QModelIndex()):
        return 3

    def headerData(self, section, orientation, role):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return ("Пакет", "Описание", "Состояние")[section]

    def data(self, index, role):
        if role != Qt.DisplayRole or not index.isValid():
            return None
        pkg = self.visible[index.row()]
        if index.column() == 0:
            return pkg.name
        if index.column() == 1:
            return pkg.summary
        if pkg.held:
            return "Удерживается"
        if pkg.update:
            return "Есть обновление"
        return "Установлен" if pkg.version else "Доступен"


class ReadJob(QThread):
    def __init__(self, parent, action, name):
        super().__init__(parent)
        self.action = action
        self.name = name
        self.result = None
        self.error = ""

    def run(self):
        try:
            self.result = (packages.catalog() if self.action == "catalog"
                           else packages.preview(self.action, self.name))
        except (ValueError, OSError) as exc:
            self.error = str(exc)
        except Exception:
            self.error = "Не удалось прочитать данные APT."


class Review(QDialog):
    def __init__(self, parent, plan):
        super().__init__(parent)
        self.setWindowTitle("Atom   /   Проверка изменений")
        self.resize(540, 360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        title = packages.ACTIONS[plan.action]
        layout.addWidget(label((title + " " + plan.name).strip(), "label"))
        scope = ("Пакеты Live займут место в памяти до выключения." if packages.live_admin()
                 else "Изменения затронут всю систему, включая KDE.")
        warning = label(scope + " После подтверждения откроется терминал для sudo.", "hint")
        warning.setWordWrap(True)
        layout.addWidget(warning)
        if plan.action == "remove":
            layout.addWidget(label("Будет удалён один пакет без очистки конфигурации."))
        elif plan.action != "refresh":
            layout.addWidget(label(f"Пакетов в плане APT · {len(plan.lines)}"))
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setPlainText("\n".join(plan.lines))
        layout.addWidget(details)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Отмена")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        submit = QPushButton(title)
        submit.setObjectName("remove" if plan.action == "remove" else "primary")
        submit.setAutoDefault(False)
        submit.clicked.connect(self.accept)
        buttons.addWidget(submit)
        layout.addLayout(buttons)
        cancel.setDefault(True)
        cancel.setFocus()


class Apps(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("atom   /   Менеджер приложений")
        self.setObjectName("root")
        self.resize(860, 586)
        self.setMinimumSize(568, 432)
        self.job = self.terminal = None
        self.closing = False
        self.warning = ""
        self.outcome = ""
        self.restore = ""
        self.restriction = packages.available()
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("Приложения", "h1"))
        head.addStretch()
        self.reload = QPushButton("Перечитать")
        self.reload.setToolTip("Перечитать локальный каталог · F5")
        self.reload.clicked.connect(self.refresh)
        head.addWidget(self.reload)
        self.sync = QPushButton("Обновить списки")
        self.sync.setToolTip("Скачать свежие списки APT без установки обновлений")
        self.sync.clicked.connect(lambda: self.request("refresh"))
        head.addWidget(self.sync)
        root.addLayout(head)
        hint = self.restriction or (
            "Live + sudo · Начни с «Обновить списки». Пакеты сохраняются до выключения."
            if packages.live_admin() else "Пакеты Debian общие для Atom и KDE. Перед изменениями можно проверить план.")
        self.hint = label(hint, "hint")
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)
        tabs = QHBoxLayout()
        self.group = QButtonGroup(self)
        for i, title in enumerate(TABS):
            button = QPushButton(title)
            button.setObjectName("mode")
            button.setCheckable(True)
            self.group.addButton(button, i)
            tabs.addWidget(button)
        self.group.button(0).setChecked(True)
        self.group.idClicked.connect(self.filter)
        root.addLayout(tabs)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Название пакета или слова из описания   ·   Ctrl + F")
        self.search.setClearButtonEnabled(True)
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self.filter)
        self.search.textChanged.connect(self.search_changed)
        self.search.returnPressed.connect(self.focus_results)
        root.addWidget(self.search)
        self.model = Catalog(self)
        self.table = QTableView()
        self.table.setObjectName("packages")
        self.table.setModel(self.model)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(32)
        h = self.table.horizontalHeader()
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 196)
        self.table.setColumnWidth(2, 148)
        self.table.selectionModel().currentRowChanged.connect(self.selection)
        root.addWidget(self.table, 1)
        panel = QFrame()
        panel.setObjectName("box")
        footer = QVBoxLayout(panel)
        footer.setContentsMargins(12, 9, 12, 9)
        row = QHBoxLayout()
        self.name = label("", "label")
        self.name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.name.setMinimumWidth(1)
        row.addWidget(self.name, 1)
        self.remove = QPushButton("Удалить")
        self.remove.setObjectName("remove")
        self.remove.clicked.connect(lambda: self.request("remove"))
        row.addWidget(self.remove)
        self.install = QPushButton("Установить")
        self.install.setObjectName("primary")
        self.install.clicked.connect(self.install_selected)
        row.addWidget(self.install)
        footer.addLayout(row)
        self.detail = label()
        self.detail.setWordWrap(True)
        self.detail.setMaximumHeight(54)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        footer.addWidget(self.detail)
        root.addWidget(panel)
        self.status = label()
        self.status.setWordWrap(True)
        self.status.setMaximumHeight(54)
        root.addWidget(self.status)
        QShortcut(QKeySequence.Find, self, activated=self.search.setFocus)
        QShortcut(QKeySequence(Qt.Key_F5), self, activated=self.refresh)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self.escape)
        self.search.setFocus()
        self.refresh()

    def escape(self):
        if self.search.text():
            self.search.clear()
        else:
            self.close()

    def search_changed(self):
        self.delay.start(165)
        self.selection()

    def focus_results(self):
        self.filter()
        self.table.setFocus()

    def filter(self):
        self.delay.stop()
        self.model.search(self.group.checkedId(), self.search.text())
        if self.model.visible:
            index = next((i for i, p in enumerate(self.model.visible)
                          if p.name == self.restore), 0) if self.restore else 0
            self.table.selectRow(index)
            self.table.scrollTo(self.model.index(index, 0))
        self.restore = ""
        self.selection()
        if not self.busy():
            self.message("  ·  ".join(filter(None, (self.outcome, self.warning,
                                                    f"Найдено {self.model.rowCount()}"))))

    def message(self, value):
        self.status.setText(value[:300])
        self.status.setToolTip("<pre>" + escape(value) + "</pre>" if len(value) > 160 else "")

    def selected(self):
        index = self.table.currentIndex().row()
        if 0 <= index < len(self.model.visible):
            return self.model.visible[index]

    def busy(self):
        return self.job is not None or self.terminal is not None

    def selection(self):
        pkg = self.selected()
        ready = not self.busy() and not self.restriction and not self.delay.isActive()
        self.reload.setEnabled(not self.busy())
        self.sync.setEnabled(bool(ready))
        self.remove.setVisible(bool(pkg and pkg.version))
        self.remove.setEnabled(bool(ready and pkg and pkg.version and not pkg.reason("remove")))
        self.install.setVisible(bool(pkg and (not pkg.version or pkg.update)))
        self.install.setEnabled(bool(ready and pkg and not pkg.reason("install")))
        self.install.setText("Обновить" if pkg and pkg.version else "Установить")
        if not pkg:
            self.name.setText("Читаю каталог…" if self.busy() else "Нет результатов")
            self.detail.setText("Попробуй другой запрос или выбери «Все пакеты»." if not self.busy() else "")
            return
        versions = pkg.version + (" → " + pkg.update if pkg.update else "")
        self.name.setText(pkg.name + ("    " + versions if versions else ""))
        note = pkg.reason("remove") if pkg.version else pkg.reason("install")
        self.detail.setText((note + "  " if note else "") + pkg.summary)
        self.remove.setToolTip(pkg.reason("remove"))

    def install_selected(self):
        pkg = self.selected()
        if pkg:
            self.request("upgrade" if pkg.version else "install")

    def refresh(self):
        if not self.busy():
            pkg = self.selected()
            self.restore = pkg.name if pkg else ""
            self.start_read("catalog", "")

    def request(self, action):
        if self.busy() or self.restriction:
            return
        pkg = self.selected()
        if action != "refresh" and (not pkg or pkg.reason(action)):
            return
        self.start_read(action, "" if action == "refresh" else pkg.name)

    def start_read(self, action, name):
        self.job = ReadJob(self, action, name)
        self.job.finished.connect(self.finished)
        self.message("Читаю локальный каталог…" if action == "catalog" else "Проверяю план APT…")
        self.selection()
        self.job.start()

    def finished(self):
        job = self.job
        self.job = None
        job.deleteLater()
        if self.closing:
            self.close()
            return
        if job.error:
            self.selection()
            self.message(job.error)
            return
        if job.action == "catalog":
            rows, self.warning = job.result
            self.model.load(rows)
            for i, group in enumerate(self.model.groups):
                self.group.button(i).setText(f"{TABS[i]}  ·  {len(group)}")
            self.filter()
            self.outcome = ""
            return
        self.selection()
        plan = job.result
        dialog = Review(self, plan)
        approved = dialog.exec_() == QDialog.Accepted
        dialog.deleteLater()
        if not approved:
            self.message("Изменения отменены.")
            return
        self.terminal = QProcess(self)
        self.terminal.finished.connect(self.done)
        self.terminal.errorOccurred.connect(self.process_error)
        self.selection()
        self.message("Продолжи в терминале. Дождись завершения операции.")
        self.terminal.start(packages.FOOT, [*terminal.session_options(), *packages.terminal_args(plan)])

    def process_error(self, error):
        if error == QProcess.FailedToStart:
            self.done(1, QProcess.CrashExit)

    def done(self, code, status):
        self.terminal.deleteLater()
        self.terminal = None
        self.outcome = ("Операция завершена." if status == QProcess.NormalExit and code == 0
                        else "Операция прервана. Проверь состояние пакетов.")
        self.refresh()

    def closeEvent(self, event):
        if self.terminal is not None:
            self.message("Дождись завершения операции в терминале. Окно можно свернуть.")
            event.ignore()
        elif self.job is not None:
            self.closing = True
            self.hide()
            event.ignore()
        else:
            event.accept()
