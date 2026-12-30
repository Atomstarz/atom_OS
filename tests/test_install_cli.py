import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


def load(path):
    spec = importlib.util.spec_from_file_location("test_module",
            Path(__file__).resolve().parents[1] / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


disk = load("desktop/disk.py")
cli = load("installer/launch.py")


class InstallerCLI(unittest.TestCase):
    def test_details_no_follow(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "фильмы\nсериалы"
            folder.mkdir()
            (folder / "test").write_bytes(b"test" * 10000)
            link = Path(work) / "alias"
            link.symlink_to(folder)
            sizes, ok = disk.measure([Path(work)], 1)
            self.assertTrue(ok)
            self.assertGreaterEqual(sizes[folder], 40000)
            self.assertNotIn(link, sizes)
            self.assertEqual(disk.ascii_path(folder, Path(work)), "~/фильмы?сериалы")
            self.assertEqual(disk.size(1024**3), "1.0 ГиБ")

    def test_no_download_for_recovery(self):
        with patch.object(cli.os, "geteuid", return_value=1000), \
                patch.object(cli.updater, "latest") as api, patch.object(cli, "invoke") as invoke:
            cli.launch("remove-menu")
            api.assert_not_called()
            invoke.assert_called_once_with("remove-menu")

    def test_download_errors_never_elevate(self):
        with patch.object(cli.os, "geteuid", return_value=1000), \
                patch.object(cli.updater, "latest", side_effect=ValueError("offline")), \
                patch.object(cli, "invoke") as invoke, self.assertRaises(ValueError):
            try:
                cli.launch("install")
            finally:
                invoke.assert_not_called()

    def test_update_only(self):
        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ, XDG_RUNTIME_DIR=work, clear=True), \
                patch.object(cli.os, "geteuid", return_value=1000), \
                patch.object(cli.updater, "update_package") as update, patch.object(os, "execl") as launch:
            cli.updater.start("update")
            update.assert_called_once()
            launch.assert_not_called()
            update.side_effect = ValueError("offline")
            with self.assertRaises(SystemExit):
                cli.updater.start("update")
            launch.assert_not_called()
