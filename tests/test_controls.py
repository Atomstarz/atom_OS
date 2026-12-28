"""Exercise the controls without accessing the host's devices or notifications."""
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))

from PyQt5.QtCore import QCoreApplication, QEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QMessageBox
import atom_profile as profile
import control_backend as backend
from controls import Controls

app = QApplication.instance() or QApplication(["atom-controls-test"])
ADAPTER = "/org/bluez/hci0"


class Backend(unittest.TestCase):
    def test_disable_needs_explicit_confirmation_before_any_io(self):
        for key in ("wifi", "bluetooth"):
            with self.subTest(key=key), patch.object(backend, "bus") as bus:
                for confirmed in (False, None, 1, "yes"):
                    with self.assertRaises(ValueError):
                        backend.set_enabled(key, False, confirmed, ADAPTER)
                bus.assert_not_called()
                backend.set_enabled(key, False, True, ADAPTER)
                self.assertEqual(bus.call_args.args[4].unpack()[2], False)
                backend.set_enabled(key, True, device=ADAPTER)
                self.assertEqual(bus.call_args.args[4].unpack()[2], True)
                self.assertEqual(bus.call_count, 2)

    def test_bluetooth_targets_the_displayed_adapter_only(self):
        objects = {ADAPTER: {backend.ADAPTER: {"Powered": True}},
                   "/org/bluez/hci1": {backend.ADAPTER: {"Powered": True}},
                   "/a": {"org.bluez.Device1": {"Adapter": ADAPTER, "Connected": True, "Alias": "A"}},
                   "/b": {"org.bluez.Device1": {"Adapter": "/org/bluez/hci1", "Connected": True, "Alias": "B"}}}
        with patch.object(backend, "bus", return_value=objects) as bus:
            state = backend.bluetooth()
            self.assertEqual(state.description, "A")
            with self.assertRaises(ValueError):
                backend.set_enabled("bluetooth", True, device="/a")
            backend.set_enabled("bluetooth", True, device=state.device)
            self.assertEqual(bus.call_args.args[1], ADAPTER)
            self.assertEqual(bus.call_args.args[4].unpack(), (backend.ADAPTER, "Powered", True))

    def test_wifi_reports_active_connection_or_hardware_block(self):
        with patch.object(backend, "bus", return_value=["/eth", "/wlan"]), \
                patch.object(backend, "get_prop", side_effect=[1, 2, True, True, "/active", "Home"]):
            self.assertEqual(backend.wifi(), backend.State("Home", enabled=True))
        with patch.object(backend, "bus", return_value=["/wlan"]), \
                patch.object(backend, "get_prop", side_effect=[2, False]):
            with self.assertRaisesRegex(backend.Unavailable, "аппаратно"):
                backend.wifi()

    def test_volume_and_microphone(self):
        with patch.object(backend, "command", return_value="Volume: 0.42 [MUTED]") as cmd:
            self.assertEqual(backend.audio("mic"), backend.State(level=42, enabled=False))
            backend.set_enabled("mic", True)
            cmd.assert_called_with("wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "0")
            backend.set_level("sound", 78)
            cmd.assert_called_with("wpctl", "set-volume", "-l", "1", "@DEFAULT_AUDIO_SINK@", "78%")
            cmd.reset_mock()
            for key, level in (("mic", -1), ("sound", 101), ("brightness", 4), ("sound", True)):
                with self.assertRaises(ValueError):
                    backend.set_level(key, level)
            cmd.assert_not_called()

    def test_backlight_never_set_to_zero_even_with_few_steps(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "intel_backlight"
            path.mkdir()
            (path/"max_brightness").write_text("7")
            (path/"brightness").write_text("4")
            reading = backend.light(Path(root))
            self.assertEqual(reading[0].level, 57)
            with patch.object(backend, "light", return_value=reading), patch.object(backend, "bus") as bus:
                backend.set_level("brightness", 5)
                self.assertEqual(bus.call_args.args[4].unpack(), ("backlight", path.name, 1))
                bus.side_effect = backend.GLib.Error("denied")
                with patch("shutil.which", return_value="/usr/bin/brightnessctl"), \
                        patch.object(backend, "command") as cmd:
                    backend.set_level("brightness", 100)
                    cmd.assert_called_once_with("brightnessctl", "-c", "backlight", "-d", path.name, "set", "7")

    def test_quiet_mode_preserves_other_modes_and_requires_session(self):
        with patch.dict(os.environ, ATOM_RUNTIME=""), patch.object(backend, "bus") as bus:
            with self.assertRaises(backend.Unavailable):
                backend.set_enabled("notifications", True)
            bus.assert_not_called()
        with patch.object(backend, "mako", return_value=["other", backend.QUIET]) as mako:
            for enabled, expected in ((True, ["other", backend.QUIET]), (False, ["other"])):
                backend.set_enabled("notifications", enabled)
                method, modes = mako.call_args.args
                self.assertEqual(method, "SetModes")
                self.assertEqual(modes.unpack()[0], expected)

    def test_no_implicit_dismissal(self):
        with patch.object(backend, "mako") as mako:
            for ident in (0, -1, True, 2**32):
                with self.assertRaises(ValueError):
                    backend.dismiss(ident)
            mako.assert_not_called()
            backend.dismiss(12)
            self.assertEqual(mako.call_args.args[1].unpack(), ({"id": 12},))

    def test_upgrade_preserves_existing_bindings_and_file(self):
        cfg = profile.defaults()
        del cfg["keys"]["controls"]
        del cfg["keys"]["apps"]
        del cfg["keys"]["profiles"]
        cfg["keys"]["files"] = "Ctrl+Alt+V"
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp)/"profile.json"
            file.write_text(json.dumps(cfg))
            new = profile.read_profile(file)
            self.assertEqual(new["keys"], dict(cfg["keys"], controls="Off", apps="Off", profiles="Off"))
            self.assertEqual(profile.binding_preset(new["keys"], "Ctrl+Alt")["controls"], "Off")
            self.assertEqual(json.loads(file.read_text()), cfg)


class ControlWindow(unittest.TestCase):
    def setUp(self):
        self.writes = []
        self.data = {
            "wifi": backend.State("Home", enabled=True),
            "bluetooth": backend.State("Headset", enabled=True, device=ADAPTER),
            "sound": backend.State(level=75, enabled=True),
            "mic": backend.State(level=44, enabled=False),
            "brightness": backend.State(level=65, device="intel_backlight"),
            "notifications": backend.State(enabled=False, messages=(
                backend.Notice(12, "Система", "Батарея", "<b>Срочно</b>", True, True),
                backend.Notice(51, "Файлы", "Готово", "Копия сохранена", False, False)))}
        calls = patch.object(backend, "operate", self.fake)
        calls.start()
        self.addCleanup(calls.stop)
        self.view = Controls()
        self.view.timer.stop()
        self.view.show()
        self.addCleanup(self.cleanup_window)
        self.wait()
        self.assertEqual(self.writes, [])

    def fake(self, key, action, value, confirmed, device):
        if action != "read":
            self.writes.append((key, action, value, confirmed, device))
        state = self.data[key]
        if isinstance(state, Exception):
            raise state
        if action == "level":
            state = replace(state, level=value)
        if action == "switch":
            state = replace(state, enabled=value)
        if action == "dismiss":
            state = replace(state, messages=tuple(replace(n, active=False) if n.ident == value else n
                                                  for n in state.messages))
        self.data[key] = state
        return state

    def wait(self):
        for _ in range(250):
            QTest.qWait(8)
            if not self.view.tasks:
                return
        self.fail(f"Controls did not settle: {self.view.tasks}")

    def cleanup_window(self):
        self.view.close()
        self.wait()
        self.view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_cancel_then_confirm_then_enable_immediately(self):
        for key, device in (("wifi", ""), ("bluetooth", ADAPTER)):
            with self.subTest(key=key), patch.object(QMessageBox, "question") as ask:
                self.writes.clear()
                switch = self.view.switches[key]
                ask.return_value = QMessageBox.No
                switch.click()
                self.assertEqual(ask.call_args.args[-1], QMessageBox.No)
                self.assertEqual(self.writes, [])
                ask.return_value = QMessageBox.Yes
                switch.click()
                self.wait()
                self.assertEqual(self.writes, [(key, "switch", False, True, device)])
                switch.click()
                self.wait()
                self.assertEqual(ask.call_count, 2)
                self.assertEqual(self.writes[-1], (key, "switch", True, False, device))

    def test_one_missing_device_does_not_disable_other_rows(self):
        self.data["bluetooth"] = backend.Unavailable("Нет адаптера")
        self.view.refresh()
        self.wait()
        self.assertFalse(self.view.switches["bluetooth"].isEnabled())
        self.assertEqual(self.view.info["bluetooth"].text(), "Нет адаптера")
        self.assertEqual(self.view.sliders["mic"].value(), 44)
        self.view.switches["mic"].click()
        self.wait()
        self.assertEqual(self.writes, [("mic", "switch", True, False, "")])

    def test_last_slider_value_survives_close_during_refresh(self):
        self.view.refresh()
        for value in (45, 50, 63):
            self.view.sliders["sound"].setValue(value)
        self.view.close()
        self.wait()
        self.assertEqual(self.writes, [("sound", "level", 63, False, "")])
        self.assertFalse(self.view.isVisible())

    def test_notification_search_and_targeted_dismiss(self):
        v = self.view
        v.tabs.setCurrentIndex(1)
        self.wait()
        self.assertEqual(v.listing.count(), 2)
        self.assertIn("Срочно", v.listing.currentItem().text())
        self.assertIn("<b>Срочно</b>", v.detail.toPlainText())
        v.search.setText("ФАЙЛЫ сохранена")
        self.assertEqual(v.listing.count(), 1)
        self.assertFalse(v.dismiss.isEnabled())
        v.search.setText("батарея")
        v.dismiss.click()
        self.wait()
        self.assertEqual(self.writes, [("notifications", "dismiss", 12, False, "")])
        self.assertFalse(v.dismiss.isEnabled())
        self.assertIn("История", v.listing.currentItem().text())
        v.search.setText("пусто")
        self.assertEqual(v.detail.toPlainText(), "")
