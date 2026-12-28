"""Read-only preflight and an explicit, offline one-step restore. No Qt startup."""
import os
from pathlib import Path
import shutil
import stat
import sys

import atom_profile as profile
import sway_ipc


def doctor():
    failures = []

    def check(title, ok, advice=""):
        if not ok:
            failures.append(title)
        print(f"[{'OK' if ok else '!!'}] {title}" + (f" — {advice}" if not ok else ""))

    try:
        from PyQt5 import QtCore, QtSvg, QtWidgets
        plugins = Path(QtCore.QLibraryInfo.location(QtCore.QLibraryInfo.PluginsPath))
        check("Qt и SVG", True)
        check("Плагин Qt Wayland", any((plugins / "platforms").glob("libqwayland*.so")),
              "пакет qtwayland5")
    except ImportError as err:
        check("Qt и SVG", False, f"{err}. Пакеты python3-pyqt5 и python3-pyqt5.qtsvg")
    try:
        from gi.repository import Gio
        check("Приложения и файловые операции", hasattr(Gio, "DesktopAppInfo"))
    except ImportError:
        check("Приложения и файловые операции", False, "пакеты python3-gi и gir1.2-glib-2.0")
    packages = {"cargo": "cargo", "rustc": "rustc", "cc": "gcc libc6-dev", "sway": "sway",
                "swaybar": "sway", "swaybg": "swaybg", "foot": "foot",
                "dbus-run-session": "dbus-daemon"}
    if (Path(__file__).resolve().parents[1] / "atom-session").is_file():
        for tool in ("cargo", "rustc", "cc"):
            del packages[tool]
    packages["gio"] = "libglib2.0-bin"
    missing = list(dict.fromkeys(pkg for exe, pkg in packages.items() if not shutil.which(exe)))
    check("Сборка и запуск сеанса", not missing, "нужны пакеты " + " ".join(missing))
    display = os.getenv("WAYLAND_DISPLAY")
    directory = os.getenv("XDG_RUNTIME_DIR")
    valid = False
    if display and directory and Path(directory).is_absolute():
        try:
            valid = stat.S_ISSOCK((Path(directory) / display).stat().st_mode)
        except OSError:
            pass
    check("Сокет Wayland", valid, "запусти команду в графической сессии Wayland")
    if profile.temporary_profile():
        print("[i] Временный профиль. Проверьте основной профиль после выхода из Atom.")
    try:
        cfg = profile.load()
        title = "Профиль" if profile.profile_path().exists() else "Начальный профиль"
        check(f"{title} · {profile.MODES[cfg['mode']]}", True)
    except (ValueError, OSError) as exc:
        check("Профиль", False, str(exc))
    import presets
    try:
        saved, errors = presets.library()
        print(f"[i] Сохранено профилей · {len(saved)}")
        if errors:
            print(f"[i] Пропущено повреждённых файлов · {len(errors)}")
    except OSError:
        print("[i] Не удалось прочитать папку профилей.")
    if profile.backup_path().exists():
        try:
            profile.read_profile(profile.backup_path())
            check("Копия предыдущих настроек", True)
        except (ValueError, OSError) as exc:
            check("Копия предыдущих настроек", False, str(exc))
    if profile.runtime():
        try:
            with sway_ipc.session(profile.runtime()):
                check("Подключение к Sway из Atom", True)
        except (ValueError, OSError) as exc:
            check("Подключение к Sway из Atom", False, str(exc))
    print("Проверка завершена. Изменений нет.")
    return int(bool(failures))


if __name__ == "__main__":
    if sys.argv[1:] == ["doctor"]:
        sys.exit(doctor())
    if sys.argv[1:] != ["restore"]:
        sys.exit("Использование: ./atom doctor | ./atom restore")
    try:
        damaged = profile.restore()
        print("Восстановлен предыдущий профиль Atom.")
        if damaged:
            print("Повреждённый файл сохранён:", damaged)
    except (ValueError, OSError) as err:
        sys.exit(f"Восстановление не выполнено. {err}")
