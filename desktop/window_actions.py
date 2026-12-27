"""Operations on one leaf of the current Atom compositor. Does not import Qt."""
import fcntl
import json

import atom_profile as prefs
import sway_ipc

WORKSPACES = tuple(f"workspace-{i}" for i in range(1, prefs.MAX_DESKS + 1))
ACTIONS = WORKSPACES + ("pin", "minimize", "maximize", "unhide", "close", "left", "right", "center", "float", "focus")
POPUPS = {"atom-launcher", "atom-windows", "atom-logout", "atom-controls"}


def leaves(node, workspace=None, floating=False):
    if node.get("type") == "workspace" or node.get("name") == "__i3_scratch" and not node.get("app_id"):
        workspace = node
    if (node.get("app_id") or node.get("window") or node.get("pid")) and type(node.get("id")) is int:
        if node["id"] > 0 and not node.get("nodes") and not node.get("floating_nodes"):
            yield node, workspace or {}, floating
    for child in node.get("nodes", []):
        yield from leaves(child, workspace, floating)
    for child in node.get("floating_nodes", []):
        yield from leaves(child, workspace, True)


def hidden(workspace):
    return workspace.get("name") == "__i3_scratch"


def target(tree, action, number=None, pid=None):
    if number is not None and (type(number) is not int or number <= 0):
        raise ValueError("Неверный номер окна")
    for node, space, floating in leaves(tree):
        if number is not None:
            match = node["id"] == number
        elif action == "unhide":
            match = hidden(space)
        else:
            match = node.get("focused") and (pid is None or node.get("pid") == pid)
        if match:
            return node, space, floating
    raise ValueError("Нет свёрнутых окон" if action == "unhide" else "Окно уже закрыто или недоступно")


def rect(node):
    bounds = node.get("rect", {})
    values = [bounds.get(k) for k in ("x", "y", "width", "height")]
    if not all(type(v) is int for v in values) or min(values[2:]) <= 0:
        raise ValueError("Не удалось определить размеры окна")
    return values


def geometry(box):
    x, y, width, height = box
    return f"resize set width {width} px height {height} px, move absolute position {x} px {y} px"


def current_desk(wm):
    value = next((ws.get("num") for ws in wm.request(sway_ipc.GET_WORKSPACES) if ws.get("focused")), None)
    if type(value) is not int or value < 1:
        raise ValueError("Активный рабочий стол недоступен")
    return value


def go(wm, number):
    if type(number) is not int or not 1 <= number <= prefs.MAX_DESKS:
        raise ValueError("Неверный номер рабочего стола")
    wm.command(f"workspace number {number}")


def toggle_desktop(wm, directory):
    # Only restore windows this desktop hid. An independent minimize, a closed
    # window or a different workspace can never become part of this group.
    desk = current_desk(wm)
    tree = wm.request(sway_ipc.GET_TREE)
    visible, restore = [], []
    for node, space, floating in leaves(tree):
        ident = node["id"]
        marker = directory / f"group-{ident}"
        if hidden(space):
            try:
                owner, focus, full = marker.read_text().split()
            except (FileNotFoundError, ValueError):
                continue
            if owner == str(desk):
                restore.append((focus == "1", ident, full == "1"))
        elif space.get("num") == desk and node.get("app_id") not in POPUPS and not node.get("sticky"):
            visible.append((node, floating))
    if restore:
        for _, ident, full in sorted(restore):
            restore_window(wm, directory, ident)
            if full:
                wm.command(f"[con_id={ident}] fullscreen enable")
    else:
        for node, floating in visible:
            minimize_window(wm, directory, node, floating, group=desk)


