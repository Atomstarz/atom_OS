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
from main import Center, QApplication
from files import Files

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
        self.assertEqual(set(p.profile_path().parent.iterdir()), {p.profile_path(), p.backup_path()})

    def test_restore_keeps_both_good_versions(self):
        second = dict(self.cfg, gap=19)
        p.save(second)
        self.assertIsNone(p.restore())
        self.assertEqual(p.load(), self.cfg)
        self.assertIsNone(p.restore())
        self.assertEqual(p.load(), second)

    def test_restore_damaged_bytes(self):
        p.save(dict(self.cfg, mode=2))
        bad = b"{\xff"
        p.profile_path().write_bytes(bad)
        preserved = p.restore()
        self.assertEqual(Path(preserved).read_bytes(), bad)
        self.assertEqual(p.load(), self.cfg)

    def test_invalid_backup_does_not_change_profile(self):
        p.save(self.cfg)
        p.write(p.backup_path(), "{")
        with self.assertRaises(ValueError):
            p.restore()
        self.assertEqual(p.load(), self.cfg)

    def test_pending_disk_edit_uses_live_rollback(self):
        pending = dict(self.cfg, mode=1)
        p.save(pending)
        p.prepare(self.cfg, self.root)
        os.environ["ATOM_RUNTIME"] = str(self.root)
        wm = Mock()
        wm.apply.side_effect = [OSError(), None]
        with patch("sway_ipc.session", return_value=nullcontext(wm)), self.assertRaises(OSError):
            p.save(pending)
        self.assertEqual(wm.apply.call_args.args, (self.cfg, True))
        self.assertEqual(p.read_profile(self.root / "active.json"), self.cfg)
        self.assertEqual(p.load(), pending)

    def test_two_writers_only_one_can_save_stale_base(self):
        # Both enter through a real process boundary with the same initial draft.
        code = ("import atom_profile as p,sys; old=p.defaults(); "
                "p.save(dict(old, gap=int(sys.argv[1])), old)")
        jobs = [subprocess.Popen([sys.executable, "-c", code, value],
                                 cwd=Path(p.__file__).parent, stderr=subprocess.PIPE)
                for value in ("18", "22")]
        errors = [job.communicate(timeout=10)[1] for job in jobs]
        self.assertEqual(sorted(job.returncode for job in jobs), [0, 1])
        self.assertIn("Профиль изменён", b"".join(errors).decode())
        self.assertIn(p.load()["gap"], (18, 22))

    def test_doctor_is_read_only(self):
        root = Path(__file__).resolve().parents[1]
        r = subprocess.run([str(root/"atom"), "doctor"], capture_output=True, text=True,
                           env=dict(os.environ, WAYLAND_DISPLAY=""))
        self.assertEqual(r.returncode, 1)
        self.assertIn("Сокет Wayland", r.stdout)
        self.assertFalse(p.profile_path().parent.exists())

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
            self.assertIn("Mod1+Shift+Escape exec atom-ui logout", out)
            self.assertIn("gaps inner 12", out)
            self.assertIn("border pixel 2", out)
            self.assertEqual(out.count("for_window"), 2 + int(m != 1))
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
        self.assertEqual(list(self.root.glob("scene*.png")), [self.root / "scene0.png"])
        for i in range(3):
            p.ensure_scene(i, self.root)
            self.assertTrue((self.root / f"scene{i}.png").read_bytes().startswith(b"\x89PNG"))
            with patch("wallpaper.wallpaper") as render:
                p.ensure_scene(i, self.root)
                render.assert_not_called()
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

    def test_terminal_preview_only_uses_draft(self):
        options = self.win.terminal
        options.palette.click()
        options.size.setCurrentIndex(options.size.findData(14))
        options.size.activated[int].emit(options.size.currentIndex())
        self.assertEqual(self.win.cfg["terminal"], dict(palette=False, size=14, lines=0))
        with patch("main.QProcess.startDetached", return_value=True) as start:
            self.win.preview_terminal()
            start.assert_called_once_with("foot", ["--override=font=monospace:size=14"])
        self.assertTrue(p.load()["terminal"]["palette"])
        self.win.reset(self.cfg)
        self.assertEqual(options.value(), self.cfg["terminal"])

    def test_merge_independent_shortcuts(self):
        self.win.key("terminal", "A")
        p.save(dict(self.cfg, keys=dict(self.cfg["keys"], files="B")))
        self.win.sync()
        self.assertEqual(self.win.cfg["keys"]["terminal"], "A")
        self.assertEqual(self.win.cfg["keys"]["files"], "B")
        self.win.commit.click()
        self.assertEqual(self.win.cfg, p.load())

    def test_shortcut_collision_requires_discard(self):
        self.win.key("terminal", "A")
        p.save(dict(self.cfg, keys=dict(self.cfg["keys"], files="A")))
        self.win.sync()
        self.assertFalse(self.win.commit.isEnabled())
        self.assertIn("Конфликт", self.win.message.text())
        self.win.undo.click()
        self.assertEqual(self.win.cfg, p.load())

    def test_conflicting_mode(self):
        self.win.modes.button(2).click()
        p.save(dict(self.cfg, mode=1))
        self.win.sync()
        self.assertEqual(self.win.cfg["mode"], 2)
        self.assertFalse(self.win.commit.isEnabled())
        self.win.undo.click()
        self.assertEqual(self.win.cfg["mode"], 1)

    def test_apply_in_worker(self):
        p.prepare(self.cfg, self.root)
        os.environ["ATOM_RUNTIME"] = str(self.root)
        wm = Mock()
        with patch("sway_ipc.session", return_value=nullcontext(wm)):
            self.win.modes.button(2).click()
            self.win.commit.click()
            self.assertFalse(self.win.isEnabled())
            self.assertTrue(self.win.job.wait(3000))
            app.processEvents()
            self.assertTrue(self.win.isEnabled())
            self.assertEqual(self.win.committed["mode"], 2)
            wm.apply.assert_called_once_with(self.win.cfg, True)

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
