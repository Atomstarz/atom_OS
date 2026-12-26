from contextlib import nullcontext
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
from PyQt5.QtCore import Qt, QCoreApplication, QEvent
from PyQt5.QtTest import QTest
import atom_profile as p
import sway_ipc
from main import Center, Files, QApplication

app = QApplication(["atom-tests"])
app.setStyle("Fusion")


class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=tmp.name, ATOM_RUNTIME="", SWAYSOCK="")
        env.start()
        self.addCleanup(env.stop)
        self.cfg = p.defaults()


class Profile(Sandbox):
    def test_roundtrip(self):
        self.assertEqual(p.load(), self.cfg)
        self.cfg.update(mode=2, gap=32)
        p.save(self.cfg)
        self.assertEqual(p.load(), self.cfg)
        self.assertEqual(p.profile_path().stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(list(p.profile_path().parent.iterdir())), 1)

    def test_bad_field_or_value(self):
        for key, value in (("mode", True), ("mode", -1), ("scene", 3), ("gap", 33),
                           ("accent", "#112233"), ("extra", True)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                p.save({**self.cfg, key: value})
        self.assertFalse(p.profile_path().exists())

    def test_conflict_and_config_injection(self):
        for letter in ("T", "S; exit", "M\nexec true", "ф", "3"):
            self.cfg["keys"]["files"] = letter
            with self.assertRaises(ValueError):
                p.config(self.cfg, self.root)
        with self.assertRaises(ValueError):
            p.config(p.defaults(), Path("/tmp/space name"))

    def test_damaged_file_not_overwritten(self):
        p.write(p.profile_path(), "{")
        with self.assertRaises(ValueError):
            p.save(self.cfg)
        self.assertEqual(p.profile_path().read_text(), "{")

    def test_stale_instance(self):
        new = dict(self.cfg, gap=19)
        p.save(new)
        with self.assertRaises(ValueError):
            p.save(self.cfg, expected=self.cfg)
        self.assertEqual(p.load(), new)

    def test_sway_rules(self):
        for m, rule in enumerate(("[all]", "", '^atom-settings$')):
            out = p.config(dict(self.cfg, mode=m), self.root)
            self.assertIn("exec atom-ui settings", out)
            self.assertIn("Mod1+Shift+Escape exit", out)
            self.assertIn("gaps inner 12", out)
            self.assertEqual(out.count("for_window"), int(m != 1))
            self.assertIn(rule, out)

    def test_other_session_untouched(self):
        os.environ.update(ATOM_RUNTIME=str(self.root), SWAYSOCK="test")
        with patch("sway_ipc.socket.socket"), patch.object(
            sway_ipc.Sway, "request", return_value={"loaded_config_file_name": "/wrong"}
        ) as request:
            with self.assertRaises(ValueError):
                p.save(self.cfg)
            request.assert_called_once_with(sway_ipc.GET_VERSION)
        self.assertFalse((self.root / "sway.conf").exists())

    def test_recover_after_rejected_apply(self):
        os.environ.update(ATOM_RUNTIME=str(self.root), SWAYSOCK="test")
        p.prepare(self.cfg, self.root)
        before = (self.root / "sway.conf").read_bytes()
        wm = Mock()
        wm.apply.side_effect = [OSError(), None]
        with patch("sway_ipc.session", return_value=nullcontext(wm)):
            with self.assertRaises(OSError):
                p.save(dict(self.cfg, mode=2))
            self.assertEqual(wm.apply.call_count, 2)
        self.assertEqual(before, (self.root / "sway.conf").read_bytes())
        self.assertEqual(p.load(), self.cfg)

    def test_window_tree(self):
        tree = {"nodes": [{"app_id": "atom-settings", "id": 4}],
                "floating_nodes": [{"app_id": "foot", "id": 9}]}
        self.assertEqual(list(sway_ipc.layout_commands(tree, 2)), [
            "[con_id=4] floating enable", "[con_id=9] floating disable"])

    def test_generate_assets(self):
        env = dict(os.environ, ATOM_RUNTIME=str(self.root))
        subprocess.run([str(Path(__file__).resolve().parents[1] / "desktop/atom-ui"), "prepare"],
                       env=env, check=True)
        for i in range(3):
            self.assertTrue((self.root / f"scene{i}.png").read_bytes().startswith(b"\x89PNG"))
        self.assertIn("atom-session status", (self.root / "sway.conf").read_text())


class Desktop(Sandbox):
    def setUp(self):
        super().setUp()
        self.win = Center(self.cfg)
        self.win.show()
        app.processEvents()
        self.addCleanup(self.dispose, self.win)

    @staticmethod
    def dispose(win):
        win.hide()
        win.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_pages(self):
        for size in [(924, 636), (600, 460)]:
            self.win.resize(*size)
            for i in range(4):
                self.win.nav.button(i).click()
                app.processEvents()
                self.assertEqual(self.win.stack.currentIndex(), i)
                self.assertFalse(self.win.grab().isNull())

    def test_changes_save_and_undo(self):
        w = self.win
        w.modes.button(1).click()
        w.slider.setValue(20)
        w.scenes.button(2).click()
        w.colors[3].click()
        w.commit.click()
        self.assertEqual(p.load(), dict(self.cfg, gap=20, scene=2, mode=1, accent=p.ACCENTS[3]))
        w.factory.click()
        self.assertEqual(w.cfg, p.defaults())
        w.undo.click()
        self.assertEqual(w.cfg, p.load())

    def test_external_cycle(self):
        self.win.key("terminal", "A")
        p.save(dict(self.cfg, mode=1))
        self.win.sync()
        self.assertEqual(self.win.cfg["mode"], 1)
        self.assertEqual(self.win.cfg["keys"]["terminal"], "A")
        self.assertTrue(self.win.commit.isEnabled())

    def test_duplicate_key(self):
        self.win.key("terminal", "S")
        self.assertFalse(self.win.commit.isEnabled())
        self.assertIn("Занято", self.win.message.text())

    def test_tile_drag(self):
        self.win.modes.button(1).click()
        demo = self.win.demo
        QTest.mousePress(demo, Qt.LeftButton, pos=demo.geometry_for(0).center())
        QTest.mouseRelease(demo, Qt.LeftButton, pos=demo.geometry_for(1).center())
        self.assertEqual(demo.content, [1, 0, 2])

    def test_files(self):
        view = Files()
        view.show()
        view.go(self.root)
        app.processEvents()
        self.assertTrue(view.model.isReadOnly())
        self.assertEqual(view.current, self.root)
        self.dispose(view)
