"""Install a second Debian 13 root for Atom. Never partition or format a disk."""
import argparse
from contextlib import contextmanager
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid

LABEL = "ATOM-ROOT"
LINUX_DATA = "0fc63daf-8483-4772-8e79-3d69d8477de4"
HOOK = Path("/etc/grub.d/42_atom_os")
CONFIG = Path("/boot/grub/grub.cfg")
PACKAGES = """
linux-image-amd64 initramfs-tools systemd-sysv systemd-timesyncd udev kmod
libpam-systemd dbus-user-session dbus-daemon login sudo bash-completion locales console-setup
network-manager wpasupplicant iproute2 bluez brightnessctl ca-certificates
firmware-intel-graphics firmware-iwlwifi firmware-realtek firmware-atheros
polkitd mate-polkit pipewire-audio wireplumber pavucontrol alsa-utils xdg-user-dirs
xdg-desktop-portal-gtk xdg-desktop-portal-wlr libgl1-mesa-dri mesa-vulkan-drivers
firefox-esr mousepad nano git gh unzip fonts-noto-core adwaita-icon-theme
""".split()
PROFILE = """
# Start Atom only after a normal local login. Other TTYs remain available.
if [ "$(tty)" = /dev/tty1 ] && [ -z "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    export XDG_SESSION_TYPE=wayland
    export WLR_RENDERER_ALLOW_SOFTWARE=1
    exec /usr/bin/atom-desktop login
fi
"""


def require(ok, message):
    if not ok:
        raise ValueError(message)


def run(*cmd, **kwargs):
    return subprocess.run(cmd, check=True, text=True, **kwargs)


def output(*cmd):
    return run(*cmd, stdout=subprocess.PIPE).stdout.strip()


def valid_uuid(value):
    require(value and str(uuid.UUID(value)) == value and uuid.UUID(value).int,
            "Некорректный UUID.")


def choose(devices):
    matches = [d for d in devices if d["label"] == LABEL]
    require(len(matches) == 1, "Нужен ровно один новый раздел с меткой ФС ATOM-ROOT.")
    d = matches[0]
    require(d["type"] == "part" and d["fstype"] == "ext4" and
            d["parttype"] == LINUX_DATA and not d["ro"] and not d["rm"] and
            not any(d["mountpoints"] or []),
            "Нужен отключённый от файловой системы раздел GPT Linux ext4 на внутреннем диске.")
    require(d["size"] >= 24 * 1024**3, "Нужно хотя бы 24 ГиБ. Рекомендуется 40 ГиБ.")
    valid_uuid(d["uuid"])
    require(sum(item["uuid"] == d["uuid"] for item in devices) == 1,
            "Одинаковый UUID на нескольких устройствах.")
    return d


def target():
    fields = "PATH,TYPE,FSTYPE,PARTTYPE,LABEL,UUID,MOUNTPOINTS,SIZE,RO,RM,MAJ:MIN"
    d = choose(json.loads(output("lsblk", "--json", "--list", "--bytes",
                                "--output", fields))["blockdevices"])
    dev = Path(d["path"])
    require(dev.is_block_device() and not any((Path("/sys/dev/block") /
            d["maj:min"] / "holders").iterdir()), "Устройство занято.")
    for key in ("UUID", "TYPE", "LABEL"):
        expected = d["fstype" if key == "TYPE" else key.lower()]
        require(output("blkid", "-p", "-s", key, "-o", "value", dev) == expected,
                "Изменилась информация о разделе.")
    require(str(dev) not in output("findmnt", "--fstab", "--evaluate", "-nro", "SOURCE").splitlines(),
            "Раздел уже используется в /etc/fstab.")
    return d


@contextmanager
def mounted(d, writable=False):
    # Never recursively clean up a mount point, even when umount fails.
    path = Path(tempfile.mkdtemp(prefix="atom-root-", dir="/run"))
    try:
        opts = "rw" if writable else "ro,noload,nodev,nosuid,noexec"
        run("mount", "-t", "ext4", "-o", opts, d["path"], path)
        try:
            require(output("findmnt", "-nro", "MAJ:MIN", "--mountpoint", path) == d["maj:min"],
                    "Смонтирован другой раздел.")
            yield path
        finally:
            run("umount", path)
    finally:
        if not path.is_mount():
            path.rmdir()


def empty(root):
    for item in root.iterdir():
        require(item.name == "lost+found" and not item.is_symlink() and
                item.is_dir() and not any(item.iterdir()),
                "Раздел не пуст. Установка остановлена, очистки не будет.")


def stage_package(directory, dest):
    line = (directory / "SHA256SUMS").read_text().strip()
    match = re.fullmatch(r"([a-f0-9]{64})  (atom-desktop_[0-9]+\.[0-9]+\.[0-9]+"
                         r"(?:\+build[0-9]+)?_amd64\.deb)", line)
    require(match, "Нужен SHA256SUMS из архива atom-debian13-amd64.")
    source = directory / match[2]
    require(source.is_file() and not source.is_symlink(), "Не найден пакет Atom.")
    deb = dest / match[2]
    shutil.copyfile(source, deb)
    deb.chmod(0o644)
    with deb.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == match[1],
                "Контрольная сумма пакета не совпадает.")
    require(output("dpkg-deb", "-f", deb, "Package") == "atom-desktop" and
            output("dpkg-deb", "-f", deb, "Architecture") == "amd64",
            "Неверное имя или архитектура пакета.")
    return deb


