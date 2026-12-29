"""Configure the Sway panel from Settings or a draft profile."""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QCheckBox, QDialog, QGridLayout, QHBoxLayout, QVBoxLayout

import atom_profile as prefs
import themes
from profile_widgets import button, label


def narrow():
    return dict(prefs.default_panel(), compact=True, files=False, profiles=False,
                cycle=False, stats=False, date=False)


def edit(parent, cfg):
    dialog = Panel(parent, cfg)
    result = dialog.value() if dialog.exec_() == QDialog.Accepted else None
    dialog.deleteLater()
    return result


class Panel(QDialog):
    def __init__(self, parent, cfg):
        super().__init__(parent)
        self.setWindowTitle("Atom   /   Панель")
        self.resize(668, 462)
        self.mode = prefs.MODES[cfg["mode"]]
        self.boxes = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label("Панель", "h1"), 1)
        top.addWidget(button("Узкое окно", lambda: self.fill(narrow())))
        top.addWidget(button("По умолчанию", lambda: self.fill(prefs.default_panel())))
        root.addLayout(top)
        self.preview = label("", "hint")
        self.preview.setAccessibleName("Пример панели")
        self.preview.setAlignment(Qt.AlignCenter)
        theme = themes.get(cfg["theme"])
        bg = theme.rail if theme else "#10191d"
        fg = theme.accent if theme else cfg["accent"]
        self.preview.setStyleSheet(f"background:{bg}; color:{fg}; padding:9px; border-radius:6px;")
        root.addWidget(self.preview)
        grid = QGridLayout()
        grid.setVerticalSpacing(10)
        fields = {"bottom": "Внизу экрана", "compact": "Высота 28 вместо 34 px", **prefs.PANEL_ITEMS}
        for index, (key, title) in enumerate(fields.items()):
            box = QCheckBox(title)
            self.boxes[key] = box
            box.toggled.connect(self.refresh)
            grid.addWidget(box, index//2, index%2)
        root.addLayout(grid)
        root.addWidget(label("Сними галочку, чтобы освободить место на панели. "
                             "Приложения останутся в меню atom. По щелчку на часы открываются настройки."))
        root.addWidget(label("Без показателей CPU и памяти панель прекращает опрос CPU. "
                             "При нехватке памяти предупреждение появится в любом режиме. "
                             "Заряд батареи остаётся виден на ноутбуках."))
        root.addStretch()
        row = QHBoxLayout()
        row.addWidget(label("Проверь результат перед применением.", "hint"), 1)
        row.addWidget(button("Отмена", self.reject))
        row.addWidget(button("Готово", self.accept, "primary"))
        root.addLayout(row)
        self.fill(cfg["panel"])

    def value(self):
        return {key: box.isChecked() for key, box in self.boxes.items()}

    def fill(self, panel):
        for key, box in self.boxes.items():
            box.setChecked(panel[key])
        self.refresh()

    def refresh(self):
        enabled = self.value()
        items = ["atom ▾"]
        items.extend(prefs.PANEL_ITEMS[k] for k in ("files", "windows", "controls", "profiles") if enabled[k])
        if enabled["cycle"]:
            items.append(self.mode)
        if enabled["stats"]:
            items.append("CPU 8%   2.1 GiB")
        items.append("14.06   18:30" if enabled["date"] else "18:30")
        items.append("Выход")
        if enabled["buttons"]:
            items.append("−   □   ×")
        self.preview.setText("   ".join(items))
