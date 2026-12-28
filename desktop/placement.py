"""Per-profile placement for newly opened native Wayland windows."""
from PyQt5.QtCore import QObject, QRunnable, QThreadPool, Qt, pyqtSignal
from PyQt5.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton

import atom_profile as prefs
import presets
import profile_start
import sway_ipc
import window_actions
from profile_widgets import label


def open_ids(directory):
    with sway_ipc.session(directory) as wm:
        tree = wm.request(sway_ipc.GET_TREE)
    return {node["app_id"] for node, _, _ in window_actions.leaves(tree)
            if prefs.valid_app_id(node.get("app_id"))}


class Signals(QObject):
    done = pyqtSignal(object)


class ReadIds(QRunnable):
    """Only share app IDs with the editor. Do not copy window or document titles."""
    def __init__(self, directory):
        super().__init__()
        self.directory = directory
        self.signals = Signals()

    def run(self):
        try:
            result = open_ids(self.directory)
        except (ValueError, OSError):
            result = None
        self.signals.done.emit(result)


class Placement(QObject):
    def __init__(self, editor, box):
        super().__init__(editor)
        self.editor = editor
        self.rules = dict(editor.draft["placement"])
        self.choice = editor.choices["placement"]
        self.on = QCheckBox("Включить раздел «Программы по столам»")
        self.on.toggled.connect(self.choice.setChecked)
        box.addWidget(self.on)
        self.rows = QListWidget()
        self.rows.setAccessibleName("Куда открывать окна программ")
        self.rows.setMinimumHeight(78)
        self.rows.setMaximumHeight(132)
        self.rows.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.rows.setTextElideMode(Qt.ElideMiddle)
        box.addWidget(self.rows)
        line = QHBoxLayout()
        self.program = QComboBox()
        self.program.setEditable(True)
        self.program.setInsertPolicy(QComboBox.NoInsert)
        self.program.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.program.setMinimumContentsLength(8)
        self.program.setAccessibleName("Программа или app_id Wayland")
        self.program.lineEdit().setMaxLength(212)
        line.addWidget(self.program, 3)
        self.desk = QComboBox()
        self.desk.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.desk.setMinimumContentsLength(5)
        self.desk.setAccessibleName("Рабочий стол для программы")
        line.addWidget(self.desk, 2)
        box.addLayout(line)
        tools = QHBoxLayout()
        self.reload = QPushButton("Обновить список")
        self.remove = QPushButton("Убрать")
        self.assign = QPushButton("Назначить")
        for button in (self.reload, self.remove, self.assign):
            button.setAutoDefault(False)
            tools.addWidget(button)
        box.addLayout(tools)
        self.hint = label("")
        box.addWidget(self.hint)
        box.addWidget(label("Правила действуют на новые окна Wayland. Для добавления программы "
                            "открой её внутри Atom и обнови список или введи её app_id. "
                            "Чтобы вернуть обычное размещение, убери правила и оставь раздел включённым."))
        self.known = {app: presets.BUILTIN_APPS[key] for key, app in profile_start.BUILTIN_IDS.items()}
        self.busy = False
        self.populate(set())
        self.rows.currentRowChanged.connect(self.select)
        self.reload.clicked.connect(self.discover)
        self.assign.clicked.connect(self.set_rule)
        self.remove.clicked.connect(self.delete_rule)
        self.choice.toggled.connect(self.sync)
        editor.desks.currentIndexChanged.connect(self.sync)
        editor.choices["desktops"].toggled.connect(self.sync)
        self.sync()

    def sync(self):
        enabled = self.choice.isChecked()
        self.on.setChecked(enabled)
        for field in (self.program, self.desk, self.rows, self.assign):
            field.setEnabled(enabled)
        self.reload.setEnabled(enabled and bool(prefs.runtime()) and not self.busy)
        cfg = self.editor.draft if self.editor.choices["desktops"].isChecked() else self.editor.base
        total = (self.editor.desks.currentIndex()+1 if self.editor.choices["desktops"].isChecked()
                 else cfg["desks"])
        current = self.desk.currentIndex()
        self.desk.clear()
        for n in range(1, total+1):
            self.desk.addItem(prefs.desk_name(cfg, n), n)
        self.desk.setCurrentIndex(max(0, min(current, total-1)))
        selected = self.rows.currentItem()
        self.rebuild(selected.data(Qt.UserRole) if selected else None)

    def discover(self):
        directory = prefs.runtime()
        if self.busy or not directory:
            return
        self.busy = True
        self.reload.setEnabled(False)
        reader = ReadIds(directory)
        reader.signals.done.connect(self.populate)
        QThreadPool.globalInstance().start(reader)

    def populate(self, ids):
        self.busy = False
        self.reload.setEnabled(self.choice.isChecked() and bool(prefs.runtime()))
        if ids is None:
            self.hint.setText("Не удалось получить список окон. Можно ввести app_id вручную.")
            return
        self.hint.clear()
        text = self.program.currentText()
        self.program.clear()
        for key, name in self.known.items():
            self.program.addItem(name + " · " + key, key)
        for key in sorted((ids | self.rules.keys()) - self.known.keys()):
            self.program.addItem(key, key)
        if text:
            self.program.setCurrentText(text)

    def rebuild(self, selected):
        self.rows.clear()
        for key, n in sorted(self.rules.items(), key=lambda pair: (pair[1], pair[0])):
            desk = self.desk.itemText(n-1) or f"{n} (стол отключён)"
            item = QListWidgetItem(f"{self.known.get(key, key)}  →  {desk}")
            item.setData(Qt.UserRole, key)
            item.setToolTip(key)
            self.rows.addItem(item)
            if key == selected:
                self.rows.setCurrentItem(item)
        self.remove.setEnabled(self.choice.isChecked() and bool(self.rows.currentItem()))

    def select(self, index):
        self.remove.setEnabled(index >= 0 and self.choice.isChecked())
        if index < 0:
            return
        key = self.rows.item(index).data(Qt.UserRole)
        i = self.program.findData(key)
        if i >= 0:
            self.program.setCurrentIndex(i)
        else:
            self.program.setEditText(key)
        n = self.rules[key]
        self.desk.setCurrentIndex(n-1 if n <= self.desk.count() else 0)

    def set_rule(self):
        text = self.program.currentText().strip()
        index = self.program.findText(text)
        key = self.program.itemData(index) if index >= 0 else text
        updated = {**self.rules, key: self.desk.currentData()}
        try:
            prefs.validate_placement(updated)
        except ValueError as exc:
            self.hint.setText(str(exc))
            return
        self.rules = updated
        self.hint.clear()
        self.rebuild(key)

    def delete_rule(self):
        row = self.rows.currentItem()
        if row:
            del self.rules[row.data(Qt.UserRole)]
            self.hint.clear()
            self.rebuild(None)
