"""Regression cases for interrupted transfers, temporary profiles and key bindings."""
from contextlib import nullcontext
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
from PyQt5.QtCore import Qt, QCoreApplication, QEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QMessageBox
import atom_profile as profile
import files
import places
import main

app = QApplication.instance() or QApplication(["atom-tests"])


class Work(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=tmp.name, ATOM_RUNTIME="", SWAYSOCK="")
        env.start()
        self.addCleanup(env.stop)
        self.cfg = profile.defaults()
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()

    def widget(self, view):
        view.show()
        app.processEvents()
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(view.deleteLater)
        return view


class Session(Work):
    def test_bad_profile_preserved_through_temporary_save(self):
        original = profile.profile_path()
        backup = profile.backup_path()
        profile.write(original, "{ broken")
        profile.write(backup, profile.encode(dict(self.cfg, gap=19)))
        os.environ["ATOM_RUNTIME"] = str(self.runtime)
        self.assertIn("профиль", profile.prepare_session(self.runtime))
        self.assertTrue(profile.temporary_profile())
        self.assertEqual(profile.load(), self.cfg)
        with patch("sway_ipc.session", return_value=nullcontext(Mock())):
            profile.save(dict(self.cfg, gap=4))
        self.assertEqual(profile.load()["gap"], 4)
        self.assertEqual(original.read_text(), "{ broken")
        self.assertEqual(profile.read_profile(backup)["gap"], 19)
        del os.environ["ATOM_RUNTIME"]
        self.assertFalse(profile.temporary_profile())
        damaged = profile.restore()
        self.assertEqual(Path(damaged).read_text(), "{ broken")
        self.assertEqual(profile.load()["gap"], 19)

    def test_safe_keeps_original_profile_and_uses_defaults(self):
        profile.save(dict(self.cfg, mode=2))
        source = profile.profile_path()
        before = source.read_bytes()
        os.environ.update(ATOM_RUNTIME=str(self.runtime), ATOM_SAFE="1")
        ui = Path(profile.__file__).parent / "atom-ui"
        result = subprocess.run([ui, "prepare"], capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(profile.read_profile(self.runtime / "active.json"), self.cfg)
        self.assertEqual(source.read_bytes(), before)
        self.assertTrue(profile.temporary_profile())
        self.assertIn(self.runtime, profile.profile_path().parents)

    def test_normal_start_keeps_saved_settings(self):
        profile.save(dict(self.cfg, gap=7))
        os.environ["ATOM_RUNTIME"] = str(self.runtime)
        self.assertIsNone(profile.prepare_session(self.runtime))
        self.assertFalse(profile.temporary_profile())
        self.assertEqual(profile.read_profile(self.runtime/"active.json")["gap"], 7)

    def test_invalid_key_binding_is_refused(self):
        for value in ("Super+L", "Alt+T", "Alt+Shift+F1", "+X", "Ctrl+A", "Super+Z; exit",
                      "Ctrl+Alt+Z\nexec true", "Mod4+T", ["T"], None):
            self.cfg["keys"]["terminal"] = value
            with self.subTest(value), self.assertRaises(ValueError):
                profile.config(self.cfg, self.runtime)

    def test_custom_keys_are_independent_and_disabling_keeps_fallbacks(self):
        self.cfg["keys"].update(files="Super+T", cycle="Ctrl+Alt+T", settings="Ctrl+Super+T",
                                close="Alt+Shift+T", monitor="Super+Shift+T", launcher="Off", float="Off")
        rules = profile.config(self.cfg, self.runtime)
        for group in profile.MODIFIERS.values():
            self.assertIn(f"--to-code {group}+t ", rules)
        self.assertIn("Mod1+space exec atom-ui launcher", rules)
        self.assertNotIn("floating toggle", rules)
        self.assertNotIn("Mod1+p exec atom-ui launcher", rules)
        profile.save(self.cfg)
        self.assertEqual(profile.load(), self.cfg)

    def test_reenable_after_old_key_was_reassigned(self):
        center = self.widget(main.Center(self.cfg))
        center.key("files", "Off")
        center.key("monitor", "F")
        mod = center.modifiers["files"]
        mod.setCurrentIndex(mod.findData("Alt"))
        center.read_key("files")
        self.assertNotIn(center.cfg["keys"]["files"], ("F", "Off"))
        self.assertEqual(center.cfg["keys"]["monitor"], "F")

    def test_modifier_edit_save_conflict_and_undo(self):
        center = self.widget(main.Center(self.cfg))
        center.select(2)
        box = center.modifiers["files"]
        box.setCurrentIndex(box.findData("Super"))
        box.activated[int].emit(box.currentIndex())
        self.assertEqual(center.cfg["keys"]["files"], "Super+F")
        center.key("terminal", "Super+F")
        self.assertIn("Занято", center.message.text())
        self.assertEqual(center.cfg["keys"]["terminal"], "T")
        center.key("files", "Super+L")
        self.assertEqual(center.combos["files"].currentText(), "F")
        center.commit.click()
        self.assertEqual(profile.load()["keys"]["files"], "Super+F")
        center.key("files", "Off")
        self.assertFalse(center.combos["files"].isEnabled())
        center.undo.click()
        self.assertEqual(box.currentData(), "Super")
        self.assertTrue(center.combos["files"].isEnabled())


class FileOperations(Work):
    def setUp(self):
        super().setUp()
        self.source = self.root / "рабочие материалы"
        self.source.mkdir()
        self.dest = self.root / "вторая папка"
        self.dest.mkdir()
        self.doc = self.source / "тест.txt"
        self.doc.write_text("original")

    def test_bookmarks_across_windows_and_safe_mode(self):
        a = self.widget(files.Files())
        a.go(self.source)
        a.show()
        QTest.keyClick(a.page.view, Qt.Key_D, Qt.ControlModifier)
        self.assertEqual(places.read(), [self.source])
        b = self.widget(files.Files())
        b.go(self.dest)
        b.pin(self.dest, True)
        a.pin(self.source, True)
        self.assertEqual(places.read(), [self.source, self.dest])
        self.assertEqual(places.path().stat().st_mode & 0o777, 0o600)
        self.assertFalse(profile.profile_path().exists())
        self.assertNotIn(str(self.source), profile.encode(self.cfg))
        (self.runtime/"temporary").mkdir()
        with patch.dict(os.environ, ATOM_RUNTIME=str(self.runtime)):
            self.assertEqual(places.read(), [])
            places.change(self.root, True)
            self.assertEqual(places.read(), [self.root])
        self.assertEqual(places.read(), [self.source, self.dest])

    def test_open_bookmark_in_tab_and_forget_missing_drive(self):
        folder = self.root/"Music & Code"
        folder.mkdir()
        view = self.widget(files.Files())
        view.go(self.source)
        view.pin(self.dest, True)
        view.pin(folder, True)
        with patch.object(files.QMenu, "exec_", return_value=None) as popup:
            view.bookmarks()
            menu = view.findChildren(files.QMenu)[0]
            direct = [a for a in menu.actions() if "Music" in a.text()]
            self.assertIn("&&", direct[0].text())
            direct[0].trigger()
            self.assertEqual(view.current, folder)
            menu.actions()[-2].menu().actions()[0].trigger()
            self.assertEqual(view.current, self.dest)
            self.assertEqual(view.tabs.count(), 2)
            folder.rmdir()
            direct[0].trigger()
            self.assertEqual(view.current, self.dest)
            self.assertIn("недоступна", view.note.text())
            menu.actions()[-1].menu().actions()[1].trigger()
            self.assertEqual(places.read(), [self.dest])
            popup.assert_called_once()
        view.pin(self.dest, False)
        self.assertTrue(self.dest.is_dir())
        self.assertTrue(self.doc.is_file())

    def test_bookmark_limit_keeps_existing_folders(self):
        full = [self.root/str(n) for n in range(places.LIMIT)]
        for folder in full:
            folder.mkdir()
            self.assertTrue(places.change(folder, True))
        self.assertFalse(places.change(full[-1], True))
        with self.assertRaises(ValueError):
            places.change(self.source, True)
        self.assertEqual(places.read(), full)
        self.assertTrue(places.change(full[0], False))
        self.assertTrue(places.change(self.source, True))
        self.assertEqual(places.read(), full[1:] + [self.source])

    def test_invalid_bookmark_file_is_not_overwritten(self):
        view = self.widget(files.Files())
        for raw in ('{bad', '["relative"]', '["/tmp", "/tmp"]', '["/tmp/../other"]',
                    '["/a", 3]', 'x'*(places.MAX_BYTES+1)):
            profile.write(places.path(), raw)
            view.pin(self.dest, True)
            self.assertEqual(places.path().read_text(), raw)
        places.path().unlink()
        places.path().symlink_to(self.doc)
        view.pin(self.dest, True)
        self.assertTrue(places.path().is_symlink())
        self.assertEqual(self.doc.read_text(), "original")

    def test_refresh_folder_keeps_tab_path_and_filter(self):
        view = self.widget(files.Files())
        view.go(self.source)
        page = view.page
        page.find()
        page.query.setText("тест")
        self.filtered(view, {"тест.txt"})
        history = list(page.stack)
        for target in (page.view, page.query, view.path):
            if target is view.path:
                QTest.keyClick(page.view, Qt.Key_L, Qt.ControlModifier)
            else:
                target.setFocus()
            self.assertTrue(target.hasFocus())
            with patch.object(page, "reload", wraps=page.reload) as read:
                QTest.keyClick(target, Qt.Key_R, Qt.ControlModifier)
                read.assert_called_once_with()
            self.wait_loaded(page)
        self.assertEqual(page.stack, history)
        self.assertEqual(view.current, self.source)
        self.assertEqual(page.query.text(), "тест")
        self.filtered(view, {"тест.txt"})
        self.assertTrue(page.view.hasFocus())

    def wait_loaded(self, page):
        for _ in range(100):
            QTest.qWait(15)
            if not page.loading:
                return
        self.fail("Folder loading did not complete")

    def test_reload_root_finishes_and_does_not_visit_other_directories(self):
        view = self.widget(files.Files())
        view.go(Path("/"))
        page = view.page
        self.wait_loaded(page)
        loaded = []
        page.model.directoryLoaded.connect(loaded.append)
        page.reload()
        self.wait_loaded(page)
        self.assertIn("/", loaded)
        self.assertEqual(page.model.rootPath(), "/")
        self.assertEqual(page.model.filePath(page.view.rootIndex()), "/")

    def filtered(self, view, expected):
        for _ in range(120):
            QTest.qWait(15)
            root = view.page.view.rootIndex()
            m = view.model
            actual = {m.fileName(m.index(i, 0, root)) for i in range(m.rowCount(root))}
            if not view.page.delay.isActive() and actual == expected:
                return
        self.fail(f"{actual} != {expected}")

    def test_filter_enter_before_directory_loaded_waits_for_last_sorted_batch(self):
        view = self.widget(files.Files())
        # Press Enter before processing any of the model's queued file batches.
        for folder, query, expected in ((self.source, "ТЕСТ", self.doc),
                                        (self.dest, "report", self.dest/"report-000.txt")):
            for n in range(299, -1, -1):
                (folder/f"report-{n:03}.txt").touch()
            view.go(folder)
            page = view.page
            page.find()
            page.query.setText(query)
            QTest.keyClick(page.query, Qt.Key_Return)
            for _ in range(100):
                QTest.qWait(15)
                if view.selected():
                    break
            self.assertEqual(view.selected(), [expected])
            self.assertTrue(page.view.hasFocus())

    def test_pending_enter_does_not_follow_the_user_to_another_tab(self):
        view = self.widget(files.Files())
        view.go(self.source)
        first = view.page
        first.find()
        first.query.setText("тест")
        QTest.keyClick(first.query, Qt.Key_Return)
        view.new_tab(self.dest)
        for _ in range(100):
            QTest.qWait(15)
            if not first.request_select and not first.loading:
                break
        self.assertFalse(first.request_select)
        self.assertFalse(first.view.selectionModel().hasSelection())
        self.assertTrue(view.page.view.hasFocus())
        self.assertEqual(view.current, self.dest)

    def test_filter_per_tab_and_enter_escape(self):
        (self.source/"ТЕСТЫ").mkdir()
        (self.source/"сводка").touch()
        view = self.widget(files.Files())
        view.go(self.source)
        first = view.page
        self.filtered(view, {"тест.txt", "ТЕСТЫ", "сводка"})
        QTest.keyClick(first.view, Qt.Key_F, Qt.ControlModifier)
        self.assertTrue(first.query.hasFocus())
        first.query.setText("тЕст")
        self.filtered(view, {"тест.txt", "ТЕСТЫ"})
        self.assertIn("2", first.found.text())
        view.new_tab()
        self.assertTrue(view.page.findbar.isHidden())
        self.filtered(view, {"тест.txt", "ТЕСТЫ", "сводка"})
        view.close_tab(1)
        self.assertEqual(view.page.query.text(), "тЕст")
        first.find()
        first.query.setText(".txt")
        QTest.keyClick(first.query, Qt.Key_Return)
        QTest.qWait(40)
        self.assertEqual(view.selected(), [self.doc])
        self.assertTrue(first.view.hasFocus())
        QTest.keyClick(first.view, Qt.Key_Escape)
        self.assertTrue(first.findbar.isHidden())
        self.assertFalse(view.selected())
        self.filtered(view, {"тест.txt", "ТЕСТЫ", "сводка"})

    def test_filter_globs_are_literal_and_hidden_files_stay_hidden(self):
        for mark in ("*", "?", "[", "]"):
            (self.source/("test"+mark)).touch()
        (self.source/".test*").touch()
        view = self.widget(files.Files())
        view.go(self.source)
        view.location()
        QTest.keyClick(view.path, Qt.Key_F, Qt.ControlModifier)
        self.assertTrue(view.page.query.hasFocus())
        for mark in ("?", "[", "]", "*"):
            view.page.query.setText(mark)
            self.filtered(view, {"test"+mark})
        QTest.keyClick(view.page.query, Qt.Key_H, Qt.ControlModifier)
        self.filtered(view, {"test*", ".test*"})
        view.page.query.setText("новый запрос")
        view.go(self.dest)
        self.assertTrue(view.page.findbar.isHidden())
        self.assertFalse(view.page.delay.isActive())
        self.assertFalse(view.model.nameFilters())

    def test_filter_input_coalesces_and_never_opens_on_empty(self):
        view = self.widget(files.Files())
        view.go(self.source)
        view.page.find()
        with patch.object(view.model, "setNameFilters", wraps=view.model.setNameFilters) as changes:
            QTest.keyClicks(view.page.query, "unrelated")
            self.filtered(view, set())
            self.assertEqual(changes.call_count, 1)
        QTest.keyClick(view.page.query, Qt.Key_Return)
        QTest.qWait(40)
        self.assertFalse(view.selected())
        self.assertTrue(view.page.query.hasFocus())
        QTest.keyClick(view.page.query, Qt.Key_Escape)
        self.assertTrue(view.page.findbar.isHidden())
        self.filtered(view, {"тест.txt"})

    def test_missing_source_stops_entire_move(self):
        with self.assertRaises(FileNotFoundError):
            files.transfer([self.doc, self.source/"gone"], self.dest, True)
        self.assertFalse(list(self.dest.iterdir()))
        self.assertEqual(self.doc.read_text(), "original")

    def test_failed_directory_copy_does_not_publish_partial_data(self):
        bad = self.source / "folder"
        bad.mkdir()
        os.mkfifo(bad / "pipe")
        with self.assertRaises(ValueError):
            files.transfer([self.doc, bad], self.dest)
        self.assertFalse(list(self.dest.iterdir()))
        self.assertTrue(self.doc.exists())

    def test_new_file_appears_while_copy_runs(self):
        real_copy = files.copy_entry
        target = self.dest / self.doc.name

        def late_change(*args):
            real_copy(*args)
            self.assertFalse(target.exists())
            target.write_text("someone else")

        with patch("files.copy_entry", side_effect=late_change), self.assertRaises(FileExistsError):
            files.transfer([self.doc], self.dest)
        self.assertEqual(target.read_text(), "someone else")
        self.assertEqual(list(self.dest.iterdir()), [target])

    def test_escape_aborts_copy_and_removes_work_files(self):
        view = self.widget(files.Files())
        view.go(self.dest)
        view.page.find()
        view.page.query.setText("test")
        gate, entered = threading.Event(), threading.Event()

        def slow_copy(src, target, progress):
            target.write_text("partial")
            entered.set()
            gate.wait(4)
            progress.check_cancelled()

        with patch("files.copy_entry", side_effect=slow_copy):
            view.run(lambda job: files.transfer([self.doc], self.dest, progress=job), copying=True)
            try:
                self.assertTrue(entered.wait(2))
                self.assertFalse((self.dest / self.doc.name).exists())
                self.assertTrue(view.stop.isVisible())
                QTest.keyClick(view, Qt.Key_Escape)
            finally:
                gate.set()
                view.job.wait(3000)
                app.processEvents()
        self.assertIsNone(view.job)
        self.assertIn("отменено", view.note.text())
        self.assertTrue(view.tabs.isEnabled())
        self.assertFalse(list(self.dest.iterdir()))
        self.assertTrue(self.doc.exists())

    def test_forward_history_and_reopen(self):
        view = self.widget(files.Files())
        view.go(self.source)
        view.go(self.dest)
        view.back()
        self.assertEqual(view.current, self.source)
        QTest.keyClick(view.page.view, Qt.Key_Right, Qt.AltModifier)
        self.assertEqual(view.current, self.dest)
        view.back()
        view.go(self.root)
        view.forward()
        self.assertEqual(view.current, self.root)
        view.new_tab()
        view.go(self.source)
        view.close_tab(1)
        QTest.keyClick(view.page.view, Qt.Key_T, Qt.ControlModifier | Qt.ShiftModifier)
        self.assertEqual(view.current, self.source)
        self.assertEqual(view.tabs.count(), 2)

    def test_cut_clears_only_the_original_clipboard(self):
        view = self.widget(files.Files())
        view.go(self.dest)
        clipboard = app.clipboard()
        self.addCleanup(clipboard.clear)
        for change in (False, True):
            with patch.object(view, "selected", return_value=[self.doc]):
                view.copy(True)
            with patch("files.QMessageBox.question", return_value=QMessageBox.Yes):
                view.paste()
            if change:
                clipboard.setText("new")
            self.assertTrue(view.job.wait(3000))
            app.processEvents()
            self.assertFalse(self.doc.exists())
            self.assertEqual(clipboard.text(), "new" if change else "")
            (self.dest / self.doc.name).rename(self.doc)
