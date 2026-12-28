"""A short-lived supervisor for a live preview. The UI owns only the control pipe."""
import json
import os
import select
import sys
import time

import atom_profile as prefs
import presets
import profile_start
import sway_ipc
import window_actions as windows

SECONDS = 15


def geometry_snapshot(tree):
    saved = {}
    for node, desk, floating in windows.leaves(tree):
        if (windows.hidden(desk) or node.get("sticky") or node.get("fullscreen_mode")
                or node.get("app_id") in windows.POPUPS):
            continue
        try:
            saved[node["id"]] = (desk.get("num"), node.get("pid"),
                                 windows.rect(node) if floating else None)
        except ValueError:
            continue
    return saved


def restore_geometry(directory, snapshot):
    """Best effort. A client may move, close, or change size during a trial."""
    with sway_ipc.session(directory) as wm:
        tree = wm.request(sway_ipc.GET_TREE)
        for node, desk, floating in windows.leaves(tree):
            ident = node["id"]
            if ident not in snapshot or node.get("sticky") or node.get("fullscreen_mode") or windows.hidden(desk):
                continue
            number, pid, box = snapshot[ident]
            if number != desk.get("num") or pid != node.get("pid"):
                continue
            prefix = f"[con_id={ident}] "
            try:
                if box is not None:
                    wm.command(prefix + "floating enable, " + windows.geometry(box))
                elif floating:
                    wm.command(prefix + "floating disable")
            except ValueError:
                continue


def trial(preset, base, start, decide):
    directory = prefs.runtime()
    if not directory:
        raise ValueError("Предпросмотр доступен внутри Atom.")
    draft = preset.overlay(base)
    marker = directory/"profile-trial"
    with prefs.locked():
        if prefs.load() != base or prefs.read_profile(directory/"active.json") != base:
            raise ValueError("Настройки изменились. Примени сохранённые настройки и обнови список.")
        snapshot = {}
        if draft["mode"] != base["mode"]:
            with sway_ipc.session(directory) as wm:
                snapshot = geometry_snapshot(wm.request(sway_ipc.GET_TREE))
        prefs.write(marker, "preview")
        kept = False
        try:
            prefs._save(draft, base, persist=False)
            try:
                if decide():
                    if prefs.load() != base or prefs.read_profile(directory/"active.json") != draft:
                        raise ValueError("Настройки изменились во время проверки.")
                    prefs.store(draft, base)
                    kept = True
            finally:
                if not kept:
                    try:
                        prefs._save(base, draft, persist=False)
                    except (ValueError, OSError):
                        # A lost compositor cannot be reconfigured. Keep the saved
                        # configuration ready for a subsequent reload/restart.
                        prefs.prepare(base, directory)
                        raise
                    if snapshot:
                        restore_geometry(directory, snapshot)
        finally:
            marker.unlink(missing_ok=True)
        if not kept:
            return False, []
        return True, profile_start.effects(draft, "quiet" in preset.settings,
                                            start and bool(preset.settings.get("startup")))


def decision(fd, seconds=SECONDS):
    # The deadline belongs to this process. A blocked or crashed GUI cannot
    # keep a new keymap active by leaving its dialog open.
    deadline = time.monotonic() + seconds
    ready, _, _ = select.select([fd], [], [], seconds)
    return bool(ready and os.read(fd, 1) == b"Y" and time.monotonic() < deadline)


def ready():
    print("READY", flush=True)
    return decision(sys.stdin.fileno())


def main():
    raw = sys.stdin.buffer.readline(presets.MAX_SIZE * 3)
    if not raw.endswith(b"\n"):
        raise ValueError("Неполный запрос проверки.")
    base, name, settings, start = json.loads(raw)
    if type(start) is not bool:
        raise ValueError("Неверный запрос проверки.")
    result = trial(presets.Preset(name, settings), prefs.validate(base), start, ready)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError) as err:
        sys.exit(str(err))
