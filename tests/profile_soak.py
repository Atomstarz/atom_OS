"""Optional endurance test, confined to a temporary directory. No real compositor or launches."""
import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
import random
import resource
import sys
import tempfile
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
import atom_profile as prefs
import presets
import profile_start


class WindowManager:
    reject = False

    def apply(self, cfg, change_mode):
        prefs.validate(cfg)
        if self.reject:
            self.reject = False
            raise OSError("test rejection")


def exercise(seconds, interval):
    rng = random.Random(101)
    wm = WindowManager()
    with tempfile.TemporaryDirectory() as work, patch.dict(
            os.environ, XDG_CONFIG_HOME=work, ATOM_RUNTIME=str(Path(work)/"runtime"), SWAYSOCK=""), patch(
            "sway_ipc.session", lambda _: nullcontext(wm)), patch(
            "profile_start.effects", lambda *args: []):
        base = prefs.runtime()
        base.mkdir()
        for i in range(len(prefs.SCENES)):
            (base / f"scene{i}.png").touch()
        current = prefs.defaults()
        prefs.prepare(current, base)
        prefs.save(current)
        stop = threading.Event()
        errors = []
        reads = 0

        def reader():
            nonlocal reads
            while not stop.wait(.05):
                try:
                    prefs.load()
                    prefs.read_profile(base/"active.json")
                    reads += 1
                except Exception as exc:
                    errors.append(exc)
                    return

        worker = threading.Thread(target=reader)
        worker.start()
        cycles = rejected = 0
        start = report = time.monotonic()
        ident = None
        snapshot = None
        try:
            while time.monotonic() - start < seconds or not cycles:
                if errors:
                    raise errors[0]
                cfg = dict(current, gap=(current["gap"]+1) % 33, desks=rng.randrange(1, 10),
                           scene=rng.randrange(3), mode=rng.randrange(3), power=rng.randrange(3),
                           quiet=rng.choice([None, True, False]))
                draft = presets.capture("Разработка", cfg)
                ident = presets.store(draft, ident, snapshot)
                snapshot = presets.read(presets.path_for(ident))
                assert draft == snapshot
                presets.export(draft, Path(work)/"transfer.json")
                portable = presets.read(Path(work)/"transfer.json")
                wm.reject = cycles % 11 == 5
                try:
                    profile_start.activate(portable, current)
                except OSError as exc:
                    if str(exc) != "test rejection":
                        raise
                    rejected += 1
                else:
                    assert prefs.read_profile(prefs.backup_path()) == current
                    current = cfg
                assert prefs.load() == prefs.read_profile(base/"active.json") == current
                assert (base/"sway.conf").read_text() == prefs.config(current, base)
                assert not list(Path(work).rglob(".atom-*"))
                cycles += 1
                now = time.monotonic()
                if now - report >= 60 or cycles == 1:
                    print(json.dumps(dict(seconds=round(now-start), cycles=cycles, reads=reads,
                                          rollbacks=rejected, rss_kib=resource.getrusage(0).ru_maxrss)),
                          flush=True)
                    report = now
                time.sleep(interval)
        finally:
            stop.set()
            worker.join()
        assert not errors, errors
        print("OK", cycles, "cycles,", rejected, "rollbacks,", reads, "concurrent reads")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--interval", type=float, default=.2)
    args = parser.parse_args()
    exercise(args.seconds, args.interval)
