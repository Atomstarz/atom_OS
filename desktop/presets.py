"""Portable, typed subsets of an Atom desktop profile. No commands or paths."""
from copy import deepcopy
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

import atom_profile as prefs
import terminal
import themes

FORMAT = "atom.desktop.profile"
MAX_SIZE = 64 * 1024
GROUPS = {
    "windows": ("Окна", ("mode", "gap")),
    "panel": ("Панель", ("panel",)),
    "appearance": ("Оформление", ("accent", "scene", "theme")),
    "terminal": ("Терминал", ("terminal",)),
    "desktops": ("Рабочие столы", ("desks", "names")),
    "placement": ("Программы по столам", ("placement",)),
    "input": ("Мышь и клавиши", ("fixed", "letters", "keys", "drag", "hover")),
    "resources": ("Нагрузка Atom", ("power", "pause_monitor")),
    "welcome": ("Настройки при входе", ("welcome",)),
    "notifications": ("Уведомления", ("quiet",)),
    "startup": ("Автозапуск", ("startup",)),
}
POWER = ("Авто · по питанию", "Обычная · 2–3 с", "Экономия · 8 с")
QUIET = {None: "Вручную", False: "Обычные", True: "Только срочные"}
BASIC = ("windows", "resources", "welcome", "notifications", "startup")
BUILTIN_APPS = {"terminal": "Терминал", "files": "Файлы", "monitor": "Монитор системы"}


def title(name):
    if (not isinstance(name, str) or not name.strip() or name.strip() != name
            or len(name) > 40 or not name.isprintable()):
        raise ValueError("Название профиля должно содержать от 1 до 40 печатных символов.")
    return name


@dataclass(frozen=True)
class Preset:
    name: str
    settings: dict

    def groups(self):
        return tuple(key for key, (_, fields) in GROUPS.items() if fields[0] in self.settings)

    def validate(self):
        title(self.name)
        if not isinstance(self.settings, dict) or not self.settings:
            raise ValueError("Выбери хотя бы один раздел.")
        fields = {field for key in self.groups() for field in GROUPS[key][1]}
        if set(self.settings) != fields:
            raise ValueError("Неизвестный или неполный раздел профиля.")
        prefs.validate({**prefs.defaults(), **self.settings})
        return self

    def overlay(self, base):
        self.validate()
        return deepcopy(prefs.validate({**base, **self.settings}))

    def encode(self):
        self.validate()
        return json.dumps(dict(format=FORMAT, version=1, name=self.name, settings=self.settings),
                          ensure_ascii=False, indent=2) + "\n"


def capture(name, config, groups=GROUPS):
    data = {field: deepcopy(config[field]) for group in groups for field in GROUPS[group][1]}
    return Preset(name, data).validate()


EDITORS = ("org.kde.kate.desktop", "code.desktop", "codium.desktop", "geany.desktop",
           "org.kde.kwrite.desktop", "org.xfce.mousepad.desktop", "mousepad.desktop",
           "org.gnome.TextEditor.desktop", "org.gnome.gedit.desktop")


def preferred_editor():
    # Use the preferred plain-text handler only when it is a known editor.
    # No MIME association supplied by an imported profile is used.
    from gi.repository import Gio
    default = Gio.AppInfo.get_default_for_type("text/plain", False)
    first = default.get_id() if default else None
    for key in ((first,) if first in EDITORS else ()) + EDITORS:
        try:
            item = Gio.DesktopAppInfo.new(key)
        except TypeError:  # PyGObject raises for constructors returning NULL
            continue
        if item and item.should_show():
            return key
    return None


def templates():
    base = prefs.defaults()
    launch = [dict(app="terminal", background=False)]
    editor = preferred_editor()
    if editor:
        launch.append(dict(app=editor, background=False))
    dev = dict(base, mode=1, gap=8, power=1, welcome=False, quiet=False, startup=launch)
    gaming = dict(base, gap=0, power=2, pause_monitor=True, welcome=False, quiet=True)
    daily = dict(base, welcome=False, quiet=False)
    return {"developer": capture("Developer", dev, BASIC),
            "gaming": capture("Gaming", gaming, BASIC),
            "daily": capture("Daily", daily, BASIC)}


def describe(group, cfg):
    if group == "windows":
        return f"{prefs.MODES[cfg['mode']]} · {cfg['gap']} px"
    if group == "panel":
        panel = cfg["panel"]
        position = "Снизу" if panel["bottom"] else "Сверху"
        height = 28 if panel["compact"] else 34
        hidden = [title for key, title in prefs.PANEL_ITEMS.items() if not panel[key]]
        return f"{position} · {height} px · " + ("скрыто " + ", ".join(hidden) if hidden else "все элементы")
    if group == "appearance":
        if cfg["theme"] != themes.CLASSIC:
            return themes.NAMES[cfg["theme"]]
        return prefs.SCENES[cfg["scene"]] + " · " + cfg["accent"]
    if group == "terminal":
        value = cfg["terminal"]
        palette = "Палитра Atom" if value["palette"] else "Цвета foot"
        return f"{palette} · шрифт {terminal.SIZES[value['size']]} · прокрутка {terminal.LINES[value['lines']]}"
    if group == "desktops":
        names = [prefs.desk_name(cfg, n) for n in range(1, cfg["desks"] + 1)]
        return "  /  ".join(names)
    if group == "placement":
        return "\n".join(f"{app} → {prefs.desk_name(cfg, n)}" +
                         (" (стол отключён)" if n > cfg["desks"] else "")
                         for app, n in sorted(cfg["placement"].items())) or "Без правил"
    if group == "input":
        count = sum(x != "Off" for x in cfg["keys"].values()) if cfg["letters"] else 0
        return (f"{count} сочетаний · {cfg['drag']} + мышь · "
                + ("фокус при наведении" if cfg["hover"] else "фокус по щелчку"))
    if group == "resources":
        return POWER[cfg["power"]] + (" · пауза монитора в фоне" if cfg["pause_monitor"] else "")
    if group == "welcome":
        return "Открывать" if cfg["welcome"] else "Не открывать"
    if group == "notifications":
        return QUIET[cfg["quiet"]]
    return ", ".join(BUILTIN_APPS.get(row["app"], row["app"]) +
                     (" (фон)" if row["background"] else "") for row in cfg["startup"]) or "Нет программ"


