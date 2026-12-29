"""Two local panels share a toolbar, never implicit file operations."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
from PyQt5.QtCore import QCoreApplication, QEvent, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QMessageBox
import files

app = QApplication.instance() or QApplication(["atom-files-tests"])


class Dual(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.a, self.b = self.root/"Документы", self.root/"Другие"
        self.a.mkdir()
        self.b.mkdir()
        self.src = self.a/"Список.txt"
        self.src.write_text("data")
        self.dst = self.b/self.src.name
        w = self.w = files.Files()
        w.go(self.a)
        w.show()
        self.addCleanup(self.cleanup_window)
        self.wait(lambda: not w.page.loading and w.page.view.hasFocus())
        self.left = w.tabs
        self.assertEqual(len(w.findChildren(files.Browser)), 1)
        self.key(Qt.Key_F3)
        self.assertTrue(w.dual())
        self.assertIs(w.tabs, self.left)
        self.right = w.other
        self.key(Qt.Key_Tab)
        self.assertIs(w.tabs, self.right)
        w.go(self.b)
        self.key(Qt.Key_Tab)
        self.assertEqual(w.current, self.a)

    def key(self, key, mods=Qt.NoModifier):
        QTest.keyClick(self.w.page.view, key, mods)
        app.processEvents()

    def wait(self, ready):
        for _ in range(160):
            QTest.qWait(10)
            if ready():
                return
        self.fail(self.w.note.text())

    def cleanup_window(self):
        if self.w.job:
            self.w.job.wait(3000)
            app.processEvents()
        self.w.close()
        self.w.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def select(self):
        w = self.w
        self.wait(lambda: w.model.rowCount(w.page.view.rootIndex()) == 1)
        w.page.view.setCurrentIndex(w.model.index(0, 0, w.page.view.rootIndex()))
        self.assertEqual(w.selected(), [self.src])

    def test_keep_each_filter_tabs_focus_and_history(self):
        w = self.w
        w.page.find()
        w.page.query.setText("список")
        w.new_tab(self.root)
        self.key(Qt.Key_W, Qt.ControlModifier)
        self.assertEqual(w.page.query.text(), "список")
        self.right.currentWidget().view.setFocus()
        self.assertEqual(w.path.text(), str(self.b))
        w.reopen()
        self.assertEqual(w.tabs.count(), 1)
        self.key(Qt.Key_F3)
        self.assertFalse(w.dual())
        self.assertIs(w.tabs, self.right)
        self.key(Qt.Key_F3)
        self.key(Qt.Key_Tab)
        self.assertEqual(w.page.query.text(), "список")
        w.reopen()
        self.assertEqual(w.current, self.root)
        self.assertEqual(self.left.count(), 2)
        self.assertEqual(self.right.count(), 1)

    def test_copy_no_overwrite_and_clipboard_untouched(self):
        self.select()
        with patch.object(files.QApplication, "clipboard") as clip:
            self.key(Qt.Key_F5)
            self.wait(lambda: self.w.job is None)
            self.assertEqual(self.dst.read_text(), "data")
            self.dst.write_text("keep")
            self.key(Qt.Key_F5)
            self.wait(lambda: self.w.job is None)
            self.assertEqual(self.dst.read_text(), "keep")
            self.assertIn("занято", self.w.note.text())
            clip.assert_not_called()
        self.assertEqual(self.src.read_text(), "data")

    def test_move_requires_confirmation(self):
        self.select()
        with patch.object(QMessageBox, "question", side_effect=[QMessageBox.No, QMessageBox.Yes]) as ask:
            self.key(Qt.Key_F6)
            self.assertTrue(self.src.exists())
            self.assertFalse(self.dst.exists())
            self.assertIn(str(self.b), ask.call_args.args[2])
            self.key(Qt.Key_F6)
            self.wait(lambda: self.w.job is None)
            self.assertEqual(self.dst.read_text(), "data")
            self.assertFalse(self.src.exists())

    def test_drop_accepts_only_visible_peer(self):
        self.select()
        target = self.right.currentWidget().view
        event = Mock()
        event.source.return_value = None
        event.mimeData.return_value.hasFormat.return_value = True
        event.keyboardModifiers.return_value = Qt.NoModifier
        event.isAccepted.side_effect = lambda: event.accept.called
        target.dropEvent(event)
        event.ignore.assert_called_once()
        self.assertIsNone(self.w.job)
        event.source.return_value = self.w.page.view
        target.dropEvent(event)
        event.setDropAction.assert_called_with(Qt.CopyAction)
        self.wait(lambda: self.w.job is None)
        self.assertEqual(self.dst.read_text(), "data")
        self.key(Qt.Key_F3)
        self.assertIsNone(target.peer())

    def test_close_last_pane_keeps_other_side(self):
        self.key(Qt.Key_W, Qt.ControlModifier)
        self.assertTrue(self.w.isVisible())
        self.assertFalse(self.w.dual())
        self.assertEqual(self.w.current, self.b)
        self.key(Qt.Key_F3)
        self.assertTrue(self.w.dual())
        self.assertEqual(self.w.other.currentWidget().current, self.b)

    def test_width_and_shortcuts_during_copy(self):
        w = self.w
        w.resize(820, 450)
        self.wait(lambda: w.page.view.isColumnHidden(2))
        self.assertFalse(w.page.view.isColumnHidden(1))
        self.assertEqual(w.model.headerData(0, Qt.Horizontal), "Имя")
        self.assertFalse(w.page.view.horizontalScrollBar().isVisible())
        w.run(lambda progress: QTest.qSleep(50), copying=True)
        self.assertFalse(self.left.isEnabled())
        self.assertFalse(self.right.isEnabled())
        w.toggle_split()
        self.assertTrue(w.dual())
        self.wait(lambda: w.job is None)
        self.key(Qt.Key_F3)
        self.wait(lambda: not w.page.view.isColumnHidden(2))
        self.assertTrue(w.tabs.isEnabled())
