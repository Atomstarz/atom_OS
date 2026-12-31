"""Generate foot arguments. Keep hotkeys native and user configuration intact."""
import os
from pathlib import Path
import sys

import themes


def personal_config():
    directory = Path(os.getenv("XDG_CONFIG_HOME") or Path.home()/".config")
    return (directory/"foot"/"foot.ini").is_file()


def options(cfg):
    if personal_config():
        return []
    theme = themes.get(cfg["theme"])
    bg, fg, accent, dim = ((theme.base, theme.text, theme.accent, theme.dim) if theme else
                           ("#10191d", "#e2ebea", cfg["accent"], "#95a9aa"))
    colors = {"background": bg, "foreground": fg, "selection-background": accent,
              "selection-foreground": bg, "bright0": dim}
    # Keep red, green, yellow, blue, magenta and cyan recognisable on light paper too.
    day = themes.luminance(bg) > .5
    ansi = ("a32b36 176337 805409 214fa1 863586 006369" if day else
            "ff918c 82d6a5 ecc077 8bbcff d7a2eb 74d6d5")
    for i, tone in enumerate(ansi.split(), 1):
        colors[f"regular{i}"] = "#" + tone
        colors[f"bright{i}"] = themes.mix("#" + tone, fg, .20)
    return ["--override=pad=10x8", *(
        f"--override=colors.{key}={value[1:]}" for key, value in colors.items())]


def session_options():
    import atom_profile as prefs
    directory = prefs.runtime()
    if directory:
        try:
            return options(prefs.read_profile(directory/"active.json"))
        except (ValueError, OSError):
            pass
    return []


def help_text():
    import packages
    can_try = True
    if Path("/etc/atom-live").exists():
        mode = packages.live_hint()
        can_try = packages.live_admin()
    elif not os.access(packages.SUDO, os.X_OK):
        mode = "В этой системе sudo не установлен."
        can_try = False
    elif os.getenv("ATOM_KIND") == "nested":
        mode = "Atom в окне KDE · Команды меняют основную систему."
    else:
        mode = "Права sudo определяют настройки учётной записи Debian."
    style = ("Личный foot.ini" if personal_config() else
             "Палитра Atom" if session_options() else "Настройки foot")
    info = (f"{mode}\n{style}  ·  Alt+Enter открывает терминал в Atom.\n"
            "Ctrl+Shift+C / V — копировать и вставить. Ctrl+Shift+R — поиск по выводу.")
    if can_try:
        info += "\nsudo -v — проверить доступ. Ввод пароля скрыт. sudo -k — сбросить авторизацию."
    return info


if __name__ == "__main__":
    if sys.argv[1:] in (["--info"], ["--help"]):
        print(help_text())
    elif sys.argv[1:]:
        sys.exit("Использование: atom-desktop terminal [--info]")
    elif not os.getenv("WAYLAND_DISPLAY"):
        sys.exit("Открой терминал в сеансе Wayland.")
    else:
        try:
            os.execv("/usr/bin/foot", ["foot", *session_options()])
        except OSError as err:
            sys.exit(f"Не удалось запустить foot. {err}")
