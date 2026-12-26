"""Small Linux process and session monitor. Only samples while open."""
import os
from pathlib import Path
import shutil
from PyQt5.QtCore import QThread, QTimer, Qt, pyqtSignal
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QTableWidget, QTableWidgetItem, QHeaderView, QLineEdit)


def kib(data):
    result = {}
    for line in data.splitlines():
        field, _, value = line.partition(":")
        if value.strip().endswith(" kB"):
            result[field] = int(value.split()[0])
    return result


def snapshot(proc=Path("/proc")):
    mem = kib((proc/"meminfo").read_text())
    rows = []
    for path in proc.iterdir():
        if not path.name.isdecimal():
            continue
        try:
            status = (path/"status").read_text(errors="replace")
            name = status.splitlines()[0].partition(":")[2].strip()
            rss = kib(status).get("VmRSS", 0)
            rows.append((int(path.name), name, rss))
        except (OSError, ValueError, IndexError):
            continue  # process vanished or its information isn't available
    disk = shutil.disk_usage(Path.home())
    return mem, disk, sorted(rows, key=lambda x: -x[2])


class Sampler(QThread):
    result = pyqtSignal(object)

    def run(self):
        try:
            self.result.emit(snapshot())
        except (OSError, ValueError) as err:
            self.result.emit(str(err))


class Monitor(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("atom   /   Монитор системы")
        self.resize(690, 520)
        self.rows = []
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 16)
        box.setSpacing(12)
        top = QHBoxLayout()
        heading = QLabel("Монитор системы")
        heading.setObjectName("h1")
        top.addWidget(heading)
        top.addStretch()
        self.toggle = QPushButton("Пауза")
        self.toggle.clicked.connect(self.pause)
        top.addWidget(self.toggle)
        box.addLayout(top)
        self.summary = QLabel("Чтение показателей…")
        self.summary.setObjectName("hint")
        self.summary.setWordWrap(True)
        box.addWidget(self.summary)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Имя процесса или PID")
        self.search.textChanged.connect(self.render)
        box.addWidget(self.search)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["PID", "Процесс", "RAM · МиБ"])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.sortItems(2, Qt.DescendingOrder)
        box.addWidget(self.table)
        self.note = QLabel()
        self.note.setObjectName("dim")
        box.addWidget(self.note)
        self.sampler = Sampler(self)
        self.sampler.result.connect(self.update_data)
        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self.sample)
        self.timer.start()
        self.sample()

    def sample(self):
        if not self.sampler.isRunning():
            self.sampler.start()

    def update_data(self, data):
        if isinstance(data, str):
            self.summary.setText(data)
            return
        mem, disk, self.rows = data
        total = mem.get("MemTotal", 0)
        used = total - mem.get("MemAvailable", 0)
        swap = mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)
        self.summary.setText(f"RAM   {used/2**20:.1f} / {total/2**20:.1f} ГиБ     ·     "
                             f"Swap   {swap/2**20:.1f} ГиБ     ·     Свободно   {disk.free/2**30:.1f} ГиБ")
        self.render()

    def render(self):
        query = self.search.text().casefold()
        table = self.table
        filtered = [r for r in self.rows if query in r[1].casefold() or query in str(r[0])]
        scroll = table.verticalScrollBar().value()
        current = table.item(table.currentRow(), 0)
        pid = current.data(Qt.DisplayRole) if current else None
        table.setUpdatesEnabled(False)
        table.setSortingEnabled(False)
        table.clearSelection()
        table.setRowCount(len(filtered))
        for i, (number, name, rss) in enumerate(filtered):
            for col, value in enumerate((number, name, round(rss/1024, 1))):
                item = QTableWidgetItem()
                item.setData(Qt.DisplayRole, value)
                table.setItem(i, col, item)
            if number == pid:
                table.selectRow(i)
        table.setSortingEnabled(True)
        table.verticalScrollBar().setValue(scroll)
        table.setUpdatesEnabled(True)
        self.note.setText(f"Показано {len(filtered)} из {len(self.rows)}   ·   Память процесса по RSS   ·   Обновление раз в 3 с")

    def pause(self):
        if self.timer.isActive():
            self.timer.stop()
            self.toggle.setText("Продолжить")
        else:
            self.timer.start()
            self.toggle.setText("Пауза")
            self.sample()

    def closeEvent(self, event):
        self.timer.stop()
        self.sampler.wait()
        event.accept()
