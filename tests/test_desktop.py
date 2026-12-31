import os
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
from gi.repository import Gio, GLib
from PyQt5.QtCore import QCoreApplication, QEvent, Qt
from PyQt5.QtWidgets import QApplication, QMenu
import atom_profile as p
import places
from files import Files, child, rename, transfer
from launcher import Launcher, matches, windows
from monitor import snapshot


app = QApplication.instance() or QApplication(["desktop-tests"])


class DesktopTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=tmp.name, ATOM_RUNTIME="", SWAYSOCK="")
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_existing_shortcuts_are_not_rebound(self):
        old = p.defaults()
        for key in p.OPTIONAL:
            del old["keys"][key]
        del old["keys"]["monitor"], old["keys"]["launcher"]
        old["keys"].update(terminal="R", files="P")
        p.write(p.profile_path(), json.dumps(old))
        cfg = p.load()
        for action, key in old["keys"].items():
            self.assertEqual(cfg["keys"][action], key)
        self.assertEqual(len(set(cfg["keys"].values()) - {"Off"}), len(p.ACTIONS))
        self.assertEqual(json.loads(p.profile_path().read_text()), old)

    def test_native_config(self):
        with patch.dict(os.environ, ATOM_KIND="login"):
            conf = p.config(p.defaults(), self.root)
            self.assertIn("xwayland enable", conf)
            self.assertIn("exec atom-services", conf)
            self.assertIn("wpctl set-volume", conf)
        with patch.dict(os.environ, ATOM_KIND="nested"):
            conf = p.config(p.defaults(), self.root)
            self.assertNotIn("wpctl", conf)
            self.assertIn("xwayland disable", conf)
            self.assertNotIn("swaylock", conf)

    def test_empty_folder_and_tab_history(self):
        view = Files()
        self.addCleanup(view.deleteLater)
        view.go(self.root)
        view.new_tab()
        nxt = self.root / "проект"
        nxt.mkdir()
        view.go(nxt)
        view.back()
        self.assertEqual(view.current, self.root)
        self.assertEqual(view.tabs.count(), 2)
        view.close_tab(1)
        self.assertEqual(view.current, self.root)

    def test_sidebar_has_home_places_and_navigates(self):
        view = Files()
        self.addCleanup(view.deleteLater)
        view.go(self.root)
        self.assertEqual(view.rail.count(), 4)
        self.assertEqual(view.rail.item(0).text(), "Домой")
        self.assertEqual(view.rail.item(0).data(Qt.UserRole), os.fspath(Path.home()))
        view.rail.itemActivated.emit(view.rail.item(0))
        self.assertEqual(view.current, Path.home())
        view.rail.itemActivated.emit(view.rail.item(1))
        if (Path.home() / "Downloads").is_dir():
            self.assertEqual(view.current, Path.home() / "Downloads")
        else:
            self.assertIn("Папка недоступна", view.note.text())
        favorite = self.root / "плавание"
        favorite.mkdir()
        places.change(favorite, True)
        view.refresh()
        self.assertEqual(view.rail.count(), 6)
        self.assertEqual(view.rail.item(5).text(), "плавание")
        view.rail.itemActivated.emit(view.rail.item(5))
        self.assertEqual(view.current, favorite)

    def test_location_click_type_cancel_and_history(self):
        from PyQt5.QtTest import QTest
        folder = self.root / "Работа & отдых" / "Июль"
        folder.mkdir(parents=True)
        view = Files()
        self.addCleanup(view.deleteLater)
        view.resize(1050, 480)
        view.show()
        view.go(folder)
        app.processEvents()
        parent = view.address.parts[1][1]
        self.assertTrue(parent.isVisible())
        QTest.mouseClick(parent, Qt.LeftButton)
        self.assertEqual(view.current, folder.parent)
        self.assertFalse(view.next_button.isEnabled())
        view.back_button.click()
        self.assertTrue(view.next_button.isEnabled())
        self.assertEqual(view.current, folder)
        QTest.mouseClick(view.address.parts[2][1], Qt.LeftButton)
        self.assertEqual(view.path.selectedText(), str(folder))
        view.path.setText("нет такой папки")
        QTest.keyClick(view.path, Qt.Key_Return)
        self.assertIn("недоступна", view.note.text())
        self.assertTrue(view.path.hasFocus())
        QTest.keyClick(view.path, Qt.Key_Escape)
        self.assertTrue(view.page.view.hasFocus())
        self.assertFalse(view.path.isVisible())
        self.assertEqual(view.path.text(), str(folder))
        QTest.keyClick(view.page.view, Qt.Key_L, Qt.ControlModifier)
        view.path.setText("..")
        QTest.keyClick(view.path, Qt.Key_Return)
        self.assertEqual(view.current, folder.parent)
        self.assertFalse(view.path.isVisible())
        self.assertTrue(view.page.view.hasFocus())
        view.close()

    def test_compact_rail_click_and_parent_menu(self):
        from PyQt5.QtTest import QTest
        folder = self.root / ("а" * 60) / "Файлы"
        folder.mkdir(parents=True)
        places.change(folder, True)
        view = Files()
        self.addCleanup(view.deleteLater)
        view.resize(540, 420)
        view.show()
        app.processEvents()
        self.assertTrue(view.word.isHidden())
        item = view.rail.item(5)
        QTest.mouseClick(view.rail.viewport(), Qt.LeftButton,
                         pos=view.rail.visualItemRect(item).center())
        self.assertEqual(view.current, folder)
        self.assertIs(item, view.rail.item(5))
        self.assertTrue(view.address.more.isVisible())
        with patch("files.QMenu.exec_", return_value=None):
            view.address.more.click()
            menu = view.address.findChildren(QMenu)[0]
            self.assertEqual(len(menu.actions()), len(folder.parents))
            menu.actions()[1].trigger()
        self.assertEqual(view.current, self.root)
        view.go(Path("/"))
        self.assertTrue(view.address.more.isHidden())
        self.assertFalse(view.up_button.isEnabled())
        view.resize(900, 420)
        app.processEvents()
        self.assertTrue(view.word.isVisible())
        view.close()

    def test_reject_unsafe_names(self):
        for name in ("", " ", ".", "..", "a/b", "/absolute", "a\0b"):
            with self.assertRaises(ValueError):
                child(self.root, name)
        self.assertEqual(child(self.root, "мой проект"), self.root / "мой проект")

    def test_local_copy_move(self):
        folder = self.root / "С пробелом"
        folder.mkdir()
        a = child(self.root, "файл")
        a.write_text("test")
        transfer([a], folder)
        self.assertEqual((folder/a.name).read_text(), "test")
        self.assertTrue(a.exists())
        b = child(self.root, "b")
        rename(a, b)
        transfer([b], folder, True)
        self.assertFalse(b.exists())
        self.assertEqual((folder/b.name).read_text(), "test")

    def test_preflight_multi_copy(self):
        a,b,d = (self.root/n for n in ("a","b","d"))
        a.touch()
        b.touch()
        d.mkdir()
        (d/"b").write_text("keep")
        with self.assertRaises(FileExistsError):
            transfer([a,b], d, True)
        self.assertTrue(a.exists())
        self.assertEqual((d/"b").read_text(), "keep")

    def test_no_overwrite_at_rename(self):
        a,b = self.root/"a", self.root/"b"
        a.write_text("first")
        b.write_text("second")
        with self.assertRaises(GLib.Error):
            rename(a,b)
        self.assertEqual(a.read_text(), "first")
        self.assertEqual(b.read_text(), "second")

    def test_folder_cycle(self):
        folder = self.root/"dir"
        folder.mkdir()
        ref = self.root/"link"
        ref.symlink_to(folder)
        with self.assertRaises(ValueError):
            transfer([folder], ref)
        self.assertFalse((folder/"dir").exists())

    def test_symlink_preserved_and_dangling_destination_rejected(self):
        folder = self.root/"dir"
        dest = self.root/"destination"
        folder.mkdir()
        dest.mkdir()
        (folder/"loop").symlink_to(folder)
        transfer([folder], dest)
        self.assertTrue((dest/"dir/loop").is_symlink())
        (dest/"name").symlink_to("missing")
        with self.assertRaises(FileExistsError):
            child(dest, "name")

    def test_trash_no_permanent_fallback(self):
        from files import trash
        src = self.root/"keep"
        src.write_text("keep")
        with patch("files.gio") as mock:
            mock.return_value.trash.return_value = False
            with self.assertRaises(OSError):
                trash([src])
        self.assertTrue(src.exists())

    def test_search_terms(self):
        entries = [("Настройки", "settings клавиши", "", None), ("Терминал", "shell", "", None)]
        self.assertEqual(matches(entries, "НАСТ Клав"), entries[:1])
        self.assertEqual(matches(entries, "shell"), entries[1:])
        self.assertEqual(matches(entries, "bad"), [])

    def test_window_targets_skip_hidden(self):
        tree = {"nodes": [
            {"name": "__i3_scratch", "nodes": [{"app_id": "foot", "id": 8}]},
            {"type": "workspace", "name": "3", "floating_nodes": [
                {"app_id": "atom-windows", "id": 12}, {"window": 2, "name": "X11", "id": 4}]}]}
        self.assertEqual(list(windows(tree)), [("3   /   X11", "", "window", 4)])

    def test_builtin_glyphs_and_desktop_icon_with_same_name(self):
        from launcher import BUILTINS
        from identity import icon
        rows = list(BUILTINS) + [("DemoGLib", "", "folder", object())]
        with patch("launcher.programs", return_value=rows):
            view = Launcher()
            self.addCleanup(view.deleteLater)
            symbols = set()
            for row, (_, _, symbol, _) in enumerate(BUILTINS):
                self.assertEqual(view.view.item(row).data(Qt.UserRole + 1), symbol)
                image = icon(symbol, "#9ad9bc").pixmap(21, 21).toImage()
                self.assertTrue(any(image.pixelColor(x, y).alpha()
                                    for x in range(image.width()) for y in range(image.height())))
                symbols.add(symbol)
            self.assertEqual(len(symbols), len(BUILTINS))
            external = view.view.item(len(BUILTINS))
            self.assertIsNone(external.data(Qt.UserRole + 1))
            self.assertFalse(external.icon().isNull())
            view.refresh("DemoGLib")
            self.assertEqual(view.view.item(0).text(), "DemoGLib")

    def test_launcher_opens_real_desktop_entry(self):
        marker = self.root/"launched"
        app_path = self.root/"atom-test.desktop"
        app_path.write_text(f"[Desktop Entry]\nType=Application\nName=Demo\nExec=/usr/bin/touch {marker}\n")
        target = Gio.DesktopAppInfo.new_from_filename(str(app_path))
        with patch("launcher.programs", return_value=[("Demo", "", "", target)]):
            w = Launcher()
            self.addCleanup(w.deleteLater)
            w.activate(w.view.item(0))
        import time
        for _ in range(50):
            if marker.exists():
                break
            time.sleep(.02)
        self.assertTrue(marker.exists())

    def test_proc_snapshot(self):
        (self.root/"meminfo").write_text("MemTotal:  4096 kB\nMemAvailable: 100 kB")
        for pid in ("5", "10", "15"):
            (self.root/pid).mkdir()
        (self.root/"5/status").write_text("Name:\talpha\nVmRSS:\t200 kB")
        (self.root/"10/status").write_text("Name:\tbeta\nVmRSS:\t1000 kB")
        mem, _, rows = snapshot(self.root)
        self.assertEqual(mem["MemTotal"], 4096)
        self.assertEqual(rows, [(10,"beta",1000),(5,"alpha",200)])

    def test_process_fields_ignore_similar_keys_and_non_memory_units(self):
        from monitor import process_fields
        status = (b"Name:\tapp\xff\nNotVmRSS:\t12000 kB\nVmRSS:\t42 kB\n"
                  b"VmData:\t888 kB\nVmSwap:\t7 kB")
        self.assertEqual(process_fields(status), ("app\ufffd", 42, 7))
        self.assertEqual(process_fields(b"Name: kworker\nVmRSS: 4 MB\n"), ("kworker", 0, 0))
        self.assertEqual(process_fields(b"Name: alpha\nVmRSS: 1 kB"), ("alpha", 1, 0))
        with self.assertRaises(ValueError):
            process_fields(b"")
        with self.assertRaises(ValueError):
            process_fields(b"Name: vanished\nVmSwap: err kB")

    def test_file_creation_and_navigation(self):
        view = Files()
        self.addCleanup(view.deleteLater)
        view.go(self.root)
        with patch("files.QInputDialog.getText", return_value=("Образцы", True)):
            view.create(True)
        view.path.setText("Образцы")
        view.navigate()
        self.assertEqual(view.current, self.root/"Образцы")
        with patch("files.QInputDialog.getText", return_value=("заметки.txt", True)):
            view.create(False)
        path = self.root/"Образцы/заметки.txt"
        self.assertTrue(path.is_file())
        with patch("files.QDesktopServices.openUrl", return_value=True) as launch:
            view.open_path(path)
            self.assertEqual(launch.call_args.args[0].toLocalFile(), str(path))

    def test_confirm_trash_before_operation(self):
        view = Files()
        self.addCleanup(view.deleteLater)
        item = self.root/"doc"
        item.write_text("test")
        with patch.object(view, "selected", return_value=[item]), patch("files.QMessageBox.question", return_value=0):
            view.trash()
        self.assertIsNone(view.job)
        self.assertTrue(item.exists())

    def test_failed_background_copy_keeps_window(self):
        view = Files()
        self.addCleanup(view.deleteLater)
        view.run(lambda: child(self.root, ".."))
        self.assertTrue(view.job.wait(2000))
        app.processEvents()
        self.assertTrue(view.isEnabled())
        self.assertIn("без пути", view.note.text())

    def test_named_profiles_malformed_keys(self):
        data = p.defaults()
        del data["keys"]["monitor"]
        p.write(p.profile_path(), json.dumps(data))
        with self.assertRaises(ValueError):
            p.load()

    def test_monitor_handles_disappearing_processes(self):
        from monitor import Monitor
        from processes import Stat
        from PyQt5.QtTest import QTest
        from shutil import disk_usage
        with patch("monitor.snapshot", return_value=({"MemTotal": 1024}, disk_usage(self.root),
                                                    [(17, "foot", 123, 10, Stat(1,2,3,0)),
                                                     (23, "example", 58, 0, Stat(1,4,5,0))])):
            view = Monitor()
            self.addCleanup(view.deleteLater)
            view.sampler.wait(3000)
            QTest.qWait(20)
            view.pause()
            self.assertEqual(view.table.model().rowCount(), 2)
            view.search.setText("foot")
            self.assertEqual(view.table.model().rowCount(), 1)
            view.close()

    def test_file_shortcuts_not_captured_by_compositor(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        conf = p.config(p.defaults(), self.root)
        for key in ("Up", "Left", "Down", "Right"):
            self.assertNotIn("Mod1+" + key, conf)
            self.assertIn("Mod4+" + key + " focus", conf)
        sub = self.root / "folder"
        sub.mkdir()
        view = Files()
        self.addCleanup(view.deleteLater)
        view.show()
        view.go(self.root)
        view.go(sub)
        app.processEvents()
        QTest.keyClick(view.page.view, Qt.Key_Up, Qt.AltModifier)
        self.assertEqual(view.current, self.root)
        QTest.keyClick(view.page.view, Qt.Key_Left, Qt.AltModifier)
        self.assertEqual(view.current, sub)
        view.close()

    def test_new_tab_when_current_directory_was_removed(self):
        view = Files()
        self.addCleanup(view.deleteLater)
        folder = self.root / "removed"
        folder.mkdir()
        view.go(folder)
        folder.rmdir()
        view.new_tab()
        self.assertEqual(view.tabs.count(), 1)
        self.assertIn("недоступна", view.note.text())
        view.back()
        self.assertEqual(view.current, Path.home())

    def test_nested_exit_never_powers_off_host(self):
        from PyQt5.QtWidgets import QComboBox
        from launcher import ExitDialog
        with patch.dict(os.environ, ATOM_RUNTIME=str(self.root), ATOM_KIND="nested"), \
                patch("launcher.sway_ipc.session") as session, patch("launcher.subprocess.run") as run:
            view = ExitDialog()
            self.addCleanup(view.deleteLater)
            self.assertIsNone(view.findChild(QComboBox))
            view.ok.click()
            session.return_value.__enter__.return_value.command.assert_called_once_with("exit")
            view.action = "poweroff"
            view.ok.click()
            run.assert_not_called()

    def test_power_selection_requires_confirmation(self):
        from PyQt5.QtWidgets import QComboBox
        from launcher import ExitDialog
        with patch.dict(os.environ, ATOM_RUNTIME=str(self.root), ATOM_KIND="login"), \
                patch("launcher.sway_ipc.session"), patch("launcher.subprocess.run") as run, \
                patch("launcher.Path.exists", return_value=False):
            view = ExitDialog()
            self.addCleanup(view.deleteLater)
            self.assertEqual(view.action, "logout")
            choice = view.findChild(QComboBox)
            for i, action in ((1, "reboot"), (2, "poweroff")):
                choice.setCurrentIndex(i)
                run.assert_not_called()
                view.ok.click()
                run.assert_called_once_with(["systemctl", action], check=True, timeout=5)
                run.reset_mock()

    def test_live_exit_warns_before_poweroff(self):
        from launcher import ExitDialog
        with patch.dict(os.environ, ATOM_RUNTIME=str(self.root), ATOM_KIND="login"), \
                patch("launcher.sway_ipc.session"), patch("launcher.subprocess.run") as run, \
                patch("launcher.Path.exists", return_value=True):
            view = ExitDialog()
            self.addCleanup(view.deleteLater)
            self.assertIn("исчезнут", view.note.text())
            run.assert_not_called()
            view.ok.click()
            run.assert_called_once_with(["systemctl", "poweroff"], check=True, timeout=5)

    def test_paste_after_closing_source_tab_keeps_keyboard_focus(self):
        from PyQt5.QtCore import Qt, QItemSelectionModel
        from PyQt5.QtTest import QTest
        folder = self.root / "сессия"
        folder.mkdir()
        doc = folder / "заметки.txt"
        doc.write_text("test")
        view = Files()
        self.addCleanup(view.deleteLater)
        self.addCleanup(app.clipboard().clear)
        view.show()
        view.go(self.root)
        app.processEvents()
        QTest.keyClick(view, Qt.Key_T, Qt.ControlModifier)
        view.go(folder)
        index = view.model.index(str(doc))
        view.page.view.selectionModel().setCurrentIndex(
            index, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        self.assertEqual(view.selected(), [doc])
        QTest.keyClick(view.page.view, Qt.Key_C, Qt.ControlModifier)
        QTest.keyClick(view.page.view, Qt.Key_W, Qt.ControlModifier)
        app.processEvents()
        self.assertEqual(view.current, self.root)
        self.assertTrue(view.page.view.hasFocus())
        QTest.keyClick(view.page.view, Qt.Key_V, Qt.ControlModifier)
        for _ in range(100):
            if view.job is None:
                break
            QTest.qWait(20)
        self.assertIsNone(view.job)
        self.assertEqual((self.root / doc.name).read_text(), "test")
        self.assertTrue(view.page.view.hasFocus())
        view.close()
