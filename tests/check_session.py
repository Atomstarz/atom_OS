"""Inspect a disposable nested compositor by its config path, never the outer one."""
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
import atom_profile as profile
import sway_ipc
import processes
import window_actions as actions

runtime = Path(os.environ["ATOM_RUNTIME"])
expected = {"atom-settings", "atom-files", "foot"}


def find_socket():
    deadline = time.monotonic() + 16
    errors = {}
    while time.monotonic() < deadline:
        for path in runtime.parent.glob("sway-ipc.*.sock"):
            os.environ["SWAYSOCK"] = str(path)
            try:
                with sway_ipc.session(runtime):
                    return
            except (OSError, ValueError) as err:
                errors[path.name] = str(err)
        time.sleep(.15)
    raise RuntimeError(f"No socket for {runtime}. Attempts: {errors}. "
                       f"Runtime entries: {[p.name for p in runtime.parent.iterdir()]}")


def windows(node, floating=False):
    if node.get("app_id"):
        yield node["app_id"], floating
    for key in ("nodes", "floating_nodes"):
        for child in node.get(key, []):
            yield from windows(child, floating or key == "floating_nodes")


def wait_windows(ids, floating=None):
    deadline = time.monotonic() + 12
    while True:
        with sway_ipc.session(runtime) as wm:
            seen = dict(windows(wm.request(sway_ipc.GET_TREE)))
        if ids <= seen.keys() and (floating is None or
                                    {k for k in ids if seen[k]} == floating):
            print("Observed floating states:", seen, flush=True)
            return
        if time.monotonic() > deadline:
            raise RuntimeError(f"Expected {ids}, floating {floating}. Got {seen}")
        time.sleep(.15)


def file_window(wm, condition, *, stable=False):
    previous = None
    limit = time.monotonic() + 5
    while True:
        candidates = [item for item in actions.leaves(wm.request(sway_ipc.GET_TREE))
                      if item[0].get("app_id") == "atom-files"]
        item = candidates[0] if candidates else None
        if condition(item):
            # GET_TREE can expose a requested size before Qt has committed its
            # Wayland buffer. Require the same geometry across two frames before
            # sending an opposing resize. Keep the original bounds and timeout.
            if not stable:
                return item
            state = (item[0]["id"], actions.rect(item[0]), item[0].get("geometry"), item[2])
            if previous == state:
                return item
            previous = state
        else:
            previous = None
        if time.monotonic() > limit:
            raise RuntimeError(f"Unexpected files state: {item}")
        time.sleep(.08)


