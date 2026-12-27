"""Atom's profile is data. Never interpolate unvalidated user strings into Sway."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

import sway_ipc

MODES = ("Свободный", "Тайлинг", "Гибридный")
ACCENTS = ("#9ad9bc", "#90c4df", "#c3b4e8", "#e7be8b", "#e79899", "#ccd9dc")
SCENES = ("Frost", "Midnight", "Graphite")
ACTIONS = {
    "terminal": ("Терминал", "T", "exec foot"),
    "files": ("Файлы", "F", "exec atom-ui files"),
    "settings": ("Настройки", "S", "exec atom-ui settings"),
    "cycle": ("Сменить режим", "M", "exec atom-ui cycle"),
    "float": ("Отделить окно или вернуть в сетку", "G", "floating toggle"),
    "launcher": ("Приложения", "P", "exec atom-ui launcher"),
    "monitor": ("Монитор системы", "R", "exec atom-ui monitor"),
    "close": ("Закрыть активное окно", "Q", "kill"),
}


# Bare letters retain the Alt bindings stored in 0.2 and 0.3 profiles.
MODIFIERS = {
    "Alt": "Mod1", "Super": "Mod4", "Ctrl+Alt": "Ctrl+Mod1",
    "Ctrl+Super": "Ctrl+Mod4", "Alt+Shift": "Mod1+Shift", "Super+Shift": "Mod4+Shift",
}


def shortcut(modifier, letter):
    if modifier == "Off":
        return "Off"
    return letter if modifier == "Alt" else f"{modifier}+{letter}"


def split_shortcut(value):
    if isinstance(value, str):
        modifier, _, letter = value.rpartition("+")
        if value == "Super+L":
            raise ValueError("Super + L занято блокировкой экрана")
        if (modifier or "Alt") in MODIFIERS and re.fullmatch("[A-Z]", letter):
            if shortcut(modifier or "Alt", letter) == value:
                return modifier or "Alt", letter
    raise ValueError("Выберите модификатор и латинскую букву A–Z")


def validate_shortcuts(keys):
    if not isinstance(keys, dict) or set(keys) != set(ACTIONS):
        raise ValueError("Неверный список действий")
    used = {}
    for action, value in keys.items():
        if value == "Off":
            continue
        binding = split_shortcut(value)
        if binding in used:
            raise ValueError("Занято · " + ACTIONS[used[binding]][0] + " и " + ACTIONS[action][0])
        used[binding] = action


def defaults():
    return dict(mode=0, gap=12, power=0, welcome=True, accent=ACCENTS[0], scene=0,
                keys={k: v[1] for k, v in ACTIONS.items()})


def validate(cfg):
    if not isinstance(cfg, dict) or set(cfg) != set(defaults()):
        raise ValueError("Неверный формат профиля Atom")
    for field, top in (("mode", len(MODES)-1), ("scene", len(SCENES)-1), ("gap", 32), ("power", 2)):
        if type(cfg[field]) is not int or not 0 <= cfg[field] <= top:
            raise ValueError(f"Недопустимое значение {field}")
    if type(cfg["welcome"]) is not bool:
        raise ValueError("Неверная настройка автозапуска")
    if cfg["accent"] not in ACCENTS:
        raise ValueError("Неизвестный цвет")
    validate_shortcuts(cfg["keys"])
    return cfg


def temporary_profile():
    directory = runtime()
    return directory is not None and (directory / "temporary").is_dir()


def profile_path():
    if temporary_profile():
        return runtime() / "temporary" / "profile.json"
    root = os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(root) / "atom-desktop" / "profile.json"


def read_profile(path):
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except RecursionError as err:
        raise ValueError("Слишком много уровней вложенности в профиле") from err
    if isinstance(cfg, dict):
        # Profiles saved before 0.5 had neither setting.
        cfg.setdefault("power", 0)
        cfg.setdefault("welcome", True)
    keys = cfg.get("keys") if isinstance(cfg, dict) else None
    if isinstance(keys, dict) and set(keys) == set(ACTIONS) - {"launcher", "monitor"}:
        # Keep every v0.2 shortcut, even if it already uses a new default key.
        for action in ("launcher", "monitor"):
            prefer = ACTIONS[action][1]
            keys[action] = next(k for k in prefer + "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if k not in keys.values())
    return validate(cfg)


def load():
    try:
        return read_profile(profile_path())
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
    login = os.getenv("ATOM_KIND") == "login"
    lines = [
        "# Atom • generated for this session",
        "xwayland enable" if login else "xwayland disable", "font pango:Sans 10", "focus_follows_mouse no",
        "floating_modifier Mod1 normal", "default_border normal 2",
        "default_floating_border normal 2", "title_align center",
        "input type:keyboard xkb_layout us,ru",
        "input type:keyboard xkb_options grp:ctrl_space_toggle",
        f"gaps inner {cfg['gap']}",
        f"client.focused {accent} #1c2a2e #e2ebea {accent} {accent}",
        "client.unfocused #28363b #141b1e #93a5aa #28363b #28363b",
        f"output * bg {directory}/scene{cfg['scene']}.png fill",
        "bindsym --no-repeat Mod1+Shift+Escape exec atom-ui logout",
        "bindsym --no-repeat Mod1+space exec atom-ui launcher",
        "bindsym --no-repeat Mod1+Tab exec atom-ui windows",
        "bindsym --no-repeat Mod1+F4 kill",
        "bindsym --no-repeat Mod1+F9 exec atom-ui minimize",
        "bindsym --no-repeat Mod1+Shift+F9 exec atom-ui unhide",
        "bindsym --no-repeat Mod1+F10 exec atom-ui maximize",
        "bindsym --no-repeat Mod1+F11 fullscreen toggle",
        "bindsym Mod4+Ctrl+Left resize shrink width 32 px",
        "bindsym Mod4+Ctrl+Right resize grow width 32 px",
        "bindsym Mod4+Ctrl+Up resize shrink height 32 px",
        "bindsym Mod4+Ctrl+Down resize grow height 32 px",
        "bindsym --no-repeat Mod4+Ctrl+Shift+Left exec atom-ui left",
        "bindsym --no-repeat Mod4+Ctrl+Shift+Right exec atom-ui right",
        "bindsym Mod4+Up focus up", "bindsym Mod4+Down focus down",
        "bindsym Mod4+Shift+Left move left", "bindsym Mod4+Shift+Right move right",
        "bindsym Mod4+Shift+Up move up", "bindsym Mod4+Shift+Down move down",
        "bindsym Mod1+Return exec foot",
        "bindsym Mod4+Left focus left", "bindsym Mod4+Right focus right",
    ]
    if login:
        lines.extend([
            "bindsym XF86AudioRaiseVolume exec wpctl set-volume -l 1 @DEFAULT_AUDIO_SINK@ 5%+",
            "bindsym XF86AudioLowerVolume exec wpctl set-volume @DEFAULT_AUDIO_SINK@ 5%-",
            "bindsym XF86AudioMute exec wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle",
            "input type:touchpad tap enabled",
        ])
        if not Path("/etc/atom-live").exists():
            lines.append("bindsym --no-repeat --to-code Mod4+l exec swaylock -c 10191d")
    for action, (_, _, command) in ACTIONS.items():
        binding = cfg["keys"][action]
        if binding != "Off":
            mod, letter = split_shortcut(binding)
            lines.append(f"bindsym --no-repeat --to-code {MODIFIERS[mod]}+{letter.lower()} {command}")
    for i in range(1, 5):
        lines.extend([f"bindsym Mod1+{i} workspace number {i}",
                      f"bindsym Mod1+Shift+{i} move container to workspace number {i}"])
    if cfg["mode"] == 0:
        lines.append("for_window [all] floating enable")
    elif cfg["mode"] == 2:
        lines.append('for_window [app_id="^atom-settings$"] floating enable')
    lines.append('for_window [app_id="^atom-(launcher|windows|logout)$"] floating enable, move position center')
    lines.append('for_window [app_id="^atom-(settings|files|monitor|launcher|windows|logout)$"] border pixel 2')
    lines.extend(["bar {", "    position top", "    height 34",
                  "    status_command atom-session status",
                  "    colors {", "        background #10191d",
                  "        statusline #c0d3d4",
                  f"        focused_workspace {accent} {accent} #132820",
                  "        inactive_workspace #10191d #10191d #93a5aa",
                  "    }", "}", "exec atom-services"])
    if cfg["welcome"]:
        lines.append("exec atom-ui settings")
    return "\n".join(lines) + "\n"


def runtime():
    value = os.getenv("ATOM_RUNTIME")
    return Path(value) if value else None


def encode(cfg):
    return json.dumps(validate(cfg), indent=2, ensure_ascii=False) + "\n"


def backup_path():
    return profile_path().with_name("previous.json")


@contextmanager
def locked():
    # The directory inode survives os.replace(profile.json); the file inode doesn't.
    parent = profile_path().parent
    parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def merge(base, local, latest):
    """Three-way merge, treating each individual shortcut as a field."""
    def take(old, ours, theirs):
        if ours == old:
            return theirs
        if theirs not in (old, ours):
            raise ValueError("Этот параметр изменён в двух окнах")
        return ours

    result = {k: take(base[k], local[k], latest[k]) for k in base if k != "keys"}
    result["keys"] = {
        k: take(base["keys"][k], local["keys"][k], latest["keys"][k]) for k in ACTIONS
    }
    return validate(result)


def ensure_scene(scene, directory):
    path = directory / f"scene{scene}.png"
    if path.is_file():
        return
    # The private runtime directory is fresh per session. Never publish a
    # partially encoded image or import Qt for a normal layout keypress.
    from wallpaper import wallpaper
    fd, temp = tempfile.mkstemp(dir=directory, suffix=".png")
    os.close(fd)
    try:
        if not wallpaper(scene, 1920, 1080).save(temp):
            raise OSError("Не удалось сохранить обои")
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def prepare_session(directory, temporary=False):
    """Use a private throwaway profile if the user's settings cannot be read."""
    reason = "Запрошен запуск с начальными настройками."
    if not temporary:
        try:
            cfg = load()
        except (ValueError, OSError) as exc:
            reason = f"Не удалось прочитать профиль. {exc}"
        else:
            prepare(cfg, directory)
            return
    (directory / "temporary").mkdir(mode=0o700)
    prepare(defaults(), directory)
    return reason


