"""Small Linux process and session monitor. Only samples while open."""
from pathlib import Path
import shutil
import time
import atom_profile as prefs
import processes
from PyQt5.QtCore import QAbstractTableModel, QModelIndex, QEvent, QThread, QTimer, Qt, pyqtSignal
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QTableView, QHeaderView, QLineEdit, QMessageBox)


def kib(data):
    result = {}
    for line in data.splitlines():
        field, _, value = line.partition(":")
        if value.strip().endswith(" kB"):
            result[field] = int(value.split()[0])
    return result


def batteries(root=Path("/sys/class/power_supply")):
    # Drivers may expose either power in µW or current and voltage in µA and µV.
    def read(field):
        try:
            return (battery/field).read_text().strip()
        except OSError:
            return ""

    def number(field):
        try:
            return abs(int(read(field)))
        except ValueError:
            return 0

    try:
        supplies = sorted(root.iterdir())
    except OSError:
        return
    for battery in supplies:
        if read("type") != "Battery" or read("scope") == "Device" or read("present") == "0":
            continue
        status = read("status")
        capacity = read("capacity")
        if not capacity.isdecimal() or int(capacity) > 100:
            continue
        label = f"{battery.name}   {capacity}%"
        if status == "Discharging":
            power = number("power_now") / 1e6
            if not power:
                power = number("current_now") * number("voltage_now") / 1e12
            label += f"   ·   Разряд {power:.1f} Вт" if power else "   ·   Разряд"
        elif status == "Charging":
            label += "   ·   Зарядка"
        yield label


def process_fields(status):
    """Read only the three fields we display from a /proc/PID/status snapshot."""
    def kb(field):
        pos = status.find(field)
        if pos < 0:
            return 0  # Kernel threads have no userspace mapping.
        start = pos + len(field)
        end = status.find(b"\n", start)
        parts = status[start:end if end >= 0 else None].split()
        if len(parts) != 2 or parts[1] != b"kB":
            return 0
        return int(parts[0])

    name = status.split(b"\n", 1)[0]
    if not name.startswith(b"Name:"):
        raise ValueError("Нет имени процесса")
    return name[5:].strip().decode(errors="replace"), kb(b"\nVmRSS:"), kb(b"\nVmSwap:")


def snapshot(proc=Path("/proc"), details=False):
    mem = kib((proc/"meminfo").read_text())
    if details:
        mem["batteries"] = "      ".join(batteries())
    rows = []
    for path in proc.iterdir():
        if not path.name.isdecimal():
            continue
        try:
            name, rss, swap = process_fields((path/"status").read_bytes())
            row = (int(path.name), name, rss)
            if details:
                row += (swap, processes.proc_stat(path))
            rows.append(row)
        except (OSError, ValueError, IndexError):
            continue  # process vanished or its information isn't available
    disk = shutil.disk_usage(Path.home())
    return mem, disk, sorted(rows, key=lambda x: -x[2])


class Sampler(QThread):
    result = pyqtSignal(int, object)
    generation = 0

    def run(self):
        try:
            self.result.emit(self.generation, snapshot(details=True))
        except (OSError, ValueError) as err:
            self.result.emit(self.generation, str(err))


class ProcessTable(QAbstractTableModel):
    """Keep tuples for the current snapshot. Qt requests only visible cells."""
    headers = ("PID", "Процесс", "RAM · МиБ", "Swap · МиБ", "CPU · %", "Nice")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role):
        if orientation == Qt.Horizontal and 0 <= section < len(self.headers):
            if role == Qt.DisplayRole:
                return self.headers[section]
            if role == Qt.ToolTipRole:
                if section == 4:
                    return "100% = одно полностью занятое ядро. Нужны два замера."
                if section == 5:
                    return "Чем больше число, тем ниже приоритет основного потока."

    def data(self, index, role):
        if not index.isValid() or not 0 <= index.row() < len(self.rows):
            return None
        row = self.rows[index.row()]
        if role == Qt.DisplayRole:
            value = row[index.column()]
            return "—" if value is None else value
        if role == Qt.UserRole:
            return row[0], row[6]

    def replace(self, rows, query, column, order):
        query = query.strip().casefold()
        visible = [r for r in rows if not query or query in r[1].casefold() or query in str(r[0])]
        reverse = order == Qt.DescendingOrder

        def key(row):
            value = row[column]
            if value is None:  # CPU without a baseline always comes last.
                return float("-inf") if reverse else float("inf")
            return value.casefold() if column == 1 else value

        visible.sort(key=key, reverse=reverse)
        self.beginResetModel()
        self.rows = visible
        self.endResetModel()


