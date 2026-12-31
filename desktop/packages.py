"""Debian catalog and reviewed, single-target changes. No graphical root process."""
from dataclasses import dataclass
import grp
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

GET = "/usr/bin/apt-get"
DPKG = "/usr/bin/dpkg"
SUDO = "/usr/bin/sudo"
FOOT = "/usr/bin/foot"
ACTIONS = {"install": "Установить", "upgrade": "Обновить", "remove": "Удалить",
           "refresh": "Обновить списки"}
NAME = re.compile(r"[a-z0-9][a-z0-9+.-]+")
FORMAT = ("${Package}\t${Architecture}\t${db:Status-Abbrev}\t${Version}\t${Essential}\t"
          "${Protected}\t${Priority}\t${Section}\t${binary:Summary}\n")
CORE = frozenset("""
    atom-desktop sway swaybg foot mako-notifier swaylock xwayland sudo apt dpkg
    network-manager bluez wireplumber pipewire sddm xorg xserver-xorg kwin-wayland
    plasma-desktop plasma-workspace kde-standard kde-full kde-plasma-desktop
    dbus dbus-user-session polkitd mate-polkit grub2-common initramfs-tools
    systemd-sysv systemd udev python3 qtwayland5 gh
""".split())


class Problem(ValueError):
    """A message suitable for showing to the user."""


@dataclass(frozen=True, slots=True)
class Package:
    name: str
    summary: str
    version: str = ""
    update: str = ""
    protected: bool = False
    held: bool = False

    def reason(self, action):
        if self.name == "atom-desktop":
            return "Для обновления Atom выйди из сеанса и запусти atom-desktop start в KDE."
        if self.held:
            return "Пакет удерживается в текущей версии."
        if action == "remove" and self.protected:
            return "Atom защищает этот компонент системы от удаления."
        return ""


@dataclass(frozen=True)
class Plan:
    action: str
    name: str
    lines: tuple
    command: tuple

    def fingerprint(self):
        data = json.dumps((self.action, self.name, self.lines, self.command))
        return hashlib.sha256(data.encode()).hexdigest()


def read(*args):
    env = dict(os.environ, LC_ALL="C.UTF-8")
    env.pop("APT_CONFIG", None)
    env.pop("DPKG_ADMINDIR", None)
    env.pop("DPKG_ROOT", None)
    try:
        job = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                             text=True, errors="replace", timeout=60, env=env)
    except subprocess.TimeoutExpired as err:
        raise Problem("Истекло время ожидания APT. Повтори попытку позже.") from err
    except OSError as err:
        raise Problem("Не удалось запустить " + args[0]) from err
    if job.returncode:
        reason = job.stderr.strip() or job.stdout.strip()
        raise Problem(reason[-1500:] or "Не удалось получить данные о пакетах.")
    return job.stdout


def installed():
    arch = read(DPKG, "--print-architecture").strip()
    rows = {}
    for line in read("/usr/bin/dpkg-query", "-W", "-f=" + FORMAT).splitlines():
        fields = line.split("\t", 8)
        if len(fields) != 9:
            continue
        name, cpu, status, version, essential, protected, priority, section, desc = fields
        if not NAME.fullmatch(name) or cpu not in (arch, "all") or status[1:] != "i ":
            continue
        critical = (name in CORE or name.startswith(("linux-image-", "grub-", "task-", "firmware-"))
                    or "yes" in (essential, protected) or priority in ("required", "important")
                    or section.split("/")[-1] in ("kernel", "libs", "boot", "debian-installer"))
        rows[name] = Package(name, desc, version, protected=critical, held=status.startswith("h"))
    return rows


def catalog():
    """Only local indexes. Do not retain the full apt-cache text after parsing."""
    rows = installed()
    warnings = []
    try:
        for line in read("/usr/bin/apt-cache", "--names-only", "search", ".").splitlines():
            name, sep, desc = line.partition(" - ")
            if sep and name not in rows and NAME.fullmatch(name):
                rows[name] = Package(name, desc)
    except Problem as err:
        warnings.append("Каталог недоступен. " + str(err)[:160])
    if not any(not p.version for p in rows.values()) and not warnings:
        warnings.append("Нет доступных списков APT. Показаны установленные пакеты.")
    try:
        # A hint only. The transaction always resolves the current candidate again.
        for line in read("/usr/bin/apt", "list", "--upgradable").splitlines():
            fields = line.split()
            if len(fields) < 3 or "/" not in fields[0]:
                continue
            name = fields[0].partition("/")[0]
            pkg = rows.get(name)
            if pkg and pkg.version and not pkg.held and pkg.version != fields[1]:
                rows[name] = Package(name, pkg.summary, pkg.version, fields[1], pkg.protected)
    except Problem:
        warnings.append("Не удалось проверить обновления.")
    return [rows[k] for k in sorted(rows)], " ".join(warnings)


def live_admin():
    # This is only a UI hint. sudo still authenticates and enforces local policy.
    if not Path("/etc/atom-live").exists():
        return False
    try:
        return grp.getgrnam("sudo").gr_gid in os.getgroups()
    except KeyError:
        return False


def live_hint():
    if live_admin():
        return "Live + sudo · Пароль и пакеты действуют до выключения. Запись на SSD сохранится."
    return "Live · Без sudo. Для временного доступа выбери Live + sudo при загрузке."