def prepare(cfg, directory):
    rendered = config(cfg, directory)
    ensure_scene(cfg["scene"], directory)
    write(directory / "sway.conf", rendered)
    write(directory / "mode", MODES[cfg["mode"]])
    write(directory / "power", str(cfg["power"]))
    write(directory / "active.json", encode(cfg))


def store(cfg, previous):
    if cfg != previous:
        write(backup_path(), encode(previous))
    write(profile_path(), encode(cfg))


def _save(cfg, previous):
    """Caller holds locked(). Roll back to the *live* state, not the disk draft."""
    directory = runtime()
    if directory is None:
        store(cfg, previous)
        return
    with sway_ipc.session(directory) as wm:
        active = read_profile(directory / "active.json")
        if active == cfg:
            if previous != cfg:
                store(cfg, previous)
            return
        ensure_scene(cfg["scene"], directory)
        change_mode = active["mode"] != cfg["mode"]
        try:
            # Only publish the new mode to the bar after Sway accepts it.
            write(directory / "sway.conf", config(cfg, directory))
            wm.apply(cfg, change_mode)
            write(directory / "active.json", encode(cfg))
            write(directory / "mode", MODES[cfg["mode"]])
            write(directory / "power", str(cfg["power"]))
            if previous != cfg:
                store(cfg, previous)
        except (ValueError, OSError) as exc:
            try:
                prepare(active, directory)
                wm.apply(active, change_mode)
            except (ValueError, OSError) as rollback:
                raise OSError(f"{exc}. Откат не завершён: {rollback}") from exc
            raise


def save(cfg, expected=None):
    validate(cfg)
    with locked():
        previous = load()
        if expected is not None and previous != expected:
            raise ValueError("Профиль изменён в другом окне. Проверь новые значения.")
        _save(cfg, previous)


def cycle():
    directory = runtime()
    if not directory:
        raise ValueError("Нет сеанса Atom")
    with locked():
        current = read_profile(directory / "active.json")
        previous = load()
        updated = dict(previous, mode=(current["mode"] + 1) % len(MODES))
        _save(updated, previous)


def restore():
    """Offline recovery only. Keep damaged bytes for manual inspection."""
    if runtime():
        raise ValueError("Выйди из Atom и запусти восстановление в основном терминале.")
    with locked():
        try:
            previous = read_profile(backup_path())
        except FileNotFoundError as err:
            raise ValueError("Нет сохранённой копии профиля.") from err
        try:
            current = load()
        except ValueError:
            with tempfile.NamedTemporaryFile(dir=profile_path().parent, prefix="damaged-",
                                             suffix=".json", delete=False) as copy:
                copy.write(profile_path().read_bytes())
                copy.flush()
                os.fsync(copy.fileno())
            write(profile_path(), encode(previous))
            return copy.name
        store(previous, current)
        return None
