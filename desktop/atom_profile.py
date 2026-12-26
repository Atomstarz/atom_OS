"""Atom's profile is data. Never interpolate unvalidated user strings into Sway."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

MODES = ("Свободный", "Тайлинг", "Гибридный")
ACCENTS = ("#9ad9bc", "#90c4df", "#c3b4e8", "#e7be8b", "#e79899", "#ccd9dc")
SCENES = ("Frost", "Midnight", "Graphite")
ACTIONS = {
    "terminal": ("Терминал", "T", "exec foot"),
    "files": ("Файлы", "F", "exec atom-ui files"),
    "settings": ("Настройки", "S", "exec atom-ui settings"),
    "cycle": ("Сменить режим", "M", "exec atom-ui cycle"),
    "float": ("Отделить окно или вернуть в сетку", "G", "floating toggle"),
    "close": ("Закрыть активное окно", "Q", "kill"),
}


def defaults():
    return dict(mode=0, gap=12, accent=ACCENTS[0], scene=0,
                keys={k: v[1] for k, v in ACTIONS.items()})


def validate(cfg):
    if not isinstance(cfg, dict) or set(cfg) != set(defaults()):
        raise ValueError("Неверный формат профиля Atom")
    for field, top in (("mode", len(MODES)-1), ("scene", len(SCENES)-1), ("gap", 32)):
        if type(cfg[field]) is not int or not 0 <= cfg[field] <= top:
            raise ValueError(f"Недопустимое значение {field}")
    if cfg["accent"] not in ACCENTS:
        raise ValueError("Неизвестный цвет")
    keys = cfg["keys"]
    if not isinstance(keys, dict) or set(keys) != set(ACTIONS):
        raise ValueError("Неверный список действий")
    if any(not isinstance(v, str) or not re.fullmatch("[A-Z]", v) for v in keys.values()):
        raise ValueError("Нужна одна латинская буква A–Z")
    if len(set(keys.values())) != len(keys):
        raise ValueError("Это сочетание уже занято")
    return cfg


def profile_path():
    root = os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(root) / "atom-desktop" / "profile.json"


def load():
    try:
        return validate(json.loads(profile_path().read_text(encoding="utf-8")))
    except FileNotFoundError:
        return defaults()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".atom-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def config(cfg, directory):
    validate(cfg)
    if not re.fullmatch(r"/[A-Za-z0-9_./-]+", str(directory)):
        raise ValueError("Неподдерживаемый путь XDG_RUNTIME_DIR")
    accent = cfg["accent"]
    lines = [
        "# Atom • generated for the nested session only",
        "xwayland disable", "font pango:Sans 10", "focus_follows_mouse no",
        "floating_modifier Mod1 normal", "default_border normal 2",
        "default_floating_border normal 2", "title_align center",
        "input type:keyboard xkb_layout us,ru",
        "input type:keyboard xkb_options grp:ctrl_space_toggle",
        f"gaps inner {cfg['gap']}",
        f"client.focused {accent} #1c2a2e #e2ebea {accent} {accent}",
        "client.unfocused #28363b #141b1e #93a5aa #28363b #28363b",
        f"output * bg {directory}/scene{cfg['scene']}.png fill",
        "bindsym Mod1+Shift+Escape exit",
        "bindsym Mod1+Return exec foot",
        "bindsym Mod1+Left focus left", "bindsym Mod1+Right focus right",
    ]
    for action, (_, _, command) in ACTIONS.items():
        key = cfg["keys"][action].lower()
        lines.append(f"bindsym --no-repeat --to-code Mod1+{key} {command}")
    for i in range(1, 5):
        lines.extend([f"bindsym Mod1+{i} workspace number {i}",
                      f"bindsym Mod1+Shift+{i} move container to workspace number {i}"])
    if cfg["mode"] == 0:
        lines.append("for_window [all] floating enable")
    elif cfg["mode"] == 2:
        lines.append('for_window [app_id="^atom-settings$"] floating enable')
    lines.extend(["bar {", "    position top", "    height 34",
                  "    status_command atom-session status",
                  "    colors {", "        background #10191d",
                  "        statusline #c0d3d4",
                  f"        focused_workspace {accent} {accent} #132820",
                  "        inactive_workspace #10191d #10191d #93a5aa",
                  "    }", "}", "exec atom-ui settings"])
    return "\n".join(lines) + "\n"


def runtime():
    value = os.getenv("ATOM_RUNTIME")
    return Path(value) if value else None


def ipc(*args):
    return subprocess.run(["swaymsg", "-r", *args], check=True, timeout=4,
                          capture_output=True, text=True).stdout


def guard(directory):
    if not os.getenv("SWAYSOCK"):
        raise ValueError("Сокет Atom недоступен")
    loaded = json.loads(ipc("-t", "get_version")).get("loaded_config_file_name")
    if not loaded or Path(loaded).resolve() != (directory / "sway.conf").resolve():
        raise ValueError("Команда отменена. Активен другой сеанс Sway.")


def apply(cfg, change_mode):
    ipc("reload")
    ipc(f"gaps inner all set {cfg['gap']}")
    if not change_mode:
        return
    tree = json.loads(ipc("-t", "get_tree"))

    def visit(node):
        if node.get("name") == "__i3_scratch":
            return
        if node.get("app_id") and type(node.get("id")) is int:
            floating = cfg["mode"] == 0 or (cfg["mode"] == 2 and node["app_id"] == "atom-settings")
            ipc(f"[con_id={node['id']}] floating " + ("enable" if floating else "disable"))
        for child in node.get("nodes", []) + node.get("floating_nodes", []):
            visit(child)
    visit(tree)


def prepare(cfg, directory):
    write(directory / "sway.conf", config(cfg, directory))
    write(directory / "mode", MODES[cfg["mode"]])


def save(cfg, expected=None):
    validate(cfg)
    previous = load()
    if expected is not None and previous != expected:
        raise ValueError("Профиль изменён в другом окне. Открой настройки заново.")
    directory = runtime()
    data = json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"
    if directory is None:
        write(profile_path(), data)
        return
    guard(directory)
    change_mode = previous["mode"] != cfg["mode"]
    try:
        prepare(cfg, directory)
        apply(cfg, change_mode)
        write(profile_path(), data)
    except Exception:
        prepare(previous, directory)
        apply(previous, change_mode)
        raise
