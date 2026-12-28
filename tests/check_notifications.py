"""Run only on the nested smoke test's private session bus, via Sway exec."""
import os
from pathlib import Path
import sys
import time
import traceback

sys.path.insert(0, str(Path(os.environ["ATOM_ROOT"]) / "desktop"))
marker = Path(os.environ["ATOM_RUNTIME"]) / "notification-check"


def check():
    from gi.repository import GLib
    import control_backend as backend

    assert os.environ["ATOM_KIND"] == "nested"
    deadline = time.monotonic() + 5
    while True:
        try:
            backend.notifications()
            break
        except GLib.Error:
            if time.monotonic() > deadline:
                raise
            time.sleep(.1)
    assert backend.operate("notifications", "switch", True).enabled
    args = GLib.Variant("(susssasa{sv}i)", ("Atom test", 0, "", "Test summary", "Body",
                                             [], {"urgency": GLib.Variant("y", 2)}, 0))
    ident = backend.bus("org.freedesktop.Notifications", "/org/freedesktop/Notifications",
                        "org.freedesktop.Notifications", "Notify", args, session=True)
    found = [n for n in backend.notifications().messages if n.ident == ident]
    assert found == [backend.Notice(ident, "Atom test", "Test summary", "Body", True, True)], found
    state = backend.operate("notifications", "dismiss", ident)
    assert any(n.ident == ident and not n.active for n in state.messages), state
    assert not backend.operate("notifications", "switch", False).enabled
    import atom_profile as prefs
    if not prefs.temporary_profile():
        exercise_profiles(backend)


def exercise_profiles(backend):
    import atom_profile as prefs
    import presets
    import profile_start
    import sway_ipc
    import window_actions

    def terminals():
        with sway_ipc.session(prefs.runtime()) as wm:
            return [node for node, _, _ in window_actions.leaves(wm.request(sway_ipc.GET_TREE))
                    if node.get("app_id") == "foot"]

    deadline = time.monotonic() + 6
    while not terminals() and time.monotonic() < deadline:
        time.sleep(.1)
    first, = terminals()
    assert os.getpriority(os.PRIO_PROCESS, first["pid"]) >= 10
    original = prefs.load()
    assert original["startup"] == [dict(app="terminal", background=True)]
    assert (prefs.runtime()/"profile-started").is_file()
    profile_start.login()  # a second call must not open another terminal
    assert not profile_start.activate(presets.templates()["gaming"], original)
    assert backend.notifications().enabled and prefs.load()["power"] == 2
    # Do not open a user's editor while checking duplicate prevention.
    dev = presets.templates()["developer"]
    terminal = presets.Preset(dev.name, dict(dev.settings, startup=dev.settings["startup"][:1]))
    notes = profile_start.activate(terminal, prefs.load(), start=True)
    assert len(notes) == 1 and "уже открыто" in notes[0], notes
    assert not backend.notifications().enabled and prefs.load()["mode"] == 1
    assert not profile_start.activate(presets.capture("Original", original), prefs.load())
    assert prefs.load() == original and not backend.notifications().enabled
    assert not (prefs.runtime()/"manual-quiet").exists()
    assert [n["id"] for n in terminals()] == [first["id"]]
    exercise_preview(original, presets.templates()["developer"])
    assert [n["id"] for n in terminals()] == [first["id"]]


def exercise_preview(base, proposal):
    """Disconnect the UI pipe mid-preview. The supervisor must restore live state."""
    import atom_profile as prefs
    import json
    import select
    import subprocess
    original = prefs.profile_path().read_bytes()
    backup = prefs.backup_path().read_bytes()
    trial = Path(os.environ["ATOM_ROOT"])/"desktop"/"profile_trial.py"
    payload = json.dumps([base, proposal.name, proposal.settings, False]) + "\n"
    child = subprocess.Popen(["/usr/bin/python3", str(trial)], text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        child.stdin.write(payload)
        child.stdin.flush()
        assert select.select([child.stdout], [], [], 6)[0]
        assert child.stdout.readline().strip() == "READY"
        assert prefs.read_profile(prefs.runtime()/"active.json") == proposal.overlay(base)
        assert prefs.profile_path().read_bytes() == original
    finally:
        child.stdin.close()
        child.wait(timeout=8)
    assert child.returncode == 0
    assert json.loads(child.stdout.readline()) == [False, []]
    child.stdout.close()
    assert prefs.profile_path().read_bytes() == original
    assert prefs.backup_path().read_bytes() == backup
    assert prefs.read_profile(prefs.runtime()/"active.json") == base
    assert not (prefs.runtime()/"profile-trial").exists()


try:
    check()
except Exception:
    marker.write_text(traceback.format_exc())
else:
    marker.write_text("ok")
