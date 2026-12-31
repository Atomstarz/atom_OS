"""Download one verified Atom Live ISO. No disk tools, privilege grants or overwrite."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
import zlib

REPO = "Atomstarz/atom_OS"
NAME = "atom-live-amd64"
ISO = NAME + ".iso"
LIMIT = 4 * 1024**3


def github(endpoint, output=None):
    cmd = ["/usr/bin/gh", "api", "--hostname", "github.com", f"repos/{REPO}/actions/{endpoint}"]
    response = subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL,
                              stdout=output if output is not None else subprocess.PIPE,
                              timeout=3600 if output is not None else 25,
                              env=dict(os.environ, GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1"))
    if output is None:
        return json.loads(response.stdout)


def latest():
    """A later successful desktop build need not include a Live ISO."""
    items = github(f"artifacts?name={NAME}&per_page=100")["artifacts"]
    # Artifact IDs are not chronological, even for uploads minutes apart.
    for item in sorted(items, key=lambda a: a["created_at"], reverse=True):
        job = item.get("workflow_run") or {}
        if (item.get("name") != NAME or item.get("expired") is not False
                or job.get("head_branch") != "main"
                or job.get("head_repository_id") != job.get("repository_id")):
            continue
        if type(job.get("id")) is not int or type(item.get("id")) is not int:
            continue
        run = github(f"runs/{job['id']}")
        if (run.get("event") == "push" and run.get("head_branch") == "main"
                and run.get("status") == "completed" and run.get("conclusion") == "success"
                and run.get("path") == ".github/workflows/check.yml"
                and run.get("head_sha") == job.get("head_sha")
                and re.fullmatch("[0-9a-f]{40}", job.get("head_sha", ""))):
            if (not re.fullmatch("sha256:[0-9a-f]{64}", item.get("digest") or "")
                    or type(item.get("size_in_bytes")) is not int or not 0 < item["size_in_bytes"] <= LIMIT):
                raise ValueError("Не удалось проверить метаданные ISO.")
            return item
    raise ValueError("Нет доступного проверенного ISO из main.")


def ventoy():
    mount = Path("/media") / pwd.getpwuid(os.getuid()).pw_name / "Ventoy"
    if not mount.is_mount() or mount.resolve() != mount:
        raise ValueError(f"Открой раздел Ventoy в файловом менеджере. Ожидаю {mount}.")
    directory = mount/"ISO"/"Atom"
    if directory.resolve() != directory:
        raise ValueError("Папка ISO/Atom содержит ссылку.")
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def checksum(stream):
    stream.seek(0)
    return hashlib.file_digest(stream, "sha256").hexdigest()


def publish(archive_file, item, destination):
    if (archive_file.seek(0, os.SEEK_END) != item["size_in_bytes"]
            or "sha256:" + checksum(archive_file) != item["digest"]):
        raise ValueError("Архив не совпадает с SHA-256 GitHub.")
    with zipfile.ZipFile(archive_file) as archive:
        if (sorted(archive.namelist()) != ["SHA256SUMS", ISO]
                or archive.getinfo("SHA256SUMS").file_size > 512
                or not 0 < archive.getinfo(ISO).file_size <= LIMIT):
            raise ValueError("Неожиданный состав архива.")
        expected = archive.read("SHA256SUMS")
        if not re.fullmatch(rb"[0-9a-f]{64}  atom-live-amd64\.iso\n", expected):
            raise ValueError("Неверный формат SHA256SUMS.")
        digest = expected[:64].decode()
        if destination.is_symlink():
            raise ValueError("Вместо ISO найдена ссылка.")
        if destination.exists():
            if stat.S_ISREG(destination.stat().st_mode):
                with destination.open("rb") as current:
                    if checksum(current) == digest:
                        return False
            raise ValueError("Файл с этим именем уже есть и отличается. Замена отменена.")
        directory = destination.parent
        if shutil.disk_usage(directory).free < archive.getinfo(ISO).file_size + 1024**2:
            raise ValueError("Недостаточно места для нового ISO.")
        # Keep partial downloads out of the boot menu, including after a power loss.
        with tempfile.TemporaryDirectory(dir=directory, prefix=".atom-") as work:
            part = Path(work)/"image.part"
            with archive.open(ISO) as src, part.open("x+b") as output:
                shutil.copyfileobj(src, output, length=1024**2)
                output.flush()
                os.fsync(output.fileno())
                if checksum(output) != digest:
                    raise ValueError("ISO не совпадает с SHA256SUMS.")
            # Same filesystem, including exFAT where hard links are unavailable.
            subprocess.run(["/usr/bin/mv", "-nT", "--", part, destination], check=True)
            if part.exists():
                raise ValueError("Во время загрузки уже появился такой файл.")
        return True


def main():
    parser = argparse.ArgumentParser(prog="atom-desktop live",
                                     description="Скачать проверенный Atom Live из GitHub Actions")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Только показать доступную сборку")
    mode.add_argument("--ventoy", action="store_true", help="Добавить ISO на подключённый Ventoy")
    mode.add_argument("--directory", type=Path, help="Сохранить ISO в существующую папку")
    args = parser.parse_args()
    if os.geteuid() == 0:
        sys.exit("Запускай без sudo.")
    if not Path("/usr/bin/gh").exists():
        sys.exit("Установи gh и выполни gh auth login для GitHub.")
    directory = ventoy() if args.ventoy else args.directory
    if directory is not None and not directory.is_dir():
        sys.exit("Выбранная папка недоступна.")
    item = latest()
    job = item["workflow_run"]
    filename = f"Atom-Live-{job['head_sha'][:7]}-amd64.iso"
    size = item["size_in_bytes"]
    print(f"{filename}  ·  архив {size / 1024**2:.0f} МиБ")
    print(f"https://github.com/{REPO}/actions/runs/{job['id']}", flush=True)
    if args.check:
        return
    cache = Path(os.getenv("XDG_CACHE_HOME") or Path.home()/".cache")
    cache.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(cache).free < size + 1024**2:
        sys.exit("Недостаточно места для временного архива в кэше.")
    destination = directory/filename
    with tempfile.TemporaryFile(dir=cache) as output:
        print("Скачиваю архив Atom через GitHub CLI…", flush=True)
        github(f"artifacts/{item['id']}/zip", output)
        print("Проверяю архив и образ…", flush=True)
        created = publish(output, item, destination)
    print("SHA-256 совпадает.", "Записано" if created else "Уже есть", destination)
    if args.ventoy:
        print("Безопасно извлеки флешку через файловый менеджер.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        if error.cmd[0] == "/usr/bin/gh":
            sys.exit("Atom Live · Проверь сеть и вход в GitHub через gh auth status.")
        sys.exit(f"Atom Live · {error}")
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError,
            zipfile.BadZipFile, zlib.error, EOFError) as error:
        sys.exit(f"Atom Live · {error}")
