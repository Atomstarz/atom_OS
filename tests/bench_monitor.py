"""Measure the monitor UI and sampler separately without starting Sway."""
import argparse
import json
import os
from pathlib import Path
import resource
import shutil
import statistics
import sys
import tempfile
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


def measure_sampler(count, runs=31):
    # Duplicate a fixed snapshot in a private directory. No other user's
    # processes are sampled and filesystem setup is outside the measurement.
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        (root/"meminfo").write_bytes(Path("/proc/meminfo").read_bytes())
        status = Path("/proc/self/status").read_bytes()
        stat = Path("/proc/self/stat").read_bytes()
        for i in range(count):
            proc = root/str(i)
            proc.mkdir()
            (proc/"status").write_bytes(status)
            (proc/"stat").write_bytes(stat)
        elapsed = []
        for i in range(runs+1):
            start = time.perf_counter_ns()
            rows = monitor.snapshot(root, details=True)[-1]
            end = time.perf_counter_ns()
            if len(rows) != count:
                raise RuntimeError("Incomplete process sample")
            if i:
                elapsed.append((end-start)/1e6)
        return dict(rows=count, runs=runs, sample_ms=round(statistics.median(elapsed), 2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("count", nargs="?", type=int, default=1000)
    parser.add_argument("--sampler", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.count <= 10000:
        parser.error("Choose between 1 and 10000 rows")
    print(json.dumps(measure_sampler(args.count) if args.sampler else measure(args.count)))
