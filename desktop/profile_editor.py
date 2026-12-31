"""Profile editor. Only selected sections are written to portable files."""
from copy import deepcopy

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout,
                             QLineEdit, QListWidget, QListWidgetItem, QScrollArea,
                             QTabWidget, QVBoxLayout, QWidget)

import atom_profile as prefs
import presets
import themes
import terminal_ui
import profile_start
from placement import Placement
from profile_widgets import button, combo, label
from profile_controls import Input, Names


class Editor(QDialog):
    def __init__(self, parent, base, preset, ident=None, importing=False, copy=False):
        super().__init__(parent)
        self.resize(614, 568)
        self.setWindowTitle("Atom   /   Профиль")
        self.base, self.original, self.ident = base, preset, ident
        self.draft = preset.overlay(base)
        self.choices = {}
        self.saved = None
        self.entries = deepcopy(self.draft["startup"])
        self.app_names = dict(presets.BUILTIN_APPS)
        self.catalog_loaded = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)
        heading = "Импорт профиля" if importing else "Изменить профиль" if ident else "Новый профиль"
        layout.addWidget(label(heading, "h1"))
        self.name = QLineEdit()
        self.name.setMaxLength(40)
        self.name.setPlaceholderText("Название профиля")
        self.name.setAccessibleName("Название профиля")
        self.name.setText((preset.name[:31] + " · копия") if copy else preset.name)
        self.name.selectAll()
        self.name.setFocus()
        layout.addWidget(self.name)
        self.setMinimumSize(478, 390)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        sections = self.page("Разделы")
        sections.addWidget(label("Отмеченные разделы заменят текущие настройки при переключении. "
                                 "Остальные сохранятся.", "hint"))
        for key, (title, _) in presets.GROUPS.items():
            box = QCheckBox(title)
            box.setChecked(key in preset.groups() and not (importing and key == "startup"))
            self.choices[key] = box
            sections.addWidget(box)
        if importing and preset.settings.get("startup"):
            sections.addWidget(label("Автозапуск из файла выключен. Проверь программы на вкладке "
                                     "«Автозапуск» и отметь раздел, если доверяешь им.", "hint"))
        sections.addStretch()
        self.options()
        self.startup()
        self.placement = Placement(self, self.page("По столам"))
        self.tabs.currentChanged.connect(self.load_apps)
        for checkbox in self.choices.values():
            checkbox.toggled.connect(self.sync)
        self.sync()
        self.note = label("")
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(button("Отмена", self.reject))
        buttons.addWidget(button("Сохранить профиль", self.save, "primary"))
        layout.addLayout(buttons)

    def page(self, name):
        pane = QWidget()
        box = QVBoxLayout(pane)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        pane.setObjectName("root")
        scroll.setWidget(pane)
        self.tabs.addTab(scroll, name)
        return box

    def options(self):
        box = self.page("Параметры")
        form = QFormLayout()
        form.setVerticalSpacing(9)
        cfg = self.draft
        self.mode = combo(prefs.MODES, cfg["mode"])
        self.gap = combo([f"{i} px" for i in range(33)], cfg["gap"])
        self.gap.setAccessibleName("Отступ между окнами")
        windows = QHBoxLayout()
        windows.setSpacing(8)
        windows.addWidget(self.mode, 1)
        windows.addWidget(self.gap)
        form.addRow("Окна и отступ", windows)
        self.theme = combo(list(themes.NAMES.values()), list(themes.NAMES).index(cfg["theme"]))
        self.theme.currentIndexChanged.connect(self.sync)
        form.addRow("Палитра", self.theme)
        self.scene = combo(prefs.SCENES, cfg["scene"])
        self.color = combo(("Мята", "Голубой", "Сирень", "Песок", "Коралл", "Серый"),
                           prefs.ACCENTS.index(cfg["accent"]))
        appearance = QHBoxLayout()
        appearance.setSpacing(8)
        appearance.addWidget(self.scene)
        appearance.addWidget(self.color)
        form.addRow("Для классики", appearance)
        self.panel = button("Настроить панель…", self.edit_panel)
        form.addRow("Панель", self.panel)
        self.terminal = terminal_ui.Options(cfg["terminal"])
        form.addRow("Терминал", self.terminal)
        self.power = combo(presets.POWER, cfg["power"])
        form.addRow("Панель и монитор", self.power)
        self.pause_monitor = QCheckBox("Ставить монитор на паузу в фоне")
        self.pause_monitor.setChecked(cfg["pause_monitor"])
        form.addRow("", self.pause_monitor)
        self.quiet = combo(list(presets.QUIET.values()), list(presets.QUIET).index(cfg["quiet"]))
        form.addRow("Уведомления", self.quiet)
        self.welcome = QCheckBox("Открывать настройки при входе")
        self.welcome.setChecked(cfg["welcome"])
        form.addRow("Старт Atom", self.welcome)
        self.desks = combo([str(i) for i in range(1, prefs.MAX_DESKS+1)], cfg["desks"]-1)
        self.desks.setAccessibleName("Количество рабочих столов")
        self.names = button("Названия…", lambda: self.section("desktops"))
        desktops = QHBoxLayout()
        desktops.setSpacing(8)
        desktops.addWidget(self.desks)
        desktops.addWidget(self.names)
        form.addRow("Рабочие столы", desktops)
        self.keys = button("Настроить…", lambda: self.section("input"))
        form.addRow("Мышь и клавиши", self.keys)
        box.addLayout(form)
        box.addWidget(label("Недоступные разделы можно включить на первой вкладке. "
                            "Названия столов появятся и на вкладке «По столам»."))
        box.addStretch()
        self.fields = {"panel": [self.panel], "windows": [self.mode, self.gap], "appearance": [self.theme],
                       "resources": [self.power, self.pause_monitor], "notifications": [self.quiet],
                       "input": [self.keys], "desktops": [self.desks, self.names],
                       "welcome": [self.welcome], "terminal": [self.terminal]}

    def edit_panel(self):
        from panel import edit
        result = edit(self, dict(self.draft, mode=self.mode.currentIndex(),
                                 theme=list(themes.NAMES)[self.theme.currentIndex()]))
        if result is not None:
            self.draft["panel"] = result
            self.note.setText("Панель изменена в черновике. Сохрани профиль.")

    def section(self, key):
        dialog = (Names if key == "desktops" else Input)(self)
        if dialog.exec_() == QDialog.Accepted:
            self.draft.update(dialog.data)
            if key == "desktops":
                self.placement.sync()
            self.note.setText("Изменён раздел «" + presets.GROUPS[key][0] + "». Сохрани профиль.")
        dialog.deleteLater()

    def startup(self):
        box = self.page("Автозапуск")
        self.autostart = QCheckBox("Включить раздел автозапуска")
        self.autostart.toggled.connect(self.choices["startup"].setChecked)
        box.addWidget(self.autostart)
        self.apps = QListWidget()
        self.apps.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.apps.setTextElideMode(Qt.ElideMiddle)
        self.apps.setMinimumHeight(85)
        box.addWidget(self.apps)
        row = QHBoxLayout()
        self.picker = QComboBox()
        self.picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.picker.setMinimumContentsLength(12)
        row.addWidget(self.picker, 1)
        self.add = button("Добавить", self.append)
        self.remove = button("Убрать", self.drop)
        row.addWidget(self.add)
        row.addWidget(self.remove)
        box.addLayout(row)
        self.background = QCheckBox("Понизить приоритет выбранной программы")
        self.background.clicked.connect(self.priority)
        box.addWidget(self.background)
        box.addWidget(label("До 12 программ при входе в Atom. Пустой список отключает автозапуск. "
                            "Фоновый запуск добавляет 10 к nice нового процесса. Уже работающие "
                            "и запускаемые через D-Bus приложения могут сохранить свой приоритет."))
        self.apps.currentRowChanged.connect(self.selection)
        self.refresh_apps()

    def load_apps(self, index):
        if index == 3:
            self.placement.discover()
        if index != 2 or self.catalog_loaded:
            return
        self.catalog_loaded = True
        self.app_names.update({key: entry.get_display_name()
                               for key, entry in profile_start.applications().items()})
        for key, name in sorted(self.app_names.items(), key=lambda item: item[1].casefold()):
            self.picker.addItem(name, key)
            self.picker.setItemData(self.picker.count()-1, key, Qt.ToolTipRole)
        self.refresh_apps()

    def sync(self):
        for field in (self.scene, self.color):
            field.setEnabled(self.choices["appearance"].isChecked() and self.theme.currentIndex() == 0)
        for key, fields in self.fields.items():
            for field in fields:
                field.setEnabled(self.choices[key].isChecked())
        on = self.choices["startup"].isChecked()
        self.autostart.setChecked(on)
        for field in (self.picker, self.apps, self.add):
            field.setEnabled(on)
        self.selection()

    def refresh_apps(self, selected=0):
        self.apps.clear()
        for row in self.entries:
            key = row["app"]
            name = self.app_names.get(key, key + " · не найдено")
            if row["background"]:
                name += "   ·   фон"
            item = QListWidgetItem(name)
            item.setData(Qt.AccessibleDescriptionRole, key)
            item.setToolTip(key)
            self.apps.addItem(item)
        self.apps.setCurrentRow(min(selected, len(self.entries)-1))
        self.selection()

    def selection(self):
        index = self.apps.currentRow()
        valid = index >= 0 and self.choices["startup"].isChecked()
        self.background.setEnabled(valid)
        self.remove.setEnabled(valid)
        self.background.setChecked(self.entries[index]["background"] if valid else False)

    def append(self):
        rows = self.entries + [dict(app=self.picker.currentData(), background=False)]
        try:
            prefs.validate_startup(rows)
        except ValueError as exc:
            self.note.setText(str(exc))
            return
        self.note.clear()
        self.entries = rows
        self.refresh_apps(len(rows)-1)

    def drop(self):
        index = self.apps.currentRow()
        if index >= 0:
            self.entries.pop(index)
            self.refresh_apps(index)
            self.note.clear()

    def priority(self, enabled):
        index = self.apps.currentRow()
        if index >= 0:
            self.entries[index]["background"] = enabled
            self.refresh_apps(index)

    def value(self):
        cfg = dict(self.draft, mode=self.mode.currentIndex(), gap=self.gap.currentIndex(),
                   terminal=self.terminal.value(),
                   power=self.power.currentIndex(), pause_monitor=self.pause_monitor.isChecked(),
                   scene=self.scene.currentIndex(), theme=list(themes.NAMES)[self.theme.currentIndex()],
                   accent=prefs.ACCENTS[self.color.currentIndex()], desks=self.desks.currentIndex()+1,
                   welcome=self.welcome.isChecked(), startup=self.entries, placement=self.placement.rules,
                   quiet=list(presets.QUIET)[self.quiet.currentIndex()])
        return presets.capture(self.name.text().strip(), cfg,
                               (key for key, box in self.choices.items() if box.isChecked()))

    def save(self):
        try:
            self.saved = presets.store(self.value(), self.ident, self.original)
        except (ValueError, OSError) as exc:
            self.note.setText(str(exc))
            return
        self.accept()
