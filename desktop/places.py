"""Private folder bookmarks, separate from portable desktop profiles."""
import json
import os
from pathlib import Path
import stat

import atom_profile as prefs

LIMIT = 32
MAX_BYTES = 192 * 1024


def path():
    return prefs.profile_path().with_name("places.json")


def validate(entries):
    if (not isinstance(entries, list) or len(entries) > LIMIT or
            any(not isinstance(s, str) or not s.isprintable() or not Path(s).is_absolute()
                or str(Path(s)) != s or ".." in Path(s).parts for s in entries)
            or len(set(entries)) != len(entries)):
        raise ValueError("Неверный список избранного. Проверь places.json.")
    return [Path(s) for s in entries]


def read():
    # A missing drive must not delay opening the menu. Touch the target only on use.
    try:
        fd = os.open(path(), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return []
    with os.fdopen(fd, "rb") as src:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Для избранного нужен обычный файл places.json.")
        raw = src.read(MAX_BYTES+1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Слишком большой файл places.json.")
    try:
        return validate(json.loads(raw.decode("utf-8")))
    except (UnicodeError, RecursionError, json.JSONDecodeError) as err:
        raise ValueError("Не удалось прочитать places.json. Избранное сохранено без изменений.") from err


def change(folder, add):
    # Re-read while locked so another window cannot lose its latest changes.
    with prefs.locked():
        entries = read()
        if add:
            if folder in entries:
                return False
            if len(entries) >= LIMIT:
                raise ValueError(f"В избранном уже {LIMIT} папки. Убери ненужную через Ctrl + B.")
            entries.append(folder)
        else:
            if folder not in entries:
                return False
            entries.remove(folder)
        names = [str(p) for p in entries]
        validate(names)
        raw = json.dumps(names, ensure_ascii=False, indent=2) + "\n"
        if len(raw.encode("utf-8")) > MAX_BYTES:
            raise ValueError("Недостаточно места в списке избранного.")
        prefs.write(path(), raw)
    return True
