"""One-shot session effects. No autostart files or commands outside Atom."""
import os
from pathlib import Path
import subprocess
import sys
import time

import atom_profile as prefs
from presets import BUILTIN_APPS
import sway_ipc
import terminal

HERE = Path(__file__).resolve().parent
BUILTIN_IDS = {"terminal": "foot", "files": "atom-files", "monitor": "atom-monitor"}


def applications():
    """Only locally visible desktop entries can be selected. Never interpret Exec ourselves."""
    from gi.repository import Gio
    result = {}
    for item in Gio.AppInfo.get_all():
        key = item.get_id()
        if not key or key in ("atom-settings.desktop", "foot.desktop") or not item.should_show():
            continue
        try:
            prefs.validate_startup([dict(app=key, background=False)])
        except ValueError:
            continue
        result[key] = item
    return result


def launch_desktop(key, background):
    # Called in a short-lived child. Its nice value cannot affect the UI process.
    entry = applications().get(key)
    if entry is None:
        return False
    if background:
        os.nice(10)
    return entry.launch([], None)


def launch(row):
    key, background = row["app"], row["background"]
    stdio = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                 stderr=subprocess.DEVNULL, start_new_session=True)
    if key in BUILTIN_IDS:
        cmd = (["/usr/bin/foot", *terminal.session_options()] if key == "terminal" else
               [str(HERE/"atom-ui"), key])
        if background:
            cmd = ["/usr/bin/nice", "-n", "10", *cmd]
        subprocess.Popen(cmd, **stdio)
        return True
    args = ["/usr/bin/python3", str(Path(__file__).resolve()), key, "1" if background else "0"]
    return subprocess.run(args, timeout=6, **stdio).returncode == 0


def start_apps(rows, tree):
    from window_actions import leaves
    prefs.validate_startup(rows)
    running = {str(node.get("app_id") or "").casefold() for node, _, _ in leaves(tree)}
    notes = []
    for row in rows:
        key = row["app"]
        label = BUILTIN_APPS.get(key, key)
        app_id = BUILTIN_IDS.get(key, key.removesuffix(".desktop"))
        if app_id.casefold() in running:
            notes.append(label + " уже открыто")
            continue
        try:
            if launch(row):
                continue
        except (OSError, subprocess.SubprocessError):
            pass
        notes.append("Не удалось открыть " + label)
    return notes


def quiet_mode(directory, value, wait=False):
    """Preserve the manual quiet setting when temporarily overriding it."""
    from gi.repository import GLib
    import control_backend as backend
    previous = directory / "manual-quiet"
    if value is None and not previous.is_file():
        return []
    deadline = time.monotonic() + (4 if wait else 0)
    while True:
        try:
            old = backend.QUIET in backend.mako("ListModes")
            if value is None:
                desired = previous.read_text() == "1"
            else:
                desired = value
                if not previous.exists():
                    prefs.write(previous, "1" if old else "0")
            if old != desired:
                backend.set_enabled("notifications", desired)
            if value is None:
                previous.unlink(missing_ok=True)
            return []
        except (backend.Unavailable, GLib.Error, OSError):
            if time.monotonic() >= deadline:
                return ["Не удалось переключить уведомления Atom"]
            time.sleep(.15)


def effects(cfg, notifications, start, login=False):
    directory = prefs.runtime()
    if not directory or prefs.temporary_profile() or not (notifications or start):
        return []
    try:
        # Only act on a verified private compositor and the config it actually accepted.
        with sway_ipc.session(directory) as wm:
            if prefs.read_profile(directory/"active.json") != cfg:
                return ["Настройки сеанса изменились. Автозапуск пропущен."]
            tree = wm.request(sway_ipc.GET_TREE) if start else None
        notes = quiet_mode(directory, cfg["quiet"], login) if notifications else []
        if start:
            notes += start_apps(cfg["startup"], tree)
        return notes
    except (OSError, ValueError) as err:
        return ["Сеанс недоступен. " + str(err)]


def login():
    directory = prefs.runtime()
    if not directory or prefs.temporary_profile():
        return
    with prefs.locked():
        cfg = prefs.read_profile(directory/"active.json")
        try:
            (directory/"profile-started").touch(exist_ok=False)
        except FileExistsError:
            return
        notes = effects(cfg, cfg["quiet"] is not None, bool(cfg["startup"]), True)
    for note in notes:
        print("Atom · " + note, file=sys.stderr)


def activate(preset, expected, start=False):
    """Publish a validated snapshot before any optional external effects."""
    cfg = preset.overlay(expected)
    with prefs.locked():
        if prefs.load() != expected:
            raise ValueError("Настройки изменились. Обнови список профилей.")
        prefs._save(cfg, expected)
        return effects(cfg, "quiet" in preset.settings, start and bool(preset.settings.get("startup")))


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[2] not in ("0", "1") or not prefs.runtime():
        sys.exit(2)
    sys.exit(0 if launch_desktop(sys.argv[1], sys.argv[2] == "1") else 1)