def check_user(name):
    require(re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", name) and name not in
            {"root", "atom-live", "nobody", "daemon", "bin", "sys", "sync"},
            "Выберите новое имя пользователя латиницей, например alan.")


def check_root(root, fsid):
    valid_uuid(fsid)
    require((root / "etc/atom-root").read_text().strip() == fsid and
            (root / "usr/bin/atom-desktop").is_file() and not (root / "etc/atom-live").exists(),
            "Нет отметки о завершении установки Atom.")
    versions = []
    for name in ("vmlinuz", "initrd.img"):
        link = root / name
        require(link.is_symlink(), f"Нет ссылки /{name}.")
        rel = os.readlink(link).lstrip("/")
        require(re.fullmatch(r"boot/" + re.escape(name) + r"-[a-zA-Z0-9.+~-]+", rel)
                and (root / rel).is_file() and (root / rel).stat().st_size,
                f"Нет загрузочного файла /{name}.")
        versions.append(rel.removeprefix("boot/" + name + "-"))
    require(versions[0] == versions[1], "Версии ядра и initramfs не совпадают.")


def bootstrap(root, deb, fsid, user, password):
    valid_uuid(fsid)
    check_user(user)
    require(password and not any(c in password for c in "\n\r\0:"), "Недопустимый пароль.")
    run("mmdebstrap", "--mode=root", "--variant=important", "--format=directory",
        "--architectures=amd64", "--include=" + ",".join(PACKAGES), "--include=" + str(deb),
        "--hook-dir=/usr/share/mmdebstrap/hooks/file-mirror-automount",
        "trixie", root,
        "deb https://deb.debian.org/debian trixie main non-free-firmware",
        "deb https://deb.debian.org/debian trixie-updates main non-free-firmware",
        "deb https://deb.debian.org/debian-security trixie-security main non-free-firmware")
    etc = root / "etc"
    (etc / "fstab").write_text(f"UUID={fsid} / ext4 defaults,errors=remount-ro 0 1\n")
    (etc / "hostname").write_text("atom-os\n")
    (etc / "hosts").write_text("127.0.0.1 localhost\n127.0.1.1 atom-os\n::1 localhost\n")
    # Avoid inheriting resolver or machine identity from the Debian host.
    (etc / "machine-id").unlink(missing_ok=True)
    (etc / "machine-id").touch()
    (etc / "resolv.conf").unlink(missing_ok=True)
    (etc / "resolv.conf").symlink_to("/run/NetworkManager/resolv.conf")
    (etc / "locale.gen").write_text("ru_RU.UTF-8 UTF-8\nen_US.UTF-8 UTF-8\n")
    run("chroot", root, "locale-gen")
    run("chroot", root, "update-locale", "LANG=ru_RU.UTF-8")
    run("systemctl", "--root", root, "enable", "NetworkManager.service", "getty@tty1.service")
    run("systemctl", "--root", root, "set-default", "multi-user.target")
    with (etc / "skel/.profile").open("a") as profile:
        profile.write(PROFILE)
    run("chroot", root, "useradd", "-m", "-s", "/bin/bash", "-G", "sudo,netdev", user)
    run("chroot", root, "chpasswd", input=f"{user}:{password}\n")
    run("chroot", root, "passwd", "-l", "root")
    run("chroot", root, "apt-get", "check")
    (etc / "atom-root").write_text(fsid + "\n")
    check_root(root, fsid)


def menu(fsid):
    valid_uuid(fsid)
    return f"""#!/bin/sh
# Managed by Atom OS installer
cat <<'ATOM_MENU'
set timeout_style=menu
set timeout=8
menuentry 'Atom OS (Debian 13)' --id atom-os-{fsid} {{
    insmod part_gpt
    insmod ext2
    if search --no-floppy --fs-uuid --set=root {fsid}; then
        linux /vmlinuz root=UUID={fsid} ro
        initrd /initrd.img
    else
        echo 'Atom OS partition not found'
        sleep 3
    fi
}}
ATOM_MENU
"""


