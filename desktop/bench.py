"""Benchmark the same cold per-session preparation on each iteration."""
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

SAMPLES = 11


def measure():
    ui = Path(__file__).with_name("atom-ui")
    elapsed = []
    for _ in range(SAMPLES+1):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            env = dict(os.environ, ATOM_RUNTIME=work, XDG_CONFIG_HOME=work,
                       QT_QPA_PLATFORM="offscreen", PYTHONDONTWRITEBYTECODE="1")
            start = time.perf_counter_ns()
            subprocess.run([str(ui), "prepare"], env=env, check=True)
            elapsed.append((time.perf_counter_ns()-start)/1_000_000)
            for path in ("scene0.png", "active.json", "sway.conf", "mode"):
                if not (folder/path).stat().st_size:
                    raise RuntimeError(f"Atom не создал {path}")
    values = elapsed[1:]
    return {"stage": "prepare", "runs": SAMPLES, "median_ms": round(statistics.median(values), 2),
            "min_ms": round(min(values), 2), "max_ms": round(max(values), 2),
            "samples_ms": [round(x, 2) for x in values]}


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--json"]):
        sys.exit("Использование: ./atom bench [--json]")
    try:
        report = measure()
    except (OSError, RuntimeError, subprocess.SubprocessError) as err:
        sys.exit(f"Замер не выполнен. {err}")
    if "--json" in sys.argv:
        print(json.dumps(report))
    else:
        print("Подготовка профиля и обоев Frost. Без запуска Sway и приложений.")
        print("{runs} замеров  ·  медиана {median_ms} мс  ·  диапазон {min_ms}–{max_ms} мс".format(**report))
