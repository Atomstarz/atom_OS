"""Small, read-only disk report. No Qt or background scanning."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess


def size(n):
    if n < 1024**2:
        return f"{n / 1024:.0f} КиБ"
    if n < 1024**3:
        return f"{n / 1024**2:.1f} МиБ"
    return f"{n / 1024**3:.1f} ГиБ"


def measure(paths, depth=0):
    items = [str(p) for p in paths if p.is_dir() and not p.is_symlink()]
    if not items:
        return {}, True
    result = subprocess.run(["du", "-x", "-B1", "--null", f"--max-depth={depth}",
                             "--", *items], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    rows = {}
    for entry in result.stdout.split(b"\0"):
        if entry:
            count, name = entry.split(b"\t", 1)
            rows[Path(os.fsdecode(name))] = int(count)
    return rows, result.returncode == 0


def main():
    parser = argparse.ArgumentParser(description="Анализ места без удаления файлов")
    parser.add_argument("--details", action="store_true", help="Показать крупные папки дома")
    args = parser.parse_args()
    home = Path.home()
    for path in (Path("/"), home):
        usage = shutil.disk_usage(path)
        print(f"{path} · свободно {size(usage.free)} из {size(usage.total)}")
    print("Свободное место в файловой системе не равно свободному месту между разделами.")
    data = Path(os.getenv("XDG_DATA_HOME") or home / ".local/share")
    cache = Path(os.getenv("XDG_CACHE_HOME") or home / ".cache")
    trash, apt = data / "Trash", Path("/var/cache/apt/archives")
    print("Проверяю корзину и кэши…", flush=True)
    rows, complete = measure([trash, apt, cache])
    for path, label in ((trash, "Корзина · сначала проверьте содержимое в файловом менеджере"),
                        (apt, "Архивы APT · sudo apt clean удаляет скачанные пакеты из кэша"),
                        (cache, "Кэш приложений · очищайте выборочно через настройки программ")):
        print(f"{size(rows[path]) if path in rows else '—':>12}  {label}")
    if args.details:
        print("Крупные каталоги · вложенные размеры уже входят в родительские")
        for folder in dict.fromkeys((home, data, cache)):
            rows, ok = measure([folder], 1)
            complete &= ok
            for path, count in sorted(rows.items(), key=lambda row: -row[1])[:9]:
                if path != folder and count >= 1024**2:
                    print(f"{size(count):>12}  {ascii_path(path, home)}")
    if not complete:
        print("Часть файлов недоступна. Размеры могут быть занижены.")
    print("Изменений нет.")


def ascii_path(path, home):
    name = "~/" + str(path.relative_to(home)) if path.is_relative_to(home) else str(path)
    return "".join(c if c.isprintable() else "?" for c in name)


if __name__ == "__main__":
    main()
