import hashlib
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("alongside",
        Path(__file__).resolve().parents[1] / "installer/alongside.py")
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
UID = "e9c2c11c-2a66-4bdb-9863-d750c8431bce"
DEVICE = dict(uuid=UID, type="part", parttype=app.LINUX_DATA, fstype="ext4",
              label="ATOM-ROOT", mountpoints=[None], size=40*1024**3, ro=False, rm=False)
OLD = b"menuentry 'Debian' --id gnulinux-simple-1234 { true; }\n"


class Alongside(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = self.root / "grub.cfg"
        self.cfg.write_bytes(OLD)
        self.hook = self.root / "42_atom_os"
        overrides = patch.multiple(app, HOOK=self.hook, CONFIG=self.cfg)
        overrides.start()
        self.addCleanup(overrides.stop)

    def test_partition(self):
        self.assertEqual(app.choose([DEVICE]), DEVICE)
        for changes in (dict(mountpoints=["/"]), dict(mountpoints=["/home"]),
                        dict(mountpoints=["[SWAP]"]), dict(type="disk"),
                        dict(type="crypt"), dict(parttype="efi"), dict(ro=True),
                        dict(fstype="vfat"), dict(rm=True), dict(label="Debian"),
                        dict(size=8*1024**3), dict(uuid=None), dict(uuid="junk")):
            with self.subTest(**changes), self.assertRaises(ValueError):
                app.choose([DEVICE | changes])

    def test_ambiguity(self):
        for other in ({"label": None}, {"uuid": "different"}):
            with self.assertRaises(ValueError):
                app.choose([DEVICE, DEVICE | other])

    def test_mounted_identity_and_cleanup(self):
        with patch.object(app, "run") as call, patch.object(app, "output", return_value="8:2"), \
                patch.object(app.tempfile, "mkdtemp", return_value=str(self.root / "mount")):
            (self.root / "mount").mkdir()
            with self.assertRaises(ValueError):
                with app.mounted({"path": "/dev/fake", "maj:min": "8:4"}):
                    self.fail("unexpected mount")
            self.assertIn("ro,noload,nodev,nosuid,noexec", call.call_args_list[0].args)
            self.assertEqual(call.call_args.args[0], "umount")

    def test_hidden_and_recovered_files(self):
        path = self.root / "partition"
        path.mkdir()
        (path / "lost+found").mkdir()
        app.empty(path)
        for name in (".config", "lost+found/data", "etc"):
            entry = path / name
            entry.touch()
            with self.assertRaises(ValueError):
                app.empty(path)
            entry.unlink()
        (path / "lost+found").rmdir()
        (path / "lost+found").symlink_to(self.root)
        with self.assertRaises(ValueError):
            app.empty(path)

    def test_package(self):
        meta = self.root / "pkg/DEBIAN"
        meta.mkdir(parents=True)
        (meta / "control").write_text("Package: atom-desktop\nVersion: 0.15.0\n"
             "Architecture: amd64\nMaintainer: Test <test@example.org>\nDescription: fixture\n")
        deb = self.root / "atom-desktop_0.15.0+build40_amd64.deb"
        app.run("dpkg-deb", "--build", "--root-owner-group", meta.parent, deb)
        dest = self.root / "dest"
        dest.mkdir()
        checksum = hashlib.sha256(deb.read_bytes()).hexdigest()
        sums = self.root / "SHA256SUMS"
        sums.write_text(f"{checksum}  {deb.name}\n")
        self.assertEqual(app.stage_package(self.root, dest).read_bytes(), deb.read_bytes())
        deb.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "сумма"):
            app.stage_package(self.root, dest)
        sums.write_text(f"{checksum}  ../{deb.name}\n")
        with self.assertRaises(ValueError):
            app.stage_package(self.root, dest)

    def test_login(self):
        for name in ("root", "alan;echo", "a/b", "--help", "A", "alan\n"):
            with self.assertRaises(ValueError):
                app.check_user(name)
        app.check_user("alan")
        subprocess.run(["sh", "-n"], input=app.PROFILE, text=True, check=True)

    def test_boot_files(self):
        for path in ("etc", "usr/bin", "boot"):
            (self.root / path).mkdir(parents=True)
        (self.root / "etc/atom-root").write_text(UID)
        (self.root / "usr/bin/atom-desktop").touch()
        for path in ("vmlinuz", "initrd.img"):
            target = "boot/" + path + "-6.12.0-amd64"
            (self.root / target).write_bytes(b"test")
            (self.root / path).symlink_to(target)
        app.check_root(self.root, UID)
        (self.root / "initrd.img").unlink()
        with self.assertRaises(ValueError):
            app.check_root(self.root, UID)

    def generate(self, *args):
        if args[0] == "grub-mkconfig":
            extra = subprocess.check_output([self.hook]) if self.hook.exists() else b""
            args[-1].write_bytes(OLD + extra)
        elif args[0] != "grub-script-check":
            self.fail(str(args))

    def test_menu_roundtrip(self):
        with patch.object(app, "run", self.generate):
            app.update_menu(UID)
            data = self.cfg.read_text()
            self.assertIn("root=UUID=" + UID, data)
            self.assertIn("timeout_style=menu", data)
            self.assertIn("initrd /initrd.img", data)
            self.assertIn("Debian", data)
            with self.assertRaises(FileExistsError):
                app.update_menu(UID)
            self.assertEqual(next(self.root.glob("atom-backup-*/grub.cfg")).read_bytes(), OLD)
            app.update_menu(UID, remove=True)
            self.assertEqual(self.cfg.read_bytes(), OLD)
            self.assertFalse(self.hook.exists())

    def test_rollback(self):
        for remove in (False, True):
            if remove:
                self.hook.write_text(app.menu(UID))
            with patch.object(app, "run", side_effect=OSError("interrupted")), self.assertRaises(OSError):
                app.update_menu(UID, remove)
            self.assertEqual(self.cfg.read_bytes(), OLD)
            self.assertEqual(self.hook.exists(), remove)

    def test_reject_lost_debian(self):
        def generate(*args):
            if args[0] == "grub-mkconfig":
                args[-1].write_text(app.menu(UID))
        with patch.object(app, "run", generate), self.assertRaises(ValueError):
            app.update_menu(UID)
        self.assertFalse(self.hook.exists())
        self.assertEqual(self.cfg.read_bytes(), OLD)

    def test_foreign_hook(self):
        self.hook.write_text("custom")
        with self.assertRaises(ValueError):
            app.update_menu(UID, remove=True)
        self.assertEqual(self.hook.read_text(), "custom")

    def test_no_interpolation(self):
        with self.assertRaises(ValueError):
            app.menu(UID + "; echo error")

    def test_refuse_mismatched_kernel(self):
        for path in ("etc", "usr/bin", "boot"):
            (self.root / path).mkdir(parents=True)
        (self.root / "etc/atom-root").write_text(UID)
        (self.root / "usr/bin/atom-desktop").touch()
        for name, version in (("vmlinuz", "1"), ("initrd.img", "2")):
            target = f"boot/{name}-{version}"
            (self.root / target).write_bytes(b"test")
            (self.root / name).symlink_to(target)
        with self.assertRaisesRegex(ValueError, "Версии"):
            app.check_root(self.root, UID)

    def test_plan_and_confirmation_do_not_write(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        device = DEVICE | {"path": "/dev/fake"}
        args = SimpleNamespace(action="plan", package_dir=self.root, user="alan")
        root = self.root / "empty"
        root.mkdir()
        with patch.object(app, "check_host"), patch.object(app, "target", return_value=device), \
                patch.object(app, "mounted", side_effect=lambda d: nullcontext(root)) as mounted, \
                patch.object(app.shutil, "which", return_value="/usr/bin/mmdebstrap"), \
                patch.object(app, "stage_package", return_value=Path("ok.deb")), \
                patch.object(app, "output", return_value=UID), patch.object(app, "run") as run, \
                patch.object(app.tempfile, "TemporaryDirectory", side_effect=lambda **kw: nullcontext(str(self.root))), \
                patch.object(app, "confirm", side_effect=ValueError("cancelled")) as confirm, \
                patch.object(app, "bootstrap") as install, patch.object(app, "update_menu") as update:
            app.execute(args)
            confirm.assert_not_called()
            args.action = "install"
            with self.assertRaisesRegex(ValueError, "cancelled"):
                app.execute(args)
            confirm.assert_called_once_with("INSTALL " + UID)
            self.assertEqual(mounted.call_count, 2)
            self.assertTrue(all(c.args == (device,) and not c.kwargs for c in mounted.call_args_list))
            self.assertTrue(all(c.args == ("e2fsck", "-fn", "/dev/fake") for c in run.call_args_list))
            install.assert_not_called()
            update.assert_not_called()