def available():
    if Path("/etc/atom-live").exists() and not live_admin():
        return "Live · Только просмотр. Для установки выбери Live + sudo при загрузке."
    if not os.access(SUDO, os.X_OK) or not os.access(FOOT, os.X_OK):
        return "Для изменения пакетов нужны sudo и терминал foot."
    if not os.getenv("WAYLAND_DISPLAY"):
        return "Изменение пакетов доступно в Wayland."
    return ""


def validate(action, name):
    if action not in ACTIONS or (action == "refresh" and name) or (
            action != "refresh" and not NAME.fullmatch(name)):
        raise Problem("Некорректное действие или имя пакета.")


def changes(output, action, name, current):
    """Fail closed on mismatched targets, extra removals or unparsed transactions."""
    removed, configured, added = [], [], {}
    lines = []
    for line in output.splitlines():
        op, _, rest = line.partition(" ")
        if op in ("Remv", "Purg", "Conf"):
            pkg = rest.partition(" ")[0]
            if op == "Purg" or not pkg:
                raise Problem("Неподдерживаемая операция APT.")
            (configured if op == "Conf" else removed).append(pkg)
        if op != "Inst":
            continue
        match = re.match(r"^(\S+) (?:\[([^\]]+)\] )?\(([^ )]+)", rest)
        if not match:
            raise Problem("Не удалось разобрать план APT.")
        pkg, old, new = match.groups()
        if not re.fullmatch(r"[0-9][a-zA-Z0-9.+:~-]*", new):
            raise Problem("Некорректная версия в плане APT.")
        if pkg in added or not re.fullmatch(r"[a-z0-9][a-z0-9+.-]+(?::[a-z0-9-]+)?", pkg):
            raise Problem("Неоднозначный пакет в плане APT.")
        known = current.get(pkg.split(":")[0])
        if known and (known.held or known.name == "atom-desktop"):
            raise Problem("Нельзя менять зависимость " + pkg + " через менеджер.")
        if pkg == name and ((old is not None) != (action == "upgrade")
                            or (old and (not known or old != known.version))):
            raise Problem("Версия пакета изменилась. Перечитай каталог.")
        if old:
            check = subprocess.run([DPKG, "--compare-versions", new, "gt", old])
            if check.returncode:
                raise Problem("Понижение версии или переустановка заблокированы.")
        added[pkg] = new
        lines.append(f"{pkg}    {old} → {new}" if old else f"{pkg}    + {new}")
    if action == "remove":
        if removed != [name] or added or configured:
            others = ", ".join(p for p in removed if p != name)
            raise Problem("Разрешено удалить только выбранный пакет." +
                          (" Также затронуты " + others[:500] if others else ""))
        return (f"{name}    − {current[name].version}",), ""
    if removed or name not in added or set(configured) - set(added):
        raise Problem("План изменился или требует дополнительных действий. Перечитай каталог.")
    return tuple(lines), added[name]


def preview(action, name=""):
    validate(action, name)
    if action == "refresh":
        return Plan(action, "", ("Получить свежие списки из настроенных репозиториев Debian.",
                                 "Установленные пакеты останутся без изменений."),
                    (GET, "--error-on=any", "update"))
    current = installed()
    pkg = current.get(name)
    if bool(pkg) != (action != "install"):
        raise Problem("Состояние пакета изменилось. Нажми F5.")
    reason = (pkg or Package(name, "")).reason(action)
    if reason:
        raise Problem(reason)
    if action == "remove":
        args = ("remove",)
    else:
        flag = "--only-upgrade" if action == "upgrade" else "--no-upgrade"
        args = ("--no-remove", flag, "install")
    result = read(GET, "--simulate", *args, name)
    lines, version = changes(result, action, name, current)
    # dpkg does not resolve or remove dependent packages. It checks dependencies
    # again under its own lock. Never purge or autoremove.
    command = ((DPKG, "--remove", name) if action == "remove" else
               (GET, *args, name + "=" + version))
    return Plan(action, name, lines, command)


def terminal_args(plan):
    return ["--", "/usr/bin/python3", "-I", str(Path(__file__).resolve()),
            plan.action, plan.name, plan.fingerprint()]


def execute(action, name, expected):
    validate(action, name)
    if not re.fullmatch("[0-9a-f]{64}", expected) or os.geteuid() == 0:
        raise Problem("Запускай менеджер из обычного сеанса Atom.")
    error = available()
    if error:
        raise Problem(error)
    print("Atom   /   " + ACTIONS[action] + " " + name, flush=True)
    if subprocess.run([SUDO, "-v"]).returncode:
        raise Problem("Авторизация отменена.")
    # Recompute after authentication. No user-supplied command or shell string
    # crosses the privilege boundary. Only apt-get or dpkg runs through sudo.
    plan = preview(action, name)
    if plan.fingerprint() != expected:
        raise Problem("План APT изменился. Вернись в менеджер и проверь его заново.")
    if subprocess.run([SUDO, "--", *plan.command]).returncode:
        raise Problem("Операция отменена или завершилась с ошибкой. Проверь сообщения выше.")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(2)
    try:
        execute(*sys.argv[1:])
    except (OSError, Problem, KeyboardInterrupt) as exc:
        print("\nAtom ·", exc or "Прервано")
        try:
            input("Нажми Enter для возврата.")
        except (EOFError, KeyboardInterrupt):
            pass
        sys.exit(1)
