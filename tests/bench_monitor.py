"""Reproducible UI-only monitor benchmark. No live processes or Sway required."""
import json
import os
from pathlib import Path
import resource
import shutil
import statistics
import sys
import time
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.pop("ATOM_RUNTIME", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"desktop"))
from PyQt5.QtWidgets import QApplication
import monitor
from processes import Stat


def measure(count, runs=21):
    app = QApplication.instance() or QApplication(["bench-monitor"])
    app.setStyle("Fusion")
    disk = shutil.disk_usage(".")
    with patch.object(monitor.Sampler, "start"):
        window = monitor.Monitor()
    window.timer.stop()
    window.show()
    app.processEvents()
    update, search = [], []
    for step in range(runs+2):
        rows = [(i+10, f"worker-{i}", (i*19+step*17) % 512000, i*5, Stat(1, step*i, i, 0))
                for i in range(count)]
        start = time.perf_counter_ns()
        window.update_data(({}, disk, rows))
        app.processEvents()
        middle = time.perf_counter_ns()
        window.search.setText("worker-17")
        app.processEvents()
        window.search.clear()
        app.processEvents()
        end = time.perf_counter_ns()
        if step >= 2:
            update.append((middle-start)/1e6)
            search.append((end-middle)/1e6)
    window.close()
    return dict(rows=count, runs=runs, update_ms=round(statistics.median(update), 2),
                filter_and_clear_ms=round(statistics.median(search), 2),
                peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


if __name__ == "__main__":
    print(json.dumps(measure(int(sys.argv[1]) if len(sys.argv) > 1 else 1000)))
