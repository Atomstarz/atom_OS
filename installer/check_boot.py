"""CI only. Build disposable GPT/GRUB fixtures without attaching host disks."""
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import uuid

import alongside as app

SERVICE = """[Unit]
Description=Atom installation boot probe
After=getty@tty1.service
Requires=getty@tty1.service
[Service]
Type=oneshot
ExecStart=/bin/sh /usr/local/bin/atom-probe
StandardOutput=tty
StandardError=inherit
TTYPath=/dev/ttyS0
[Install]
WantedBy=multi-user.target
"""
PROBE = """set -eu
trap 'systemctl --no-block poweroff' EXIT
test "$(findmnt -no UUID /)" = "$(cat /etc/atom-root)"
test -x /usr/bin/atom-desktop
test -s /initrd.img
test -s /vmlinuz
test -f /usr/share/wayland-sessions/atom.desktop
test ! -e /etc/atom-live
grep -q 'atom-desktop login' /home/tester/.profile
id -nG tester | grep -qw sudo
systemctl is-active getty@tty1.service
touch /var/lib/atom-writable
# Exercise the Debian side of installation entirely inside the disposable VM.
mkdir -p /boot/grub
grub-mkconfig -o /boot/grub/grub.cfg
/usr/bin/python3 -I /root/alongside.py plan --user tester --package-dir /root
/usr/bin/python3 -I /root/menu-test.py
echo ATOM_PLAN_AND_MENU_OK
echo ATOM_ROOT_BOOT_OK
"""


def boot(tmp, iso, disk, efi):
    log = tmp / ("uefi.log" if efi else "bios.log")
    cmd = ["qemu-system-x86_64", "-m", "2048", "-smp", "2", "-cpu", "max",
           "-accel", "tcg", "-no-reboot", "-display", "none", "-nic", "none",
           "-serial", f"file:{log}", "-cdrom", iso, "-boot", "order=d",
           "-drive", f"file={disk},format=raw,if=virtio,snapshot=on"]
    if efi:
        nvram = tmp / "vars.fd"
        shutil.copyfile("/usr/share/OVMF/OVMF_VARS_4M.fd", nvram)
        cmd += ["-drive", "if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd",
                "-drive", f"if=pflash,format=raw,file={nvram}"]
    try:
        app.run(*cmd, timeout=220)
        app.require(b"ATOM_ROOT_BOOT_OK" in log.read_bytes(), "Missing guest boot marker")
    finally:
        if log.exists():
            print(log.name, log.read_text(errors="replace")[-3500:], flush=True)


def check(tmp):
    fsid = str(uuid.uuid4())
    root = tmp / "root"
    root.mkdir()
    deb = app.stage_package(Path("/input"), tmp)
    # Extra guest tools emulate the original Debian host for the second partition.
    app.PACKAGES.extend(["grub2-common", "mmdebstrap"])
    app.bootstrap(root, deb, fsid, "tester", secrets.token_hex(18))
    shutil.copyfile(app.__file__, root / "root/alongside.py")
    shutil.copyfile(deb, root / "root" / deb.name)
    shutil.copyfile("/input/SHA256SUMS", root / "root/SHA256SUMS")
    (root / "root/menu-test.py").write_text("""
import runpy
module = runpy.run_path("/root/alongside.py")
fsid = module["target"]()["uuid"]
module["update_menu"](fsid)
module["update_menu"](fsid, remove=True)
""")
    units = root / "etc/systemd/system"
    (units / "atom-probe.service").write_text(SERVICE)
    (root / "usr/local/bin/atom-probe").write_text(PROBE)
    app.run("systemctl", "--root", root, "enable", "atom-probe.service")
    disk = tmp / "fixture.raw"
    with disk.open("xb") as image:
        image.truncate(50 * 1024**3)
    app.run("sfdisk", "--no-reread", "--no-tell-kernel", disk,
            input="label: gpt\nstart=2048,size=50331648,type=L\nstart=50333696,size=50331648,type=L\n")
    app.run("mke2fs", "-t", "ext4", "-F", "-b", "4096", "-L", "DEBIAN-FIXTURE",
            "-U", fsid, "-d", root, "-E", "offset=1048576", disk, "6291456")
    app.run("mke2fs", "-t", "ext4", "-F", "-b", "4096", "-L", app.LABEL,
            "-E", f"offset={50333696 * 512}", disk, "6291456")
    # Use the exact menu, select its second entry, keep the first as a trap.
    cfg = tmp / "iso/boot/grub/grub.cfg"
    cfg.parent.mkdir(parents=True)
    extra = subprocess.check_output(["sh"], input=app.menu(fsid), text=True)
    cfg.write_text("set default=1\nmenuentry 'Debian fixture' {\n  halt\n}\n" + extra)
    app.run("grub-script-check", cfg)
    iso = tmp / "grub.iso"
    app.run("grub-mkrescue", "-o", iso, tmp / "iso")
    for efi in (False, True):
        boot(tmp, iso, disk, efi)


if __name__ == "__main__":
    app.require(Path("/.dockerenv").exists(), "Only in a disposable container")
    with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
        check(Path(tmp))
