"""Non-graphical profile selection. File imports stay in the review UI."""
from pathlib import Path
import sys

import atom_profile as prefs
import presets
import profile_start

HELP = """atom-desktop profiles
    list                         Показать шаблоны и личные профили
    show ИМЯ                     Проверить изменения без применения
    save ИМЯ                     Создать снимок всех текущих настроек
    apply ИМЯ [--open]           Применить профиль, --open открывает программы сейчас
    export ИМЯ ФАЙЛ.json         Записать новый файл для переноса

Без аргументов откроется редактор. Для возврата используй имя «До изменения».
Вне сеанса Atom изменения действуют со следующего входа."""


def items(base):
    saved, errors = presets.library()
    if errors:
        print(f"Пропущено нечитаемых профилей · {len(errors)}", file=sys.stderr)
    result = {"current": presets.capture("Текущие", base), **presets.templates(), **saved}
    try:
        previous = prefs.read_profile(prefs.backup_path())
        if previous != base:
            result["previous"] = presets.capture("До изменения", previous)
    except FileNotFoundError:
        pass
    except (ValueError, OSError):
        print("Копия предыдущих настроек недоступна.", file=sys.stderr)
    return result


def run(args):
    if args in (["--help"], ["-h"]):
        print(HELP)
        return
    base = prefs.load()
    if len(args) == 2 and args[0] == "save":
        presets.store(presets.capture(args[1], base))
        print("Сохранён профиль", args[1])
        return
    if args == ["list"]:
        for key, preset in items(base).items():
            matches = key != "current" and preset.overlay(base) == base
            print("✓" if matches else " ", preset.name)
        return
    if not ((len(args) == 2 and args[0] in ("show", "apply")) or
            (len(args) == 3 and (args[0] == "export" or (args[0] == "apply" and args[2] == "--open")))):
        raise ValueError(HELP)
    found = [p for p in items(base).values() if p.name.casefold() == args[1].casefold()]
    if len(found) != 1:
        raise ValueError("Проверь имя через atom-desktop profiles list.")
    preset, = found
    if args[0] == "show":
        print(preset.name)
        for label, before, after, changed in presets.diff(preset, base):
            print(("• " if changed else "  ") + label + "   " + after)
        detail = presets.detail(preset, base)
        if detail:
            print("\nИзменения\n" + detail)
        return
    if args[0] == "export":
        path = Path(args[2])
        presets.export(preset, path, overwrite=False)
        print("Профиль экспортирован.")
        return
    start = len(args) == 3
    if start and (not prefs.runtime() or prefs.temporary_profile()):
        raise ValueError("Запуск программ возможен только в обычном сеансе Atom.")
    notes = profile_start.activate(preset, base, start)
    print("Применён профиль" if prefs.runtime() else "Для следующего входа сохранён профиль", preset.name)
    for note in notes:
        print(note, file=sys.stderr)


if __name__ == "__main__":
    try:
        run(sys.argv[1:])
    except (ValueError, OSError) as exc:
        sys.exit(f"Atom · {exc}")