def update_menu(fsid, remove=False):
    script = menu(fsid)
    before = CONFIG.read_bytes()
    require(b"gnulinux-simple-" in before, "Не найдена стандартная запись GRUB для Debian.")
    if remove:
        require(not HOOK.is_symlink() and HOOK.read_text() == script,
                "Сценарий GRUB изменён. Удаление отменено.")
        HOOK.unlink()
    else:
        with HOOK.open("x") as stream:
            stream.write(script)
        HOOK.chmod(0o755)
    try:
        with tempfile.TemporaryDirectory(dir=CONFIG.parent, prefix=".atom-") as tmp:
            candidate = Path(tmp) / "grub.cfg"
            run("grub-mkconfig", "-o", candidate)
            run("grub-script-check", candidate)
            data = candidate.read_bytes()
            ids = re.findall(rb"gnulinux-simple-[a-zA-Z0-9-]+", before)
            require(ids and all(i in data for i in ids), "Исчезла запись Debian. Отмена.")
            require(data.count(f"--id atom-os-{fsid}".encode()) == int(not remove),
                    "Ошибка проверки пункта Atom OS.")
            require(CONFIG.read_bytes() == before, "GRUB изменён другим процессом.")
            backup = Path(tempfile.mkdtemp(dir=CONFIG.parent, prefix="atom-backup-")) / "grub.cfg"
            shutil.copy2(CONFIG, backup)
            print("Копия прежнего меню:", backup)
            candidate.chmod(stat.S_IMODE(CONFIG.stat().st_mode))
            os.replace(candidate, CONFIG)
    except BaseException:
        if remove:
            with HOOK.open("x") as stream:
                stream.write(script)
            HOOK.chmod(0o755)
        elif HOOK.read_text() == script:
            HOOK.unlink()
        raise


def confirm(text):
    require(sys.stdin.isatty() and input(f"Для подтверждения введите {text}: ") == text,
            "Операция отменена.")


def check_host():
    require(os.geteuid() == 0, "Для проверки раздела запустите через sudo.")
    require(Path("/etc/debian_version").read_text().startswith("13") and
            output("dpkg", "--print-architecture") == "amd64" and
            not Path("/etc/atom-live").exists(), "Запускайте из установленного Debian 13 amd64.")
    require(CONFIG.is_file() and not CONFIG.is_symlink() and
            b"gnulinux-simple-" in CONFIG.read_bytes(), "Не найден обычный GRUB Debian.")
    for name in ("grub-mkconfig", "grub-script-check", "grub-probe"):
        require(shutil.which(name), "Нет команды " + name)


def execute(args):
    check_host()
    if args.action == "remove-menu":
        found = re.search(r"--id atom-os-([a-f0-9-]+)", HOOK.read_text())
        require(found, "Нет записи Atom OS.")
        confirm("REMOVE-MENU")
        update_menu(found[1], remove=True)
        print("Пункт Atom удалён. Раздел и данные сохранены.")
        return
    require(not os.path.lexists(HOOK), "Файл 42_atom_os уже существует. Перезаписи не будет.")
    if args.action in ("plan", "install"):
        check_user(args.user)
        require(shutil.which("mmdebstrap"), "Установите mmdebstrap.")
    d = target()
    fsid = d["uuid"]
    print(f"Цель: {d['path']} · {d['size']/1024**3:.1f} ГиБ · {LABEL} · UUID={fsid}")
    run("e2fsck", "-fn", d["path"])
    with mounted(d) as path:
        if args.action == "add-menu":
            check_root(path, fsid)
        else:
            empty(path)
        require(output("grub-probe", "--target=fs_uuid", path) == fsid,
                "GRUB не распознал UUID раздела.")
    if args.action == "add-menu":
        confirm("ADD " + fsid)
        require(target() == d, "Разметка изменилась.")
    else:
        with tempfile.TemporaryDirectory(prefix="atom-deb-", dir="/var/tmp") as tmp:
            deb = stage_package(args.package_dir.resolve(), Path(tmp))
            print(f"{deb.name} · пользователь {args.user} · меню GRUB на 8 секунд.")
            if args.action == "plan":
                print("Проверка пройдена. Записи на раздел и изменений GRUB нет.")
                return
            confirm("INSTALL " + fsid)
            password = getpass.getpass("Новый пароль для Atom (латиница, цифры и знаки): ")
            require(len(password) >= 10 and password.isascii() and password.isprintable()
                    and ":" not in password and password == getpass.getpass("Повторите пароль: "),
                    "Нужно от 10 печатных ASCII-символов без двоеточия и совпадение паролей.")
            require(target() == d, "Разметка изменилась.")
            with mounted(d, writable=True) as path:
                empty(path)
                stage = path / ".atom-install"
                stage.mkdir()
                bootstrap(stage, deb, fsid, args.user, password)
                del password
                for item in list(stage.iterdir()):
                    item.rename(path / item.name)
                stage.rmdir()
                check_root(path, fsid)
            print("Система записана. При сбое настройки GRUB используйте add-menu.")
    update_menu(fsid)
    print("Готово. Перезагрузитесь и выберите Atom OS (Debian 13).")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "install", "add-menu", "remove-menu"))
    parser.add_argument("--user", default=os.environ.get("SUDO_USER", "atom"), help="Новая учётная запись")
    parser.add_argument("--package-dir", type=Path, default=Path("dist"))
    args = parser.parse_args()
    require(os.geteuid() == 0, "Используйте sudo /usr/bin/python3 -I installer/alongside.py")
    os.environ.clear()
    os.environ.update(PATH="/usr/sbin:/usr/bin:/sbin:/bin", LC_ALL="C.UTF-8", HOME="/root")
    os.umask(0o022)
    with open("/run/atom-alongside.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        execute(args)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError, EOFError, KeyboardInterrupt) as exc:
        sys.exit(f"Atom: остановлено. {exc}")
