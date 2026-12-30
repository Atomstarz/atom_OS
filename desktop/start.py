"""Check for an update once, then replace this process with a normal session."""
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "atom-desktop"
REPO = "Atomstarz/atom_OS"
ARTIFACT = "atom-debian13-amd64"
MAX_SIZE = 32 * 1024 * 1024


def message(text):
    print("Atom:", text, file=sys.stderr, flush=True)


def api(endpoint, *, binary=False):
    """Only request fixed GitHub API paths. Authentication stays with gh."""
    try:
        data = subprocess.run(
            ["/usr/bin/gh", "api", "--hostname", "github.com", f"repos/{REPO}/actions/{endpoint}"],
            check=True, capture_output=True, stdin=subprocess.DEVNULL,
            timeout=30 if binary else 7,
            env=dict(os.environ, GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1"),
        ).stdout
    except FileNotFoundError as err:
        raise ValueError("Для обновлений установите GitHub CLI через sudo apt install gh.") from err
    except subprocess.TimeoutExpired as err:
        raise ValueError("GitHub не ответил вовремя.") from err
    except subprocess.CalledProcessError as err:
        raise ValueError("GitHub недоступен. Проверьте сеть и вход через gh auth login.") from err
    if binary:
        return data
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError("Неверный ответ GitHub.")
    return result


def latest():
    runs = api("workflows/check.yml/runs?branch=main&event=push&status=success&per_page=1")
    for run in runs.get("workflow_runs", []):
        if (isinstance(run, dict) and run.get("head_branch") == "main"
                and run.get("event") == "push" and run.get("conclusion") == "success"
                and run.get("status") == "completed" and type(run.get("id")) is int
                and type(run.get("run_number")) is int and run["run_number"] > 0):
            return run["id"], run["run_number"]
    raise ValueError("Нет успешной сборки Atom из main.")


def download(run_id):
    artifacts = api(f"runs/{run_id}/artifacts").get("artifacts", [])
    matches = [item for item in artifacts if isinstance(item, dict)
               and item.get("name") == ARTIFACT and item.get("expired") is False]
    if len(matches) != 1:
        raise ValueError("Архив сборки недоступен или срок хранения истёк.")
    entry = matches[0]
    size = entry.get("size_in_bytes")
    if type(entry.get("id")) is not int or type(size) is not int or not 0 < size <= MAX_SIZE:
        raise ValueError("Неверные данные архива.")
    raw = api(f"artifacts/{entry['id']}/zip", binary=True)
    if len(raw) != size or entry.get("digest") != "sha256:" + hashlib.sha256(raw).hexdigest():
        raise ValueError("Контрольная сумма архива не совпала с данными GitHub.")
    return raw


def unpack(raw, directory, build):
    """Read exactly two bounded files, never extract arbitrary ZIP paths."""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        names = archive.namelist()
        if len(names) != 2 or "SHA256SUMS" not in names:
            raise ValueError("Неверный состав архива.")
        names.remove("SHA256SUMS")
        name = names[0]
        match = re.fullmatch(r"atom-desktop_([0-9]+\.[0-9]+\.[0-9]+\+build[0-9]+)_amd64\.deb", name)
        if not match or not match[1].endswith(f"+build{build}"):
            raise ValueError("Сборка пакета не соответствует выбранному запуску GitHub Actions.")
        if archive.getinfo(name).file_size > MAX_SIZE or archive.getinfo("SHA256SUMS").file_size > 512:
            raise ValueError("Слишком большой файл в архиве.")
        data = archive.read(name)
        expected = f"{hashlib.sha256(data).hexdigest()}  {name}\n".encode()
        if archive.read("SHA256SUMS") != expected:
            raise ValueError("Контрольная сумма пакета не совпала с SHA256SUMS.")
    path = directory / name
    path.write_bytes(data)
    fields = subprocess.check_output(["dpkg-deb", "-f", path, "Package", "Version", "Architecture"],
                                     text=True, timeout=5).splitlines()
    if fields != [f"Package: {PACKAGE}", f"Version: {match[1]}", "Architecture: amd64"]:
        raise ValueError("Неверное имя, версия или архитектура пакета.")
    return path, match[1]


def installed_version():
    result = subprocess.run(["dpkg-query", "-W", "-f=${db:Status-Status} ${Version}", PACKAGE],
                            capture_output=True, text=True)
    if result.returncode == 1 or result.stdout.startswith(("config-files ", "not-installed ")):
        return ""
    result.check_returncode()
    status, _, version = result.stdout.partition(" ")
    if status != "installed" or not version:
        raise SystemExit("Atom: установка пакета не завершена. Проверьте dpkg -s atom-desktop.")
    return version.strip()


def update_package():
    current = installed_version()
    run_id, number = latest()
    build = re.search(r"\+build([0-9]+)$", current)
    if build and int(build[1]) >= number:
        message(f"Уже установлена актуальная сборка {current}.")
        return
    with tempfile.TemporaryDirectory(prefix="atom-update-") as work:
        path, version = unpack(download(run_id), Path(work), number)
        if current and subprocess.run(["dpkg", "--compare-versions", version, "gt", current]).returncode:
            message(f"Установленная версия {current} не старее {version}.")
            return
        message(f"Пакет проверен. Установка {version}." if not current else
                f"Пакет проверен. Обновляю {current} → {version}.")
        # Only the installation of a checked local package needs privileges.
        try:
            subprocess.run(["/usr/bin/sudo", "/usr/bin/apt-get", "--no-remove", "install", path],
                           check=True)
            if installed_version() != version:
                raise SystemExit("Atom: версия после установки не совпала. Проверьте dpkg-query -W atom-desktop.")
        except (OSError, subprocess.SubprocessError) as err:
            raise SystemExit("Atom: установка не завершена. Проверьте вывод APT перед запуском.") from err


def update_source(root):
    if not (root / ".git").exists():
        raise ValueError("Это копия без Git. Для обновлений клонируйте репозиторий.")

    def git(*args, timeout=None):
        return subprocess.check_output(
            ["git", "-C", root, *args], env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
            text=True, timeout=timeout, stdin=subprocess.DEVNULL,
        ).strip()

    if git("branch", "--show-current") != "main" or git("status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("Есть локальные изменения или активна другая ветка. Git оставлен без изменений.")
    git("fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "origin", "refs/heads/main", timeout=12)
    # No reset, stash or rebase. Git rejects histories that have diverged.
    git("merge", "--ff-only", "--no-autostash", "FETCH_HEAD")
    message(f"Исходники {git('rev-parse', '--short', 'HEAD')}.")


def start(mode):
    if os.geteuid() == 0:
        raise SystemExit("Atom: запускайте без sudo.")
    if "ATOM_RUNTIME" in os.environ:
        raise SystemExit("Atom: перед обновлением выйдите из сеанса Atom.")
    runtime = Path(os.getenv("XDG_RUNTIME_DIR", ""))
    display = os.getenv("WAYLAND_DISPLAY")
    if mode == "update" and not runtime.is_absolute():
        raise SystemExit("Atom: войдите в свою учётную запись в консоли.")
    if mode != "update" and (not runtime.is_absolute() or not display or not (runtime / display).is_socket()):
        raise SystemExit("Atom: откройте терминал в KDE Wayland.")
    launcher = str(ROOT / "atom") if mode == "source" else "/usr/bin/atom-desktop"
    with (runtime / "atom-update.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Atom: другая проверка обновлений уже выполняется.")
        message("Проверяю обновления…")
        try:
            if mode != "source":
                update_package()
            else:
                update_source(ROOT)
        except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError,
                zipfile.BadZipFile, zlib.error, EOFError) as err:
            if mode in ("install", "update"):
                raise SystemExit(f"Atom: не удалось установить пакет. {err}") from err
            message(f"Обновление пропущено. {err} Запускаю локальную версию.")
        if mode == "update":
            return
        os.execl(launcher, launcher, "session")


if __name__ == "__main__":
    if sys.argv[1:] not in (["package"], ["source"], ["install"], ["update"]):
        sys.exit("Используйте atom-desktop start или ./atom start")
    try:
        start(sys.argv[1])
    except OSError as err:
        sys.exit(f"Atom: {err}")