class Monitor(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("atom   /   Монитор системы")
        self.resize(780, 552)
        self.previous = {}
        self.last = 0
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
        self.toggle.setToolTip("Приостановить опрос. После продолжения CPU появится со второго замера.")
        top.addWidget(self.toggle)
        box.addLayout(top)
        self.summary = QLabel("Чтение показателей…")
        self.summary.setObjectName("hint")
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setWordWrap(True)
        box.addWidget(self.summary)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Имя процесса или PID")
        self.search.textChanged.connect(self.render)
        box.addWidget(self.search)
        self.table = QTableView()
        self.table.setObjectName("processes")
        self.table.setAccessibleName("Процессы системы")
        self.model = ProcessTable(self)
        self.table.setModel(self.model)
        self.table.setShowGrid(False)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.setColumnWidth(0, 76)
        self.table.setColumnWidth(3, 112)
        self.table.setColumnWidth(5, 65)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setEditTriggers(QTableView.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(2, Qt.DescendingOrder)
        header.sortIndicatorChanged.connect(self.render)
        box.addWidget(self.table)
        self.note = QLabel()
        self.note.setObjectName("dim")
        self.note.setWordWrap(True)
        box.addWidget(self.note)
        tools = QHBoxLayout()
        self.lower = QPushButton("Снизить приоритет")
        self.lower.clicked.connect(lambda: self.control(True))
        self.end = QPushButton("Завершить…")
        self.end.clicked.connect(lambda: self.control(False))
        tools.addStretch()
        tools.addWidget(self.lower)
        tools.addWidget(self.end)
        box.addLayout(tools)
        self.table.selectionModel().selectionChanged.connect(self.selection)
        self.selection()
        self.auto_paused = False
        self.generation = 0
        self.sampler = Sampler(self)
        self.sampler.result.connect(self.received)
        self.sampler.finished.connect(self.finished)
        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self.sample)
        self.timer.start()
        self.sample()

    def sample(self):
        directory = prefs.runtime()
        try:
            slow = directory and (directory/"slow").read_text().strip() == "1"
        except OSError:
            slow = False
        interval = 8000 if slow else 3000
        if self.timer.interval() != interval:
            self.timer.setInterval(interval)
        try:
            inactive = (directory and not self.isActiveWindow()
                        and prefs.read_profile(directory/"active.json")["pause_monitor"])
        except (OSError, ValueError):
            inactive = False
        if inactive:
            if not self.auto_paused:
                self.auto_paused = True
                self.generation += 1
                self.note.setText("Фоновая пауза · выбери это окно, чтобы возобновить сбор данных.")
            return
        if self.auto_paused:
            # Drop the old CPU baseline so the first sample after resuming does not
            # report an average for the whole time the monitor was in the background.
            self.previous.clear()
            self.auto_paused = False
        if not self.sampler.isRunning():
            self.sampler.generation = self.generation
            self.sampler.start()

    def finished(self):
        if self.sampler.generation != self.generation and self.timer.isActive() and not self.auto_paused:
            self.sample()

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() == QEvent.ActivationChange and self.isActiveWindow()
                and getattr(self, "auto_paused", False) and self.timer.isActive()):
            self.sample()

    def received(self, generation, data):
        # A queued sample can finish after the user has pressed Pause.
        if generation == self.generation and self.timer.isActive() and not self.auto_paused:
            self.update_data(data)

    def update_data(self, data):
        if isinstance(data, str):
            self.summary.setText(data)
            return
        mem, disk, rows = data
        now = time.monotonic()
        stats = {}
        self.rows = []
        for pid, name, rss, swap, stat in rows:
            stats[pid] = stat
            cpu = processes.usage(self.previous.get(pid), stat, now-self.last)
            self.rows.append((pid, name, round(rss/1024, 1), round(swap/1024, 1), cpu, stat.nice, stat.start))
        self.previous = stats
        self.last = now
        total = mem.get("MemTotal", 0)
        used = total - mem.get("MemAvailable", 0)
        swap = mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)
        battery = mem.get("batteries", "")
        self.summary.setText(f"RAM   {used/2**20:.1f} / {total/2**20:.1f} ГиБ     ·     "
                             f"Доступно   {(total-used)/2**20:.1f} ГиБ     ·     "
                             f"Swap   {swap/2**20:.1f} ГиБ     ·     Диск свободен   {disk.free/2**30:.1f} ГиБ"
                             + ("\n" + battery if battery else ""))
        self.render()

    def render(self):
        table = self.table
        header = table.horizontalHeader()
        selected = self.selected()
        scroll = table.verticalScrollBar().value()
        self.model.replace(self.rows, self.search.text(), header.sortIndicatorSection(),
                           header.sortIndicatorOrder())
        if selected is not None:
            for i, row in enumerate(self.model.rows):
                if (row[0], row[6]) == selected:
                    table.selectRow(i)
                    break
        self.selection()
        table.verticalScrollBar().setValue(scroll)
        self.describe()

    def describe(self):
        rate = f"Раз в {self.timer.interval()//1000} с" if self.timer.isActive() else "Пауза"
        if self.auto_paused and self.timer.isActive():
            rate = "Пауза в фоне"
        self.note.setText(f"Показано {len(self.model.rows)} из {len(self.rows)}   ·   RAM по RSS   ·   100% CPU = 1 ядро   ·   {rate}")

    def selected(self):
        index = self.table.currentIndex()
        if index.isValid() and self.table.selectionModel().isSelected(index):
            return index.data(Qt.UserRole)
        return None

    def selection(self):
        enabled = bool(self.selected() and prefs.runtime())
        self.lower.setEnabled(enabled)
        self.end.setEnabled(enabled)

    def control(self, lower):
        selected = self.selected()
        if selected is None:
            return
        pid, start = selected
        name = self.model.rows[self.table.currentIndex().row()][1]
        try:
            targets = processes.clients(pid, start)
            if lower:
                prompt = ("Снизить приоритет основного потока до nice 10? При нагрузке он будет получать меньше "
                          "процессорного времени. Для возврата приоритета может понадобиться перезапуск.")
            elif len(targets) > 1:
                raise ValueError("У программы несколько окон. Выбери нужное на панели «Окна».")
            elif targets:
                prompt = "Отправить окну запрос на закрытие?"
            else:
                prompt = "Отправить фоновому процессу SIGTERM? Несохранённые данные могут быть потеряны."
            dialog = QMessageBox(QMessageBox.Question, "Монитор системы", "",
                                 QMessageBox.Yes | QMessageBox.No, self)
            dialog.setTextFormat(Qt.PlainText)
            dialog.setText(f"{name} · PID {pid}\n{prompt}")
            dialog.setDefaultButton(QMessageBox.No)
            if dialog.exec_() == QMessageBox.Yes:
                message = processes.change(pid, start, targets, lower)
                QMessageBox.information(self, "Монитор системы", message)
                if self.timer.isActive():
                    self.sample()
        except (OSError, ValueError) as err:
            QMessageBox.warning(self, "Действие отменено", str(err))

    def pause(self):
        if self.timer.isActive():
            self.timer.stop()
            self.generation += 1
            self.toggle.setText("Продолжить")
        else:
            self.previous.clear()
            self.timer.start()
            self.toggle.setText("Пауза")
            self.sample()
        self.describe()

    def closeEvent(self, event):
        self.timer.stop()
        self.sampler.wait()
        event.accept()
