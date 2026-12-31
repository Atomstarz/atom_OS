"""Atom's profile is data. Never interpolate unvalidated user strings into Sway."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

import sway_ipc
import themes
import terminal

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


# Additional letter shortcuts are opt-in. The letter is a suggestion when
# enabling one. Fixed function keys can be switched off independently.
OPTIONAL = {
    "windows": ("Список окон и столов", "W", "exec atom-ui windows"),
    "desktop": ("Показать стол / вернуть окна", "D", "exec atom-ui desktop"),
    "back": ("Предыдущий рабочий стол", "B", "workspace back_and_forth"),
    "minimize": ("Свернуть окно", "N", "exec atom-ui minimize"),
    "unhide": ("Вернуть свёрнутое окно", "U", "exec atom-ui unhide"),
    "maximize": ("Развернуть или вернуть размер", "X", "exec atom-ui maximize"),
    "fullscreen": ("Полный экран", "E", "fullscreen toggle"),
    "left": ("Левая половина экрана", "H", "exec atom-ui left"),
    "right": ("Правая половина экрана", "J", "exec atom-ui right"),
    "center": ("Окно по центру", "C", "exec atom-ui center"),
    "pin": ("На всех столах / открепить", "I", "exec atom-ui pin"),
    "profiles": ("Профили", "Y", "exec atom-ui profiles"),
    "apps": ("Менеджер приложений", "A", "exec atom-ui apps"),
    "controls": ("Центр управления", "V", "exec atom-ui controls"),
}
BINDINGS = {**ACTIONS, **OPTIONAL}
MAX_DESKS = 9
PANEL_ITEMS = {
    "files": "Файлы", "windows": "Окна", "controls": "Центр", "profiles": "Профили",
    "cycle": "Режим окон", "stats": "CPU и память", "date": "Дата", "buttons": "Кнопки окон",
}


def default_panel():
    return dict.fromkeys(PANEL_ITEMS, True) | {"bottom": False, "compact": False}


def validate_panel(panel):
    if (not isinstance(panel, dict) or set(panel) != set(default_panel())
            or any(type(v) is not bool for v in panel.values())):
        raise ValueError("Неверные параметры панели.")



def desk_name(cfg, number):
    label = cfg["names"].get(str(number), "").strip()
    return f"{number} · {label}" if label else str(number)


def binding_preset(current, modifier):
    """Preserve all existing letter shortcuts, including custom ones."""
    result = dict(current)
    for action, (_, letter, _) in OPTIONAL.items():
        key = shortcut(modifier, letter)
        if result[action] == "Off" and key not in result.values():
            result[action] = key
    validate_shortcuts(result)
    return result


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
    if not isinstance(keys, dict) or set(keys) != set(BINDINGS):
        raise ValueError("Неверный список действий")
    used = {}
    for action, value in keys.items():
        if value == "Off":
            continue
        binding = split_shortcut(value)
        if binding in used:
            raise ValueError("Занято · " + BINDINGS[used[binding]][0] + " и " + BINDINGS[action][0])
        used[binding] = action


def defaults():
    return dict(mode=0, gap=12, power=0, welcome=True, accent=ACCENTS[0], scene=0, theme=themes.CLASSIC,
                startup=[], placement={}, panel=default_panel(), terminal=terminal.defaults(),
                quiet=None, pause_monitor=False, desks=4,
                names={str(i): "" for i in range(1, MAX_DESKS+1)},
                fixed=True, letters=True, hover=False, drag="Alt",
                keys={k: ("Off" if k in OPTIONAL else v[1]) for k, v in BINDINGS.items()})


def validate_startup(entries):
    if not isinstance(entries, list) or len(entries) > 12:
        raise ValueError("Можно выбрать до 12 программ")
    seen = set()
    for entry in entries:
        if (not isinstance(entry, dict) or set(entry) != {"app", "background"}
                or type(entry["background"]) is not bool):
            raise ValueError("Неверная запись автозапуска")
        app = entry["app"]
        if not isinstance(app, str) or not (app in ("terminal", "files", "monitor") or
                re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,211}\.desktop", app)):
            raise ValueError("Неверный идентификатор приложения")
        if app in seen:
            raise ValueError("Приложение уже добавлено")
        seen.add(app)


def valid_app_id(app):
    # The switcher and recovery controls must always open on the current desk.
    return (isinstance(app, str) and app not in {"atom-launcher", "atom-windows", "atom-logout",
                                                "atom-controls", "atom-settings", "atom-profiles"}
            and bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,211}", app)))


def validate_placement(rules):
    if not isinstance(rules, dict) or len(rules) > 32:
        raise ValueError("Можно назначить рабочий стол для 32 программ.")
    for app, desk in rules.items():
        if not valid_app_id(app):
            raise ValueError("Выбери программу или укажи её идентификатор Wayland.")
        if type(desk) is not int or not 1 <= desk <= MAX_DESKS:
            raise ValueError("Неверный номер рабочего стола.")


def validate(cfg):
    if not isinstance(cfg, dict) or set(cfg) != set(defaults()):
        raise ValueError("Неверный формат профиля Atom")
    for field, top in (("mode", len(MODES)-1), ("scene", len(SCENES)-1), ("gap", 32), ("power", 2)):
        if type(cfg[field]) is not int or not 0 <= cfg[field] <= top:
            raise ValueError(f"Недопустимое значение {field}")
    if any(type(cfg[field]) is not bool for field in ("pause_monitor", "welcome", "fixed", "letters", "hover")):
        raise ValueError("Неверный переключатель в профиле")
    if type(cfg["desks"]) is not int or not 1 <= cfg["desks"] <= MAX_DESKS:
        raise ValueError("Неверное количество рабочих столов")
    if cfg["drag"] not in ("Alt", "Super"):
        raise ValueError("Неверная клавиша для мыши")
    names = cfg["names"]
    if not isinstance(names, dict) or names.keys() != defaults()["names"].keys() or any(
            not isinstance(name, str) or len(name) > 24 or (name and not name.isprintable())
            for name in names.values()):
        raise ValueError("Название рабочего стола должно содержать до 24 печатных символов")
    if not isinstance(cfg["theme"], str) or cfg["theme"] not in themes.NAMES:
        raise ValueError("Неизвестная палитра Atom")
    if cfg["accent"] not in ACCENTS:
        raise ValueError("Неизвестный цвет")
    validate_startup(cfg["startup"])
    validate_placement(cfg["placement"])
    validate_panel(cfg["panel"])
    terminal.validate(cfg["terminal"])
    if cfg["quiet"] is not None and type(cfg["quiet"]) is not bool:
        raise ValueError("Неверный режим уведомлений")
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
        cfg.setdefault("theme", themes.CLASSIC)
        cfg.setdefault("terminal", terminal.defaults())
        initial = defaults()
        for field in ("panel", "placement", "pause_monitor", "quiet", "startup", "desks", "names", "fixed", "letters", "hover", "drag"):
            cfg.setdefault(field, initial[field])
    keys = cfg.get("keys") if isinstance(cfg, dict) else None
    if isinstance(keys, dict):
        for missing in ({"controls", "apps", "profiles"}, {"apps", "profiles"}, {"profiles"}):
            # 0.6–0.8 profiles retain their assigned shortcuts.
            if set(keys) == set(BINDINGS) - missing:
                keys.update(dict.fromkeys(missing, "Off"))
                break
    if isinstance(keys, dict) and set(keys) in (set(ACTIONS), set(ACTIONS) - {"launcher", "monitor"}):
        keys.update(dict.fromkeys(OPTIONAL, "Off"))
    if isinstance(keys, dict) and set(keys) == set(BINDINGS) - {"launcher", "monitor"}:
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
    theme = themes.get(cfg["theme"])
    accent = theme.accent if theme else cfg["accent"]
    bar, normal, muted, inverse = ((theme.rail, theme.text, theme.dim, theme.base)
                                   if theme else ("#10191d", "#c0d3d4", "#93a5aa", "#132820"))
    title, text, edge, inactive = ((theme.base, theme.text, theme.edge, theme.rail)
                                    if theme else ("#1c2a2e", "#e2ebea", "#28363b", "#141b1e"))
    login = os.getenv("ATOM_KIND") == "login"
    # Only fixed flags and RGB values from the validated palette reach Sway.
    foot = " ".join(["exec foot", *terminal.options(cfg)])
    lines = [
        "# Atom • generated for this session",
        "xwayland enable" if login else "xwayland disable", "font pango:Sans 10",
        "focus_follows_mouse " + ("yes" if cfg["hover"] else "no"),
        f"floating_modifier {MODIFIERS[cfg['drag']]} normal", "default_border normal 2",
        "default_floating_border normal 2", "title_align center",
        "input type:keyboard xkb_layout us,ru",
        "input type:keyboard xkb_options grp:ctrl_space_toggle",
        f"gaps inner {cfg['gap']}",
        f"client.focused {accent} {title} {text} {accent} {accent}",
        f"client.unfocused {edge} {inactive} {muted} {edge} {edge}",
        f"output * bg {directory}/scene{themes.scene(cfg)}.png fill",
        "bindsym --no-repeat Mod1+Shift+Escape exec atom-ui logout",
        "bindsym --no-repeat Mod1+space exec atom-ui launcher",
        "bindsym Mod1+Return " + foot,
    ]
    if cfg["fixed"]:
        lines.extend([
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
            "bindsym Mod4+Left focus left", "bindsym Mod4+Right focus right",
        ])
        for i in range(1, cfg["desks"]+1):
            lines.extend([f"bindsym Mod1+{i} workspace number {i}",
                          f"bindsym Mod1+Shift+{i} move container to workspace number {i}"])
    if login:
        lines.extend([
            "bindsym XF86AudioRaiseVolume exec wpctl set-volume -l 1 @DEFAULT_AUDIO_SINK@ 5%+",
            "bindsym XF86AudioLowerVolume exec wpctl set-volume @DEFAULT_AUDIO_SINK@ 5%-",
            "bindsym XF86AudioMute exec wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle",
            "input type:touchpad tap enabled",
        ])
        if not Path("/etc/atom-live").exists():
            lines.append("bindsym --no-repeat --to-code Mod4+l exec swaylock -c 10191d")
    for action, (_, _, command) in BINDINGS.items():
        if action == "terminal":
            command = foot
        binding = cfg["keys"][action]
        if cfg["letters"] and binding != "Off":
            mod, letter = split_shortcut(binding)
            lines.append(f"bindsym --no-repeat --to-code {MODIFIERS[mod]}+{letter.lower()} {command}")
    # Native Sway rules affect only new windows. There is no resident watcher.
    for app, desk in sorted(cfg["placement"].items()):
        if desk <= cfg["desks"]:
            exact = app.replace(".", r"\.").replace("+", r"\+")
            lines.append(f'assign [app_id="^{exact}$"] {desk}')
    if cfg["mode"] == 0:
        lines.append("for_window [all] floating enable")
    elif cfg["mode"] == 2:
        lines.append('for_window [app_id="^atom-settings$"] floating enable')
    lines.append('for_window [app_id="^atom-(launcher|windows|logout|controls)$"] floating enable, move position center')
    lines.append('for_window [app_id="^atom-(settings|files|apps|profiles|monitor|launcher|windows|logout|controls)$"] border pixel 2')
    position = "bottom" if cfg["panel"]["bottom"] else "top"
    height = 28 if cfg["panel"]["compact"] else 34
    lines.extend(["bar {", f"    position {position}", f"    height {height}",
                  "    status_command atom-session status",
                  "    colors {", f"        background {bar}",
                  f"        statusline {normal}",
                  f"        focused_workspace {accent} {accent} {inverse}",
                  f"        inactive_workspace {bar} {bar} {muted}",
                  "    }", "}", "exec atom-services"])
    if cfg["startup"] or cfg["quiet"] is not None:
        # Only the initial Sway startup runs exec. Reloading must not duplicate clients.
        lines.append("exec atom-ui profile-start")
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
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if runtime() and (runtime()/"profile-trial").exists():
                raise ValueError("Сначала заверши проверку профиля.")
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def merge(base, local, latest):
    """Keep independent edits to shortcuts and grouped options from different windows."""
    def take(old, ours, theirs):
        if ours == old:
            return theirs
        if theirs not in (old, ours):
            raise ValueError("Этот параметр изменён в двух окнах")
        return ours

    grouped = ("keys", "names", "panel", "terminal")
    result = {k: take(base[k], local[k], latest[k]) for k in base if k not in grouped}
    for field in grouped:
        result[field] = {
            k: take(base[field][k], local[field][k], latest[field][k]) for k in base[field]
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


def publish_panel(cfg, directory):
    # Publish a single snapshot to the Rust status reader. Keep mode and power
    # available to earlier session tools and existing diagnostics.
    mode = MODES[cfg["mode"]]
    power = str(cfg["power"])
    hidden = " ".join(key for key in PANEL_ITEMS if not cfg["panel"][key])
    write(directory / "mode", mode)
    write(directory / "power", power)
    theme = themes.get(cfg["theme"])
    colors = f"{theme.accent} {theme.text} {theme.alert}\n" if theme else ""
    write(directory / "panel", f"{mode}\n{power}\n{hidden}\n{colors}")


def prepare(cfg, directory):
    rendered = config(cfg, directory)
    ensure_scene(themes.scene(cfg), directory)
    write(directory / "sway.conf", rendered)
    publish_panel(cfg, directory)
    write(directory / "active.json", encode(cfg))


def store(cfg, previous):
    if cfg != previous:
        write(backup_path(), encode(previous))
    write(profile_path(), encode(cfg))


def _save(cfg, previous, *, persist=True):
    """Caller holds locked(). Roll back to the *live* state, not the disk draft."""
    directory = runtime()
    if directory is None:
        if not persist:
            raise ValueError("Нет сеанса для проверки профиля.")
        store(cfg, previous)
        return
    with sway_ipc.session(directory) as wm:
        active = read_profile(directory / "active.json")
        if active == cfg:
            if persist and (previous != cfg or not profile_path().exists()):
                store(cfg, previous)
            return
        ensure_scene(themes.scene(cfg), directory)
        change_mode = active["mode"] != cfg["mode"]
        try:
            # Only publish the new mode to the bar after Sway accepts it.
            write(directory / "sway.conf", config(cfg, directory))
            wm.apply(cfg, change_mode)
            write(directory / "active.json", encode(cfg))
            publish_panel(cfg, directory)
            if persist and previous != cfg:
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
