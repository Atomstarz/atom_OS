"""Fetch the verified Atom artifact as the logged-in user, never as root."""
import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile
import zlib

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("start", HERE.parent / "desktop/start.py")
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


def invoke(action, directory=None):
    cmd = ["/usr/bin/sudo", "/usr/bin/python3", "-I", HERE / "alongside.py", action]
    if directory:
        cmd.extend(["--package-dir", directory])
    return subprocess.run(cmd).returncode


def launch(action):
    if os.geteuid() == 0:
        sys.exit("Запускайте ./atom alongside без sudo.")
    if action in ("add-menu", "remove-menu"):
        return invoke(action)
    with tempfile.TemporaryDirectory(prefix="atom-payload-") as work:
        run_id, number = updater.latest()
        deb, version = updater.unpack(updater.download(run_id), Path(work), number)
        digest = hashlib.sha256(deb.read_bytes()).hexdigest()
        (Path(work) / "SHA256SUMS").write_text(f"{digest}  {deb.name}\n")
        print(f"Проверен пакет {version} · GitHub Actions {run_id}", flush=True)
        return invoke(action, Path(work))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Установка Atom рядом с Debian 13")
    parser.add_argument("action", choices=("plan", "install", "add-menu", "remove-menu"),
                        nargs="?", default="plan")
    try:
        sys.exit(launch(parser.parse_args().action))
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError,
            zipfile.BadZipFile, zlib.error, EOFError) as err:
        sys.exit(f"Atom: {err}")