def diff(preset, base):
    result = []
    new = preset.overlay(base)
    for group in preset.groups():
        label, fields = GROUPS[group]
        changed = any(base[k] != new[k] for k in fields)
        before, after = describe(group, base), describe(group, new)
        result.append((label, before, after, changed))
    return result


def detail(preset, base):
    """Show every input change, even when counts or visible desk names coincide."""
    cfg = preset.overlay(base)
    lines = []
    for label, before, after, changed in diff(preset, base):
        if changed:
            lines.append(label + "\n" + before + "  →  " + after)
    for k, label in (("fixed", "Стандартные клавиши"), ("letters", "Буквенные клавиши")):
        if cfg[k] != base[k]:
            lines.append(label + (" включены" if cfg[k] else " отключены"))
    for name, binding in cfg["keys"].items():
        old = base["keys"][name]
        if old != binding:
            def display(v):
                return ("Выкл." if v == "Off" else "Alt+" + v if len(v) == 1 else v)
            lines.append(f"{prefs.BINDINGS[name][0]}   {display(old)} → {display(binding)}")
    for n, value in cfg["names"].items():
        if int(n) > cfg["desks"] and base["names"][n] != value:
            lines.append(f"Скрытый стол {n}   {base['names'][n]} → {value}")
    return "\n\n".join(lines)


def unique_pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Повторяющееся поле в файле профиля.")
        result[key] = value
    return result


def read(path):
    # Avoid FIFOs, symlinks, oversized input and duplicate keys, including in nested objects.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as src:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Выбери обычный файл JSON.")
        raw = src.read(MAX_SIZE + 1)
    if len(raw) > MAX_SIZE:
        raise ValueError("Файл профиля больше 64 КиБ.")
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as err:
        raise ValueError("Не удалось прочитать профиль Atom в формате JSON.") from err
    if (not isinstance(data, dict) or set(data) != {"format", "version", "name", "settings"}
            or data["format"] != FORMAT or type(data["version"]) is not int or data["version"] != 1):
        raise ValueError("Неизвестный формат. Выбери JSON, созданный через «Экспорт».")
    settings = data["settings"]
    if isinstance(settings, dict) and "accent" in settings and "scene" in settings:
        settings.setdefault("theme", themes.CLASSIC)
    return Preset(data["name"], settings).validate()


def folder():
    return prefs.profile_path().parent / "profiles"


def path_for(ident):
    if not re.fullmatch("[0-9a-f]{32}", ident):
        raise ValueError("Этот профиль доступен только для чтения.")
    return folder() / (ident + ".json")


def library():
    found, errors = {}, []
    for path in sorted(folder().glob("*.json")):
        try:
            if path != path_for(path.stem):
                continue
            found[path.stem] = read(path)
        except (ValueError, OSError):
            errors.append(path.name)
    return dict(sorted(found.items(), key=lambda item: item[1].name.casefold())), errors


def store(preset, ident=None, expected=None):
    raw = preset.encode()
    with prefs.locked():
        saved, _ = library()
        if ident is not None and (expected is None or saved.get(ident) != expected):
            raise ValueError("Профиль изменён в другом окне. Обнови список.")
        taken = [item.name.casefold() for key, item in saved.items() if key != ident]
        if preset.name.casefold() in taken + ["текущие", "до изменения", "developer", "gaming", "daily"]:
            raise ValueError("Профиль с таким названием уже есть.")
        ident = ident or uuid4().hex
        prefs.write(path_for(ident), raw)
    return ident


def remove(ident, expected):
    with prefs.locked():
        path = path_for(ident)
        if read(path) != expected:
            raise ValueError("Профиль изменён в другом окне. Обнови список.")
        path.unlink()


def export(preset, path, overwrite=True):
    raw = preset.encode()
    # Do not let an export dialog replace the live profile, backup or library.
    path = Path(path)
    if (path.resolve().is_relative_to(prefs.profile_path().parent.resolve()) or
            (prefs.runtime() and path.resolve().is_relative_to(prefs.runtime().resolve()))):
        raise ValueError("Выбери папку вне настроек Atom.")
    if path.exists() and not path.is_file():
        raise ValueError("Выбери обычный файл.")
    if overwrite:
        prefs.write(path, raw)
    else:
        # Atomic publication without replacing a path chosen by another writer.
        import tempfile
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8") as temp:
            temp.write(raw)
            temp.flush()
            os.fsync(temp.fileno())
            os.link(temp.name, path)
