"""Profile library, change preview, and live switching for Atom."""
from html import escape
import json
import re
from pathlib import Path
import time

from PyQt5.QtCore import Qt, QThread, QSize, QProcess, QTimer
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget,
                             QListWidgetItem, QMessageBox, QPlainTextEdit, QScrollArea, QShortcut, QSizePolicy,
                             QVBoxLayout, QWidget)

import atom_profile as prefs
import presets
import profile_start
from profile_trial import SECONDS
from profile_editor import Editor
from profile_widgets import label, button

CAPTIONS = {
    "developer": "Тайлинг для работы с кодом. В автозапуске терминал и доступный редактор.",
    "gaming": "Меньше фоновых обновлений Atom. Срочные уведомления остаются видны.",
    "daily": "Свободные окна и автоматическая экономия при питании от батареи.",
    "current": "Сохранённые настройки Atom. Создай свой профиль или перенеси их в файл.",
    "previous": "Настройки перед последним изменением. Можно вернуть их без выхода из Atom.",
}


class Heading(QLabel):
    """Keep long user names readable without stretching the preview pane."""
    def __init__(self, name=""):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setObjectName("h1")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.set_name(name)

    def set_name(self, name):
        self.setAccessibleName(name)
        self.setToolTip(escape(name))
        self.elide()

    def elide(self):
        self.setText(self.fontMetrics().elidedText(self.accessibleName(), Qt.ElideRight,
                                                   self.contentsRect().width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.elide()


class Apply(QThread):
    def __init__(self, owner, preset, expected, start):
        super().__init__(owner)
        self.preset, self.expected, self.start_now = preset, expected, start
        self.error = ""
        self.notes = []

    def run(self):
        try:
            self.notes = profile_start.activate(self.preset, self.expected, self.start_now)
        except (OSError, ValueError) as err:
            self.error = str(err)


class Confirm(QDialog):
    def __init__(self, owner, preset, base):
        super().__init__(owner)
        self.setWindowTitle("Atom   /   Проверка профиля")
        self.resize(564, 460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(12)
        layout.addWidget(Heading(preset.name))
        live = bool(prefs.runtime())
        message = ("Открытые программы продолжат работу. Проверь изменения перед переключением."
                   if live else "Настройки вступят в силу при следующем входе в Atom.")
        layout.addWidget(label(message, "hint"))
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlainText(presets.detail(preset, base) or "Эти параметры уже сохранены.")
        layout.addWidget(self.details)
        self.preview = QCheckBox(f"Проверить настройки {SECONDS} секунд с автоматическим возвратом")
        has_trial = live and any(value != base[k] for k, value in preset.settings.items()
                                 if k not in ("startup", "welcome", "quiet"))
        self.preview.setVisible(has_trial)
        self.preview.setChecked(has_trial and any(preset.settings.get(k, base[k]) != base[k]
                                                for k in presets.GROUPS["input"][1]))
        self.preview.setToolTip("При отмене или без ответа вернутся прежние настройки. "
                                "Уведомления и автозапуск изменятся только после подтверждения.")
        layout.addWidget(self.preview)
        self.launch = QCheckBox("Открыть программы из автозапуска сейчас")
        has_apps = bool(preset.settings.get("startup"))
        if has_apps:
            self.details.appendPlainText("\nПри каждом входе в Atom будут запускаться\n"
                                         + presets.describe("startup", preset.settings))
        self.details.verticalScrollBar().setValue(0)
        self.launch.setVisible(live and has_apps and not prefs.temporary_profile())
        layout.addWidget(self.launch)
        row = QHBoxLayout()
        row.addStretch()
        cancel = button("Отмена", self.reject)
        row.addWidget(cancel)
        submit = button("Сохранить для входа", self.accept, "primary")
        if live:
            submit.setText("Проверить" if self.preview.isChecked() else "Применить")
            self.preview.toggled.connect(lambda on: submit.setText("Проверить" if on else "Применить"))
        row.addWidget(submit)
        layout.addLayout(row)
        cancel.setDefault(True)
        cancel.setFocus()


class Countdown(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.setWindowTitle("Atom   /   Проверка настроек")
        self.setMinimumWidth(390)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(12)
        box.addWidget(label("Оставить настройки?", "h1"))
        self.note = label("", "hint")
        box.addWidget(self.note)
        row = QHBoxLayout()
        cancel = button("Вернуть сейчас", self.reject)
        row.addWidget(cancel)
        row.addWidget(button("Оставить", self.accept, "primary"))
        box.addLayout(row)
        cancel.setDefault(True)
        cancel.setFocus()
        self.deadline = time.monotonic() + SECONDS
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(250)
        self.tick()

    def tick(self):
        left = self.deadline - time.monotonic()
        if left <= 0:
            self.reject()
        else:
            self.note.setText(f"Автоматический возврат через {int(left)+1} с.")


class Profiles(QWidget):
    def __init__(self, requested=None):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("atom   /   Профили")
        self.resize(850, 592)
        self.setMinimumSize(568, 426)
        self.job = None
        self.countdown = None
        self.items = {}
        self.base = None
        self.saved = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 15)
        root.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label("Профили", "h1"), 1)
        top.addWidget(button("Обновить", self.reload))
        top.addWidget(button("Импорт", self.load_file))
        self.new = button("+ Создать", lambda: self.edit("new"), "primary")
        top.addWidget(self.new)
        root.addLayout(top)
        content = QHBoxLayout()
        content.setSpacing(14)
        root.addLayout(content, 1)
        left = QVBoxLayout()
        left.addWidget(label("ВЫБОР ПРОФИЛЯ", "caption"))
        self.listing = QListWidget()
        self.listing.setObjectName("profileList")
        self.listing.setAccessibleName("Выбор профиля")
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.listing.setTextElideMode(Qt.ElideRight)
        self.listing.setMinimumWidth(146)
        self.listing.setMaximumWidth(228)
        self.listing.currentRowChanged.connect(self.selection)
        left.addWidget(self.listing)
        self.delete = button("Удалить", self.remove, "remove")
        left.addWidget(self.delete)
        content.addLayout(left, 1)
        right = QVBoxLayout()
        right.setSpacing(9)
        content.addLayout(right, 3)
        self.title = Heading()
        self.summary = label("", "hint")
        right.addWidget(self.title)
        right.addWidget(self.summary)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        right.addWidget(self.scroll, 1)
        actions = QHBoxLayout()
        self.edit_btn = button("Изменить", lambda: self.edit("edit"))
        self.copy = button("Копия", lambda: self.edit("copy"))
        self.export = button("Экспорт", self.export_file)
        for widget in (self.edit_btn, self.copy, self.export):
            actions.addWidget(widget)
        right.addLayout(actions)
        self.apply = button("Применить", self.confirm, "primary")
        right.addWidget(self.apply)
        self.status = label()
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.status)
        QShortcut(QKeySequence(Qt.Key_F5), self, activated=self.reload)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self.close)
        QShortcut(QKeySequence(Qt.Key_Return), self, activated=self.confirm)
        QShortcut(QKeySequence.New, self, activated=lambda: self.edit("new"))
        self.reload(requested)
        if requested and requested not in self.items and self.items:
            self.reload("current")
            self.status.setText("Профиль исчез из списка. Проверь доступные варианты.")
        self.listing.setFocus()

    def key(self):
        item = self.listing.currentItem()
        return item.data(Qt.UserRole) if item else None

    def reload(self, requested=None):
        target = requested or self.key()
        try:
            self.base = prefs.load()
            self.saved, errors = presets.library()
        except (ValueError, OSError) as exc:
            self.status.setText(str(exc))
            return
        self.items = {"current": presets.capture("Текущие", self.base),
                      **presets.templates(), **self.saved}
        try:
            previous = prefs.read_profile(prefs.backup_path())
            if previous != self.base:
                self.items["previous"] = presets.capture("До изменения", previous)
        except FileNotFoundError:
            pass
        except (ValueError, OSError):
            errors.append("previous.json")
        self.listing.blockSignals(True)
        self.listing.clear()
        selected = 1
        for key, preset in self.items.items():
            same = (key not in ("current", "previous") and preset.overlay(self.base) == self.base)
            item = QListWidgetItem(("✓   " if same else "") + preset.name)
            if same and not target:
                target = key
            item.setSizeHint(QSize(0, 40))
            item.setData(Qt.UserRole, key)
            item.setToolTip(escape(preset.name))
            if key == target:
                selected = self.listing.count()
            self.listing.addItem(item)
        self.listing.setCurrentRow(selected)
        self.listing.blockSignals(False)
        self.selection()
        if errors:
            self.status.setText("Нечитаемых файлов пропущено · " + str(len(errors)))

    def selection(self):
        key = self.key()
        if key not in self.items:
            return
        preset = self.items[key]
        self.title.set_name(preset.name)
        caption = CAPTIONS.get(key, "Мой профиль · цветом выделены изменяемые параметры.")
        if key == "developer" and len(preset.settings["startup"]) == 1:
            caption = "Тайлинг и терминал. Редактор можно добавить в своей копии."
        self.summary.setText(caption)
        self.edit_btn.setVisible(key in self.saved)
        self.delete.setEnabled(key in self.saved)
        self.copy.setText("Создать копию" if key not in self.saved else "Копия")
        pane = QFrame()
        pane.setObjectName("profilePreview")
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(12)
        count = 0
        for title, before, after, changed in presets.diff(preset, self.base):
            row = QHBoxLayout()
            row.setSpacing(12)
            field = label(title, "label")
            field.setMinimumWidth(92)
            row.addWidget(field, 2)
            # A long desktop ID must not push the entire value column off screen.
            display = re.sub(r"(\S{14})(?=\S)", r"\1" + "\u200b", after)
            value = label(display, "hint" if changed else "dim")
            value.setAccessibleName(after)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            row.addWidget(value, 3)
            layout.addLayout(row)
            count += int(changed)
        layout.addStretch()
        self.scroll.setWidget(pane)
        self.scroll.verticalScrollBar().setValue(0)
        live = bool(prefs.runtime())
        self.apply.setText("Применить" if live else "Сохранить для следующего входа")
        self.apply.setEnabled(key != "current" and bool(count or live and
                              (preset.settings.get("startup") or "quiet" in preset.settings)))
        if prefs.temporary_profile():
            self.status.setText("Временный сеанс · профили исчезнут после выхода. Автозапуск отключён.")
        elif key == "current":
            self.status.setText("Используются сохранённые значения. Сначала примени незавершённые правки в настройках.")
        else:
            self.status.setText(f"Изменения в разделах · {count}. Остальные настройки сохранятся."
                                if count else "✓   Параметры совпадают с сохранёнными.")

    def edit(self, action):
        key = self.key()
        if self.job or key not in self.items:
            return
        preset = self.items[key]
        if action == "new":
            preset = presets.capture("Мой профиль", self.base)
        ident = key if action == "edit" and key in self.saved else None
        dialog = Editor(self, self.base, preset, ident, copy=action == "copy")
        self.finish_editor(dialog)

    def finish_editor(self, dialog):
        if dialog.exec_() == QDialog.Accepted:
            self.reload(dialog.saved)
            self.status.setText("Профиль сохранён. Для переключения нажми кнопку применения.")
        dialog.deleteLater()

    def remove(self):
        key = self.key()
        if key not in self.saved:
            return
        if QMessageBox.question(self, "Удалить профиль?", "Удалить выбранный профиль из списка? "
                                "Текущие настройки и открытые программы сохранятся.",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            presets.remove(key, self.saved[key])
            self.reload("current")
        except (ValueError, OSError) as exc:
            self.status.setText(str(exc))

    def export_file(self):
        preset = self.items.get(self.key())
        if not preset:
            return
        filename, _ = QFileDialog.getSaveFileName(self, "Экспорт профиля", "atom-profile.json",
                                                  "Профили Atom (*.json)", options=QFileDialog.DontUseNativeDialog)
        if not filename:
            return
        try:
            presets.export(preset, filename)
            self.status.setText("Профиль экспортирован в " + filename)
        except (ValueError, OSError) as exc:
            self.status.setText(str(exc))

    def load_file(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Импорт профиля", str(Path.home()),
                                                  "Профили Atom (*.json)", options=QFileDialog.DontUseNativeDialog)
        if not filename:
            return
        try:
            preset = presets.read(filename)
        except (ValueError, OSError) as exc:
            self.status.setText(str(exc))
            return
        duplicate = any(p.name.casefold() == preset.name.casefold() for p in self.items.values())
        self.finish_editor(Editor(self, self.base, preset, importing=True, copy=duplicate))

    def confirm(self):
        key = self.key()
        if self.job or key not in self.items or not self.apply.isEnabled():
            return
        preset = self.items[key]
        dialog = Confirm(self, preset, self.base)
        approved = dialog.exec_() == QDialog.Accepted
        start = dialog.launch.isChecked()
        preview = dialog.preview.isChecked()
        dialog.deleteLater()
        if not approved:
            return
        if preview:
            self.begin_trial(preset, start)
            return
        self.job = Apply(self, preset, self.base, start)
        self.job.finished.connect(self.finished)
        self.setEnabled(False)
        self.status.setText("Применяю настройки…")
        self.job.start()

    def begin_trial(self, preset, start):
        payload = json.dumps([self.base, preset.name, preset.settings, start], ensure_ascii=False)
        self.trial_result = None
        proc = self.job = QProcess(self)
        proc.started.connect(lambda: proc.write((payload + "\n").encode("utf-8")))
        proc.readyReadStandardOutput.connect(self.trial_output)
        proc.errorOccurred.connect(self.trial_error)
        proc.finished.connect(self.trial_finished)
        self.status.setText("Запускаю временную проверку…")
        self.setEnabled(False)
        proc.start("/usr/bin/python3", [str(Path(__file__).with_name("profile_trial.py"))])

    def trial_output(self):
        while self.job and self.job.canReadLine():
            line = bytes(self.job.readLine()).strip()
            if line == b"READY" and self.countdown is None:
                self.setEnabled(True)
                self.countdown = Countdown(self)
                self.countdown.finished.connect(self.answer_trial)
                self.countdown.open()
            elif line:
                try:
                    self.trial_result = json.loads(line)
                except ValueError:
                    self.trial_result = None

    def answer_trial(self, result):
        dialog = self.countdown
        self.countdown = None
        dialog.timer.stop()
        dialog.deleteLater()
        if self.job and self.job.state() == QProcess.Running:
            self.setEnabled(False)
            self.job.write(b"Y" if result == QDialog.Accepted else b"N")
            self.job.closeWriteChannel()

    def trial_error(self, code):
        if code == QProcess.FailedToStart:
            self.trial_finished(1, QProcess.CrashExit)

    def trial_finished(self, code, status):
        self.trial_output()
        proc = self.job
        self.job = None
        if self.countdown:
            self.countdown.reject()
        self.setEnabled(True)
        self.reload("current" if self.key() == "previous" else None)
        if code or status != QProcess.NormalExit or self.trial_result is None:
            error = bytes(proc.readAllStandardError()).decode(errors="replace").strip()
            self.status.setText(error[-240:] or "Проверка прервана. Проверь настройки сеанса.")
        else:
            kept, notes = self.trial_result
            from main import style
            style(self.base)
            result = "Профиль применён" if kept else "Возвращены прежние настройки"
            self.status.setText(" · ".join([result] + notes))
        proc.deleteLater()

    def finished(self):
        job = self.job
        self.job = None
        job.deleteLater()
        self.setEnabled(True)
        self.reload("current" if self.key() == "previous" else None)
        if job.error:
            self.status.setText(job.error)
            return
        from main import style
        style(self.base)
        text = "Профиль применён" if prefs.runtime() else "Сохранено для следующего входа"
        self.status.setText(" · ".join([text] + job.notes))

    def closeEvent(self, event):
        if self.job:
            if self.countdown:
                self.countdown.reject()
            event.ignore()
        else:
            event.accept()