def exercise_controls(tiled):
    with sway_ipc.session(runtime) as wm:
        node, space, _ = file_window(wm, bool, stable=True)
        number = node["id"]
        original = actions.rect(node)
        x, _, width, _ = actions.rect(space)

        def run(action):
            actions.apply(wm, runtime, action, number=number)

        run("maximize")
        file_window(wm, lambda item: item and item[2] and item[0]["rect"]["width"] >= width - 8, stable=True)
        run("maximize")
        file_window(wm, lambda item: item and item[2] != tiled and
                    (tiled or abs(item[0]["rect"]["width"] - original[2]) < 8), stable=True)
        if not tiled:
            run("left")
            file_window(wm, lambda item: item and abs(item[0]["rect"]["x"] - x) < 8, stable=True)
            run("right")
            file_window(wm, lambda item: item and abs(item[0]["rect"]["x"] - x - width//2) < 8, stable=True)
            run("center")
        run("minimize")
        file_window(wm, lambda item: item and actions.hidden(item[1]))
        run("focus")
        file_window(wm, lambda item: item and not actions.hidden(item[1])
                    and item[2] != tiled and item[0].get("focused"))
        print("Window controls OK, tiled =", tiled, flush=True)


def exercise_desks(tiled):
    with sway_ipc.session(runtime) as wm:
        home = actions.current_desk(wm)
        node, _, _ = file_window(wm, bool)
        ident = node["id"]
        # An individually hidden client must stay hidden across both operations.
        actions.apply(wm, runtime, "minimize", ident)
        actions.apply(wm, runtime, "desktop")
        hidden_apps = {n.get("app_id") for n, space, _ in actions.leaves(wm.request(sway_ipc.GET_TREE))
                       if actions.hidden(space)}
        if not expected <= hidden_apps:
            raise RuntimeError(f"Show desktop missed a client: {hidden_apps}")
        actions.apply(wm, runtime, "desktop")
        file_window(wm, lambda item: item and actions.hidden(item[1]))
        visible = {n.get("app_id") for n, space, _ in actions.leaves(wm.request(sway_ipc.GET_TREE))
                   if not actions.hidden(space)}
        if not {"atom-settings", "foot"} <= visible:
            raise RuntimeError(f"Group not restored: {visible}")
        actions.apply(wm, runtime, "focus", ident)
        file_window(wm, lambda item: item and item[2] != tiled and not actions.hidden(item[1]))
        if not tiled:
            actions.apply(wm, runtime, "pin", ident)
            file_window(wm, lambda item: item and item[0].get("sticky"))
            actions.apply(wm, runtime, "go", 4)
            file_window(wm, lambda item: item and item[1]["num"] == 4)
            actions.apply(wm, runtime, "desktop")
            file_window(wm, lambda item: item and item[0].get("sticky") and not actions.hidden(item[1]))
            actions.apply(wm, runtime, "pin", ident)
            actions.apply(wm, runtime, "back")
            if actions.current_desk(wm) != home:
                raise RuntimeError("Return to previous workspace failed")
            actions.apply(wm, runtime, "workspace-" + str(home), ident)
            file_window(wm, lambda item: item and item[1]["num"] == home and not item[0].get("sticky"))
        print("Workspace controls OK, tiled =", tiled, flush=True)


def exercise_placement(base):
    """Match real new windows exactly and leave already-open terminals alone."""
    exact = "org.atom.Test+Window"
    other = "orgXatomXTest+Window"
    with sway_ipc.session(runtime) as wm:
        home = actions.current_desk(wm)
        dest = 3 if home != 3 else 2
        old = [(n["id"], space["num"]) for n, space, _ in actions.leaves(wm.request(sway_ipc.GET_TREE))
               if n.get("app_id") == "foot"]
    draft = dict(base, placement={"foot": dest, exact: dest})
    profile.save(draft, base)
    try:
        with sway_ipc.session(runtime) as wm:
            wm.command("exec foot --app-id=" + exact)
            wm.command("exec foot --app-id=" + other)
        wait_windows({exact, other})
        with sway_ipc.session(runtime) as wm:
            nodes = list(actions.leaves(wm.request(sway_ipc.GET_TREE)))
            observed = {n.get("app_id"): (n["id"], space["num"]) for n, space, _ in nodes}
            assert observed[exact][1] == dest and observed[other][1] == home, observed
            assert not old or observed["foot"] == old[0], observed
            assert actions.current_desk(wm) == home
            for key in (exact, other):
                actions.apply(wm, runtime, "close", observed[key][0])
        print("Exact new-window workspace assignment OK", flush=True)
    finally:
        profile.save(base, draft)


def exercise_panel(base):
    """Check Sway's actual bar and the Rust wire output from the same snapshot."""
    import json
    from tempfile import TemporaryDirectory
    binary = ("/usr/lib/atom-desktop/atom-session" if os.environ.get("ATOM_INSTALLED") == "1"
              else "target/release/atom-session")
    panel = dict(base["panel"], bottom=True, compact=True, stats=False,
                 buttons=False, profiles=False, date=False)
    draft = dict(base, panel=panel, theme="wada-302-day")

    def position():
        with sway_ipc.session(runtime) as wm:
            bar, = wm.request(6)  # GET_BAR_CONFIG without payload lists bar IDs
            return wm.request(6, bar)["position"]

    profile.save(draft, base)
    try:
        assert position() == "bottom"
        assert (runtime/"scenewada-302-day.png").is_file()
        with TemporaryDirectory() as work:
            Path(work, "panel").write_bytes((runtime/"panel").read_bytes())
            with subprocess.Popen([binary, "status"], stdout=subprocess.PIPE, text=True,
                                  env=dict(os.environ, ATOM_RUNTIME=work), stdin=subprocess.DEVNULL) as reader:
                try:
                    assert json.loads(reader.stdout.readline())["click_events"]
                    assert reader.stdout.readline().strip() == "["
                    blocks = json.loads(reader.stdout.readline().strip().rstrip(","))
                    from themes import get
                    assert blocks[0]["color"] == get(draft["theme"]).accent
                    names = {row["name"] for row in blocks}
                    assert {"launcher", "settings", "logout", "windows"} <= names, names
                    assert not {"profiles", "close", "minimize", "maximize"} & names, names
                    assert not any("CPU" in row["full_text"] for row in blocks)
                finally:
                    reader.terminate()
                    reader.wait(timeout=4)
    finally:
        profile.save(base, draft)
    assert position() == "top"
    print("Wada theme, Sway panel placement, hidden blocks and recovery controls OK", flush=True)


def check_notifications():
    marker = runtime / "notification-check"
    script = Path(__file__).with_name("check_notifications.py").resolve()
    with sway_ipc.session(runtime) as wm:
        wm.command("exec /usr/bin/python3 " + shlex.quote(str(script)))
    end = time.monotonic() + 30
    while not marker.exists() or not marker.stat().st_size:
        if time.monotonic() >= end:
            raise RuntimeError("Timed out checking the private notification service")
        time.sleep(.1)
    result = marker.read_text()
    if result != "ok":
        raise RuntimeError(result)
    print("Mako quiet mode, urgency, dismissal and history OK", flush=True)
    if not profile.temporary_profile():
        print("Profile startup, background priority, live switch, preview rollback and manual mode restore OK", flush=True)


find_socket()
subprocess.run(["./atom", "doctor"], check=True, timeout=10)
wait_windows({"atom-settings"})
binary = "atom-desktop" if os.environ.get("ATOM_INSTALLED") == "1" else "./atom"
summary = subprocess.check_output([binary, "profiles", "show", "Gaming"], text=True, timeout=8)
assert "Gaming" in summary and "Только срочные" in summary
check_notifications()
if profile.temporary_profile() != (os.getenv("ATOM_TEST_DAMAGED") == "1"):
    raise RuntimeError("Incorrect profile selected at startup")
# Test custom bindings with a running Sway compositor, not only the parser.
original = profile.load()
exercise_placement(original)
exercise_panel(original)
custom = dict(original, keys=dict(original["keys"], files="Super+T", terminal="Ctrl+Alt+T",
                                 monitor="Ctrl+Super+M", cycle="Alt+Shift+T", close="Super+Shift+T",
                                 float="Off"))
custom.update(drag="Super", hover=True, desks=9,
              keys=profile.binding_preset(custom["keys"], "Ctrl+Alt"))
profile.save(custom, original)
subprocess.run(["sway", "-C", "-c", str(runtime / "sway.conf")], check=True, timeout=15)
mouse = dict(custom, letters=False, fixed=False)
profile.save(mouse, custom)
subprocess.run(["sway", "-C", "-c", str(runtime / "sway.conf")], check=True, timeout=15)
profile.save(original, mouse)
with sway_ipc.session(runtime) as wm:
    wm.command("exec atom-ui files")
    # The profile smoke check retains its terminal through live layout changes.
    if profile.temporary_profile():
        wm.command("exec foot")
wait_windows(expected, expected)
exercise_controls(False)
exercise_desks(False)
for mode, floating in [(1, set()), (2, {"atom-settings"}), (0, expected)]:
    subprocess.run(["desktop/atom-ui", "cycle"], check=True, timeout=15)
    if (runtime / "mode").read_text() != profile.MODES[mode] or profile.load()["mode"] != mode:
        raise RuntimeError("Stored mode and bar disagree")
    wait_windows(expected, floating)
    if mode == 1:
        exercise_controls(True)
        exercise_desks(True)

# First use of a different wallpaper must work without pre-rendering all of them.
cfg = profile.load()
if (runtime / "scene1.png").exists():
    raise RuntimeError("Unused wallpaper generated on startup")
profile.save(dict(cfg, scene=1, gap=19, power=2, welcome=False), cfg)
if (runtime / "power").read_text() != "2" or "exec atom-ui settings" in (runtime / "sway.conf").read_text().splitlines():
    raise RuntimeError("Failed to apply power and startup preferences")
if not (runtime / "scene1.png").is_file() or profile.read_profile(runtime/"active.json")["gap"] != 19:
    raise RuntimeError("Failed to apply scene or gaps")
wait_windows(expected, expected)
for action in ("launcher", "windows", "monitor", "controls", "profiles", "apps", "logout"):
    with sway_ipc.session(runtime) as wm:
        wm.command(f"exec atom-ui {action}")
    wait_windows({"atom-" + action})
    with sway_ipc.session(runtime) as wm:
        wm.command(f'[app_id="^atom-{action}$"] kill')
with sway_ipc.session(runtime) as wm:
    node, _, _ = file_window(wm, bool)
    pid = node["pid"]
    stat = processes.proc_stat(Path("/proc")/str(pid))
    targets = processes.clients(pid, stat.start)
    if targets != (node["id"],):
        raise RuntimeError("The monitor targeted a different window")
    if stat.nice < 10:
        processes.change(pid, stat.start, targets, lower=True)
        if os.getpriority(os.PRIO_PROCESS, pid) != 10:
            raise RuntimeError("The monitor did not lower the test client's priority")
        print("Client priority OK", flush=True)
    processes.change(pid, stat.start, targets, lower=False)
    file_window(wm, lambda item: not item)
wait_windows({"atom-settings", "foot"})
print("Targeted close OK", flush=True)
with sway_ipc.session(runtime) as wm:
    try:
        wm.command("exit")
    except ConnectionError:  # Compositor may exit before flushing its reply.
        pass
