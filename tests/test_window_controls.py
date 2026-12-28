import json
import os
from pathlib import Path
import shutil
import signal
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
from PyQt5.QtCore import Qt, QCoreApplication, QEvent, QPoint
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QMessageBox, QPushButton
from launcher import Launcher
from main import Center
from monitor import Monitor, batteries
from files import Files
from scene import Playground
from titlebar import TitleBar
import atom_profile as profile
import processes
import window_actions as actions

app = QApplication.instance() or QApplication(["windows-test"])


class Controls(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, ATOM_RUNTIME=tmp.name, XDG_CONFIG_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.node = dict(id=14, app_id="atom-files", pid=1234567, focused=True,
                         rect=dict(x=21, y=85, width=680, height=440))
        self.ws = dict(type="workspace", name="2", floating_nodes=[self.node],
                       rect=dict(x=0, y=34, width=1365, height=734))
        self.wm = Mock()
        self.wm.request.return_value = self.ws

    def execute(self, action, **kwargs):
        self.wm.command.reset_mock()
        actions.apply(self.wm, self.root, action, **kwargs)
        return self.wm.command.call_args.args[0]

    def widget(self, view):
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(view.deleteLater)
        self.addCleanup(view.close)
        return view

    def test_numeric_target_or_current_owner_only(self):
        self.assertEqual(self.execute("close", number=14), "[con_id=14] kill")
        for kwargs in ({"number": True}, {"number": "14] kill"}, {"pid": 99}, {"number": 15}):
            with self.assertRaises(ValueError):
                self.execute("close", **kwargs)
            self.wm.command.assert_not_called()
        self.node["focused"] = False
        with self.assertRaises(ValueError):
            self.execute("close")
        self.assertEqual(self.execute("close", number=14), "[con_id=14] kill")

    def test_fit_and_restore(self):
        self.assertIn("1365 px height 734 px, move absolute position 0 px 34 px", self.execute("maximize"))
        self.node["rect"] = self.ws["rect"]
        self.assertIn("680 px height 440 px, move absolute position 21 px 85 px", self.execute("maximize"))
        self.assertIn("width 682 px", self.execute("left"))
        self.assertIn("width 683 px height 734 px, move absolute position 682 px 34 px", self.execute("right"))
        self.assertEqual(self.execute("workspace-3"), "[con_id=14] move container to workspace number 3")
        with self.assertRaises(ValueError):
            self.execute("workspace-4; exit")

    def test_restore_cannot_execute_edited_text(self):
        (self.root / "size-14.json").write_text(json.dumps(dict(self.node["rect"], x="0; exit")))
        with self.assertRaises(ValueError):
            self.execute("maximize")
        self.wm.command.assert_not_called()

    def test_tiled_restore(self):
        self.ws["nodes"] = self.ws.pop("floating_nodes")
        self.execute("maximize")
        self.assertIn("floating disable", self.execute("maximize"))
        self.assertIn("move scratchpad", self.execute("minimize"))
        self.ws["name"] = "__i3_scratch"
        self.node["focused"] = False
        self.execute("unhide")
        self.assertEqual([cmd.args[0] for cmd in self.wm.command.call_args_list],
                         ["[con_id=14] move container to workspace current",
                          "[con_id=14] floating disable", "[con_id=14] focus"])

    def test_list_retains_hidden_window(self):
        self.ws["name"] = "__i3_scratch"
        with patch("launcher.sway_ipc.session") as session, patch("window_actions.perform") as perform:
            session.return_value.__enter__.return_value = self.wm
            view = self.widget(Launcher(True))
            self.assertIn("Свёрнуто", view.view.item(0).text())
            self.assertFalse(view.tools["minimize"].isEnabled())
            self.assertEqual(view.tools["focus"].text(), "Вернуть")
            view.search.setText("absent")
            self.assertFalse(view.tools["close"].isEnabled())
            view.search.clear()
            view.tools["focus"].click()
            perform.assert_called_once_with("focus", number=14)

    def test_close_button_respects_cancel_in_settings(self):
        view = self.widget(Center(profile.defaults()))
        bar = TitleBar(view)
        view.layout().setMenuBar(bar)
        view.show()
        view.welcome.click()
        self.assertFalse(view.cfg["welcome"])
        button = bar.findChild(QPushButton, "closeWindow")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            QTest.mouseClick(button, Qt.LeftButton)
            self.assertTrue(view.isVisible())
        view.discard()
        self.assertTrue(view.welcome.isChecked())
        QTest.mouseClick(button, Qt.LeftButton)
        self.assertFalse(view.isVisible())

    def test_old_profile_and_optional_welcome(self):
        old = profile.defaults()
        del old["welcome"], old["power"]
        profile.write(profile.profile_path(), json.dumps(old))
        cfg = profile.load()
        self.assertTrue(cfg["welcome"])
        self.assertEqual(cfg["power"], 0)
        cfg.update(welcome=False, power=2)
        profile.prepare(cfg, self.root)
        self.assertNotIn("exec atom-ui settings", (self.root / "sway.conf").read_text().splitlines())
        self.assertEqual((self.root / "power").read_text(), "2")
        for change in (dict(welcome=1), dict(power=False), dict(power=-1), dict(power=3)):
            with self.assertRaises(ValueError):
                profile.validate(dict(cfg, **change))

    def test_catalog_keeps_typed_search(self):
        with patch("launcher.programs", return_value=[]):
            view = self.widget(Launcher())
            view.search.setText("example")
            view.found([("Example", "", "", ("example",)), ("Unused", "", "", ("other",))])
            self.assertEqual(view.view.count(), 1)
            self.assertEqual(view.view.item(0).text(), "Example")

    def test_stat_parse_and_recycled_pid(self):
        path = self.root / "1234567"
        path.mkdir()
        (path/"stat").write_text("1234567 (test ) with spaces) S 1 " +
                                 "0 "*9 + "20 15 0 0 20 7 1 0 650")
        stat = processes.proc_stat(path)
        self.assertEqual(stat, processes.Stat(1, 35, 650, 7))
        later = stat._replace(ticks=35+os.sysconf("SC_CLK_TCK"))
        self.assertEqual(processes.usage(stat, later, 2), 50)
        self.assertIsNone(processes.usage(stat, later._replace(start=1000), 2))
        self.assertEqual(processes.resolve(1234567, 650, self.ws, self.root), (14,))
        with self.assertRaises(ValueError):
            processes.resolve(1234567, 651, self.ws, self.root)

    def test_only_own_client_descendants(self):
        for pid in (1234567, 1234568):
            (self.root/str(pid)).mkdir()
        with patch("processes.proc_stat", return_value=processes.Stat(1234567, 0, 5, 0)):
            self.assertEqual(processes.resolve(1234568, 5, self.ws, self.root), ())
            with self.assertRaises(ValueError):
                processes.resolve(1234568, 5, {}, self.root)
            with self.assertRaises(ValueError):
                processes.resolve(os.getpid(), 5, self.ws, self.root)

    def test_window_close_uses_normal_request_and_checks_again(self):
        with patch("os.pidfd_open", return_value=101), patch("os.close"), patch("processes.clients", return_value=(14,)), \
                patch("window_actions.perform") as perform, patch("signal.pidfd_send_signal") as send:
            with self.assertRaises(ValueError):
                processes.change(1234567, 650, (), False)
            processes.change(1234567, 650, (14,), False)
            perform.assert_called_once_with("close", number=14)
            send.assert_not_called()

    def test_background_actions_use_guarded_target(self):
        with patch("os.pidfd_open", return_value=101), patch("os.close"), patch("processes.clients", return_value=()), \
                patch("os.getpriority", return_value=0), patch("os.setpriority") as nice, \
                patch("signal.pidfd_send_signal") as send:
            processes.change(1234567, 650, (), True)
            nice.assert_called_once_with(os.PRIO_PROCESS, 1234567, 10)
            processes.change(1234567, 650, (), False)
            send.assert_called_with(101, signal.SIGTERM)

    def test_monitor_selection_follows_process_and_economy(self):
        (self.root/"slow").write_text("1")
        stat = processes.Stat(1, 0, 55, 0)
        rows = [(122, "a", 900, 0, stat), (123, "b", 200, 30, stat)]
        data = ({"MemTotal": 1024}, shutil.disk_usage(self.root), rows)
        with patch("monitor.snapshot", return_value=data):
            view = self.widget(Monitor())
            view.sampler.wait(3000)
            QTest.qWait(20)
            self.assertEqual(view.timer.interval(), 8000)
            view.table.selectRow(0)
            rows[0] = (122, "a", 0, 0, stat)
            view.update_data(data)
            self.assertTrue(view.end.isEnabled())
            self.assertEqual(view.table.currentIndex().row(), 1)
            rows[0] = (122, "a", 0, 0, stat._replace(start=3000))
            view.update_data(data)
            self.assertFalse(view.end.isEnabled())

    def test_monitor_sort_by_cpu_keeps_selection_and_unknowns_last(self):
        stat = processes.Stat(1, 0, 55, 0)
        data = ({}, shutil.disk_usage(self.root), [(12, "one", 200, 0, stat), (123, "two", 100, 0, stat)])
        with patch("monitor.Sampler.start"):
            view = self.widget(Monitor())
            view.update_data(data)
            view.table.selectRow(0)
            data[2].extend([(101, "new", 800, 0, stat)])
            data[2][1] = (123, "two", 300, 0, stat._replace(ticks=10))
            view.last -= 1
            view.update_data(data)
            header = view.table.horizontalHeader()
            header.setSortIndicator(4, Qt.DescendingOrder)
            self.assertEqual([r[0] for r in view.model.rows], [123, 12, 101])
            self.assertEqual(view.model.index(2, 4).data(), "—")
            header.setSortIndicator(4, Qt.AscendingOrder)
            self.assertEqual([r[0] for r in view.model.rows], [12, 123, 101])
            self.assertEqual(view.selected(), (12, 55))
            view.search.setText(" TWO ")
            self.assertEqual(view.model.rowCount(), 1)
            self.assertIsNone(view.selected())
            self.assertFalse(view.end.isEnabled())
            view.search.clear()
            self.assertIsNone(view.selected())

    def test_monitor_ignores_stale_sample_across_pause_and_resets_cpu(self):
        stat = processes.Stat(1, 0, 55, 0)
        data = ({}, shutil.disk_usage(self.root), [(12, "one", 200, 0, stat)])
        with patch("monitor.Sampler.start"):
            view = self.widget(Monitor())
            old = view.generation
            view.received(old, data)
            view.table.selectRow(0)
            view.pause()
            view.received(old, "late error")
            self.assertNotEqual(view.summary.text(), "late error")
            view.pause()
            view.received(old, ({}, data[1], []))
            self.assertEqual(view.selected(), (12, 55))
            view.received(view.generation, data)
            self.assertIsNone(view.model.rows[0][4])
            view.last -= 1
            view.received(view.generation, data)
            self.assertEqual(view.model.rows[0][4], 0.0)

    def test_preview_close_and_restore_is_local(self):
        for mode in (0, 1, 2):
            demo = self.widget(Playground(dict(profile.defaults(), mode=mode)))
            demo.resize(650, 214)
            demo.show()
            for index in (2, 1, 0):
                button = demo.geometry_for(index).topRight() + QPoint(-13, 11)
                QTest.mouseClick(demo, Qt.LeftButton, pos=button)
                self.assertIn(index, demo.closed)
            self.assertTrue(demo.restore.isVisible())
            QTest.mouseClick(demo.restore, Qt.LeftButton)
            self.assertEqual(demo.visible_order(), [0, 1, 2])

    def test_close_when_file_operation_finishes(self):
        for stay in (False, True):
            view = self.widget(Files())
            view.show()
            gate = threading.Event()
            view.run(lambda: gate.wait(2))
            view.close()
            try:
                self.assertTrue(view.stay.isVisible())
                if stay:
                    view.stay.click()
            finally:
                gate.set()
                view.job.wait(3000)
                app.processEvents()
            self.assertEqual(view.isVisible(), stay)

    def test_battery_power_and_missing_fields(self):
        bat = self.root / "BAT0"
        bat.mkdir()
        for key, value in dict(type="Battery", status="Discharging", capacity="70",
                               current_now="-2000000", voltage_now="11200000").items():
            (bat / key).write_text(value)
        self.assertIn("22.4 Вт", next(batteries(self.root)))
        (bat / "power_now").write_text("7800000")
        self.assertIn("7.8 Вт", next(batteries(self.root)))
        (bat / "status").write_text("Charging")
        self.assertNotIn("Вт", next(batteries(self.root)))
        (bat / "scope").write_text("Device")
        self.assertFalse(list(batteries(self.root)))
