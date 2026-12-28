"""Edit draft names and input settings without modifying the running desktop."""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QCheckBox, QDialog, QFormLayout, QHBoxLayout, QLineEdit,
                             QScrollArea, QVBoxLayout, QWidget)
import atom_profile as prefs
import shortcuts
from profile_widgets import button, combo, label


class DraftSection(QDialog):
    def __init__(self, editor, title):
        super().__init__(editor)
        self.setWindowTitle("Atom   /   " + title)
        self.resize(540, 548)
        self.setMinimumSize(420, 324)
        self.base = editor.base
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(label(title, "h1"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        pane = QWidget()
        pane.setObjectName("root")
        self.box = QVBoxLayout(pane)
        self.box.setSpacing(9)
        scroll.setWidget(pane)
        layout.addWidget(scroll, 1)
        self.status = label("Изменения попадут только в черновик профиля.", "hint")
        layout.addWidget(self.status)
        row = QHBoxLayout()
        row.addWidget(button("Взять текущие", lambda: self.fill(self.base)))
        row.addStretch()
        row.addWidget(button("Отмена", self.reject))
        row.addWidget(button("Готово", self.commit, "primary"))
        layout.addLayout(row)

    def commit(self):
        try:
            self.data = self.value()
            prefs.validate(dict(self.base, **self.data))
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.accept()


class Names(DraftSection):
    def __init__(self, editor):
        super().__init__(editor, "Названия столов")
        self.edits = {}
        form = QFormLayout()
        for i in range(1, prefs.MAX_DESKS + 1):
            edit = QLineEdit()
            edit.setMaxLength(24)
            title = f"Стол {i}"
            edit.setAccessibleName(title)
            edit.setPlaceholderText("Без названия")
            edit.setEnabled(i <= editor.desks.currentIndex()+1)
            form.addRow(title, edit)
            self.edits[str(i)] = edit
        self.box.addLayout(form)
        self.box.addWidget(label("Выбери количество столов на вкладке «Параметры». "
                                  "Названия отключённых столов сохраняются."))
        self.box.addStretch()
        self.fill(editor.draft)

    def fill(self, cfg):
        for key, edit in self.edits.items():
            edit.setText(cfg["names"][key])

    def value(self):
        return dict(names={k: edit.text() for k, edit in self.edits.items()})


class Input(DraftSection):
    def __init__(self, editor):
        super().__init__(editor, "Мышь и клавиши")
        row = QHBoxLayout()
        row.addWidget(label("Клавиша для перетаскивания", "label"), 1)
        self.drag = combo(["Alt", "Super"], 0)
        self.drag.setAccessibleName("Клавиша для перетаскивания")
        row.addWidget(self.drag)
        self.box.addLayout(row)
        self.hover = QCheckBox("Активировать окно при наведении мыши")
        self.fixed = QCheckBox("Стандартные клавиши окон и столов")
        self.letters = QCheckBox("Включить буквенные сочетания")
        self.box.addWidget(self.hover)
        self.box.addWidget(self.fixed)
        self.box.addWidget(label("Стандартные сочетания включают Alt + Tab, Alt + F4, "
                                  "F9–F11 с Alt, цифры с Alt и стрелки с Super."))
        self.box.addWidget(self.letters)
        self.box.addWidget(label("Alt + Space, Alt + Enter и Alt + Shift + Esc остаются доступны."))
        self.box.addWidget(button("Дополнить свободными Ctrl + Alt", self.extend))
        self.controls = {}
        for action, (title, _, _) in prefs.BINDINGS.items():
            controls = self.controls[action] = shortcuts.controls(action, self.changed)
            row = QHBoxLayout()
            row.addWidget(label(title, "label"), 1)
            for control in controls:
                row.addWidget(control)
            self.box.addLayout(row)
        self.fill(editor.draft)

    def fill(self, cfg):
        self.drag.setCurrentText(cfg["drag"])
        for box, key in ((self.hover, "hover"), (self.fixed, "fixed"), (self.letters, "letters")):
            box.setChecked(cfg[key])
        self.keys = dict(cfg["keys"])
        for action, controls in self.controls.items():
            shortcuts.display(self.keys, action, *controls)

    def value(self):
        return dict(keys=dict(self.keys), fixed=self.fixed.isChecked(), hover=self.hover.isChecked(),
                    letters=self.letters.isChecked(), drag=self.drag.currentText())

    def changed(self, action):
        controls = self.controls[action]
        draft = dict(self.keys)
        draft[action] = shortcuts.binding(self.keys, action, *controls)
        try:
            prefs.validate_shortcuts(draft)
        except ValueError as exc:
            self.status.setText(str(exc))
        else:
            self.keys = draft
            self.status.setText("Сочетание сохранено в черновике." if self.letters.isChecked()
                                else "Включи буквенные сочетания, чтобы использовать назначение.")
        shortcuts.display(self.keys, action, *controls)

    def extend(self):
        self.fill(dict(self.value(), letters=True, keys=prefs.binding_preset(self.keys, "Ctrl+Alt")))
        self.status.setText("Добавлены свободные сочетания. Проверь назначения.")
