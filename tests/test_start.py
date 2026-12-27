"""Use local Git repos and actual miniature Debian packages. Never contact GitHub or run apt."""
from contextlib import redirect_stderr
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
import start


def bundle(name="atom-desktop", version="0.3.1+build12", arch="amd64", checksum=None, extra=False):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        (root / "pkg/DEBIAN").mkdir(parents=True)
        (root / "pkg/DEBIAN/control").write_text(
            f"Package: {name}\nVersion: {version}\nArchitecture: {arch}\n"
            "Maintainer: Test <test@example.org>\nDescription: Test desktop\n")
        subprocess.run(["dpkg-deb", "--root-owner-group", "-b", root/"pkg", root/"pkg.deb"],
                       capture_output=True, check=True)
        data = (root/"pkg.deb").read_bytes()
    filename = f"atom-desktop_{version}_amd64.deb"
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr(filename, data)
        archive.writestr("SHA256SUMS", f"{checksum or hashlib.sha256(data).hexdigest()}  {filename}\n")
        if extra:
            archive.writestr("../bad", "unexpected")
    return payload.getvalue()


class PackageTest(unittest.TestCase):
    def setUp(self):
        logs = redirect_stderr(io.StringIO())
        logs.__enter__()
        self.addCleanup(logs.__exit__, None, None, None)

    def test_only_successful_main_push(self):
        run = dict(head_branch="main", event="push", conclusion="success",
                   status="completed", id=45, run_number=12)
        with patch("start.api", return_value={"workflow_runs": [run]}) as api:
            self.assertEqual(start.latest(), (45, 12))
            self.assertIn("workflows/check.yml/runs?", api.call_args.args[0])
            self.assertIn("status=success", api.call_args.args[0])
        for bad in (dict(head_branch="dev"), dict(event="pull_request"), dict(conclusion="failure"),
                    dict(status="in_progress"), dict(id="../id")):
            with patch("start.api", return_value={"workflow_runs": [run | bad]}), self.assertRaises(ValueError):
                start.latest()

    def test_download_digest_and_expiration(self):
        raw = b"abc"
        item = dict(name=start.ARTIFACT, id=1, expired=False, size_in_bytes=len(raw),
                    digest="sha256:" + hashlib.sha256(raw).hexdigest())
        with patch("start.api", side_effect=[{"artifacts": [item]}, raw]):
            self.assertEqual(start.download(2), raw)
        for override in (dict(name="atom-live-amd64"), dict(expired=True), dict(digest="sha256:abc"),
                         dict(size_in_bytes=start.MAX_SIZE+1), dict(id="../id")):
            with patch("start.api", side_effect=[{"artifacts": [item | override]}, raw]), self.assertRaises(ValueError):
                start.download(2)

    def test_reject_bad_packages(self):
        with tempfile.TemporaryDirectory() as work:
            for opts in (dict(name="other"), dict(arch="arm64"), dict(version="0.3.1+build11"),
                         dict(checksum="bad"), dict(extra=True)):
                with self.subTest(opts), self.assertRaises(ValueError):
                    start.unpack(bundle(**opts), Path(work), 12)

    def test_current_or_newer_build_skips_download(self):
        with patch("start.installed_version", return_value="0.3.1+build12"), patch("start.download") as get:
            for number in (11, 12):
                with patch("start.latest", return_value=(123, number)):
                    start.update_package()
            get.assert_not_called()

    def test_upgrade_and_no_downgrade(self):
        payload = bundle()
        real_run = subprocess.run
        installs = []

        def intercept(args, **kwargs):
            if args[0] != "/usr/bin/sudo":
                return real_run(args, **kwargs)
            self.assertEqual(args[1:4], ["/usr/bin/apt-get", "--no-remove", "install"])
            self.assertTrue(args[4].is_file())
            installs.append(args[4])

        with patch("start.subprocess.run", side_effect=intercept), patch("start.latest", return_value=(23, 12)), \
                patch("start.download", return_value=payload), patch("start.installed_version",
                    side_effect=["0.3.2", "0.3.1+build9", "0.3.1+build12"]):
            start.update_package()
            self.assertFalse(installs)
            start.update_package()
            self.assertEqual(len(installs), 1)
            self.assertFalse(installs[0].exists())

    def test_first_install_only_launches_after_success(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(Path, "is_socket", return_value=True), \
                patch.dict(os.environ, XDG_RUNTIME_DIR=temp, WAYLAND_DISPLAY="wl", clear=True), \
                patch("start.os.geteuid", return_value=1000), patch("start.os.execl") as launch:
            with patch("start.update_package", side_effect=ValueError("offline")), self.assertRaises(SystemExit):
                start.start("install")
            launch.assert_not_called()
            with patch("start.update_package") as install:
                start.start("install")
                install.assert_called_once()
            launch.assert_called_once_with("/usr/bin/atom-desktop", "/usr/bin/atom-desktop", "session")

    def test_package_status_from_dpkg(self):
        with tempfile.TemporaryDirectory() as db, patch.dict(os.environ, DPKG_ADMINDIR=db):
            status = Path(db) / "status"
            status.touch()
            self.assertEqual(start.installed_version(), "")
            record = ("Package: atom-desktop\nStatus: install ok installed\nArchitecture: amd64\n"
                      "Version: 0.3.1+build11\nMaintainer: Test <test@example.org>\nDescription: Test\n\n")
            status.write_text(record)
            self.assertEqual(start.installed_version(), "0.3.1+build11")
            status.write_text(record.replace("ok installed", "ok unpacked"))
            with self.assertRaises(SystemExit):
                start.installed_version()

    def test_failed_install_does_not_launch(self):
        real_run = subprocess.run

        def reject(args, **kwargs):
            if args[0] == "/usr/bin/sudo":
                raise subprocess.CalledProcessError(1, args)
            return real_run(args, **kwargs)

        with patch("start.latest", return_value=(44, 12)), patch("start.download", return_value=bundle()), \
                patch("start.installed_version", return_value="0.3.0"), \
                patch("start.subprocess.run", side_effect=reject), self.assertRaises(SystemExit):
            start.update_package()

    def test_nested_or_no_wayland_cannot_update(self):
        with patch("start.os.geteuid", return_value=1000), patch("start.update_package") as update:
            for env in ({"ATOM_RUNTIME": "/tmp/test"}, {"WAYLAND_DISPLAY": ""}):
                with patch.dict(os.environ, env, clear=True), self.assertRaises(SystemExit):
                    start.start("package")
            update.assert_not_called()

    def test_launch_once_after_check_or_network_failure(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(Path, "is_socket", return_value=True):
            for error in (None, subprocess.TimeoutExpired("gh", 7), ValueError("Нет сети"), zipfile.BadZipFile()):
                with patch.dict(os.environ, XDG_RUNTIME_DIR=temp, WAYLAND_DISPLAY="wl", clear=True), \
                        patch("start.os.geteuid", return_value=1000), patch("start.os.execl") as launch, \
                        patch("start.update_package", side_effect=error) as update:
                    start.start("package")
                    update.assert_called_once()
                    launch.assert_called_once_with("/usr/bin/atom-desktop", "/usr/bin/atom-desktop", "session")


class SourceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.remote = Path(tmp.name) / "remote"
        self.local = Path(tmp.name) / "local clone"
        self.git("init", "-q", "-b", "main", self.remote)
        self.save("first")
        self.git("clone", "--quiet", self.remote, self.local)
        self.save("new")

    @staticmethod
    def git(*args):
        subprocess.run(["git", "-c", "user.email=test@example.org", "-c", "user.name=Test",
                        "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)

    def save(self, data):
        (self.remote/"data").write_text(data)
        self.git("-C", self.remote, "add", "data")
        self.git("-C", self.remote, "commit", "-qm", data)

    def test_fast_forward(self):
        with redirect_stderr(io.StringIO()):
            start.update_source(self.local)
        self.assertEqual((self.local/"data").read_text(), "new")

    def test_local_changes_and_branches_are_preserved(self):
        (self.local/"data").write_text("mine")
        with self.assertRaises(ValueError):
            start.update_source(self.local)
        self.assertEqual((self.local/"data").read_text(), "mine")
        self.git("-C", self.local, "checkout", "-qb", "work")
        self.git("-C", self.local, "commit", "-am", "mine")
        with self.assertRaises(ValueError):
            start.update_source(self.local)
        self.assertEqual((self.local/"data").read_text(), "mine")
