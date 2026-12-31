"""Simulate the Live tty setup without touching passwords, groups or disks."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "desktop"))
import packages


class Live(unittest.TestCase):
    def setup_tty(self, args, status="P", result=0, live=True):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            if live:
                (root/"live").touch()
            (root/"cmdline").write_text("boot=live " + args + " console=tty0\n")
            script = (ROOT/"live"/"atom-live-admin").read_text()
            for src, dst in (("/etc/atom-live", "live"), ("/proc/cmdline", "cmdline"),
                             ("/usr/bin/passwd", "./password"), ("/usr/bin/gpasswd", "./group"),
                             ("/dev/kmsg", "messages"), ("sleep 2", ":")):
                script = script.replace(src, dst)
            for name, body in (("password", f'echo "$@" >>calls\ncase "$1" in\n'
                                 f'-S) echo "atom {status} ..." ;; atom) exit {result} ;; esac'),
                               ("group", 'echo "$@" >>calls')):
                path = root/name
                path.write_text("#!/bin/sh\n" + body + "\n")
                path.chmod(0o700)
            self.assertNotIn("/usr/bin/", script)
            subprocess.run(["/bin/sh", "-c", script], cwd=root,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=4)
            return (root/"calls").read_text().splitlines() if (root/"calls").exists() else []

    def test_exact_boot_option_and_live_image_required(self):
        for arg in ("", "atom.admin=0", "atom.admin=10", "xatom.admin=1", "atomXadmin=1"):
            self.assertEqual(self.setup_tty(arg), [])
        self.assertEqual(self.setup_tty("atom.admin=1", live=False), [])

    def test_only_successful_nonempty_password_grants_membership(self):
        self.assertEqual(self.setup_tty("atom.admin=1"), ["atom", "-S atom", "-a atom sudo"])
        self.assertEqual(self.setup_tty("atom.admin=1", result=1), ["atom", "-l atom"])
        for status in ("NP", "L"):
            self.assertEqual(self.setup_tty("atom.admin=1", status), ["atom", "-S atom", "-l atom"])

    @patch.dict(os.environ, WAYLAND_DISPLAY="wayland-0")
    @patch("packages.os.access", return_value=True)
    @patch("packages.grp.getgrnam", return_value=Mock(gr_gid=27))
    def test_catalog_mode_tracks_actual_session_groups(self, group, access):
        with patch.object(Path, "exists", return_value=True):
            with patch("packages.os.getgroups", return_value=[1000]):
                self.assertIn("Только просмотр", packages.available())
            with patch("packages.os.getgroups", return_value=[1000, 27]):
                self.assertEqual(packages.available(), "")
                self.assertIn("SSD", packages.live_hint())
            group.side_effect = KeyError
            self.assertIn("Только просмотр", packages.available())
        with patch.object(Path, "exists", return_value=False):
            self.assertEqual(packages.available(), "")
            self.assertFalse(packages.live_admin())