def minimize_window(wm, directory, node, floating, group=None):
    ident = node["id"]
    marker = directory / f"group-{ident}"
    tiled = directory / f"tiled-{ident}"
    if group is not None:
        focus = int(bool(node.get("focused")))
        full = int(bool(node.get("fullscreen_mode")))
        prefs.write(marker, f"{group} {focus} {full}")
    else:
        marker.unlink(missing_ok=True)
    if not floating:
        prefs.write(tiled, "1")
    else:
        tiled.unlink(missing_ok=True)
    wm.command(f"[con_id={ident}] fullscreen disable, move scratchpad")


def restore_window(wm, directory, ident):
    prefix = f"[con_id={ident}] "
    tiled = directory / f"tiled-{ident}"
    wm.command(prefix + "move container to workspace current")
    if tiled.exists():
        wm.command(prefix + "floating disable")
        tiled.unlink(missing_ok=True)
    (directory / f"group-{ident}").unlink(missing_ok=True)
    wm.command(prefix + "focus")


def apply(wm, directory, action, number=None, pid=None):
    if action == "desktop":
        with (directory / "desktop.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            toggle_desktop(wm, directory)
        return
    if action == "go":
        go(wm, number)
        return
    if action == "back":
        wm.command("workspace back_and_forth")
        return
    if action not in ACTIONS:
        raise ValueError("Неизвестное действие")
    node, space, floating = target(wm.request(sway_ipc.GET_TREE), action, number, pid)
    ident = node["id"]
    prefix = f"[con_id={ident}] "
    state = directory / f"size-{ident}.json"
    popup = node.get("app_id") in POPUPS

    if action == "close":
        # Sway sends the application its normal close request, including save dialogs.
        wm.command(prefix + "kill")
        return
    if hidden(space):
        if action not in ("unhide", "focus"):
            raise ValueError("Сначала восстанови окно")
        restore_window(wm, directory, ident)
        return
    if action == "focus":
        wm.command(prefix + "focus")
        return
    if popup:
        raise ValueError("Это служебное окно. Закрой его клавишей Esc.")
    if action == "pin":
        if node.get("sticky"):
            wm.command(prefix + "sticky disable")
        else:
            wm.command(prefix + "fullscreen disable, floating enable, sticky enable")
        return
    if action in WORKSPACES:
        unpin = "sticky disable, " if node.get("sticky") else ""
        wm.command(prefix + unpin + "move container to workspace number " + action[-1])
        return
    if action == "minimize":
        minimize_window(wm, directory, node, floating)
        return
    if action == "float":
        wm.command(prefix + "fullscreen disable, sticky disable, floating toggle")
        state.unlink(missing_ok=True)
        return
    if action == "center":
        wm.command(prefix + "fullscreen disable, floating enable, move position center")
        state.unlink(missing_ok=True)
        return
    if action == "unhide":
        raise ValueError("Окно уже открыто")

    x, y, width, height = rect(space)
    if action == "maximize" and state.exists():
        saved = json.loads(state.read_text())
        if saved is None:
            wm.command(prefix + "fullscreen disable, floating disable")
        else:
            sx, sy, sw, sh = rect({"rect": saved}) if isinstance(saved, dict) else rect({})
            sw, sh = min(sw, width), min(sh, height)
            box = [max(x, min(sx, x + width - sw)), max(y, min(sy, y + height - sh)), sw, sh]
            wm.command(prefix + "fullscreen disable, floating enable, " + geometry(box))
        state.unlink(missing_ok=True)
        return

    if action in ("left", "right"):
        half = width // 2
        if action == "right":
            x += half
            width -= half
        else:
            width = half
    original = dict(zip(("x", "y", "width", "height"), rect(node))) if floating else None
    wm.command(prefix + "fullscreen disable, floating enable, " + geometry([x, y, width, height]))
    if action == "maximize":
        prefs.write(state, json.dumps(original))
    else:
        state.unlink(missing_ok=True)


def perform(action, number=None, pid=None):
    directory = prefs.runtime()
    if not directory:
        raise ValueError("Управление окнами доступно только внутри Atom")
    with sway_ipc.session(directory) as wm:
        apply(wm, directory, action, number, pid)
