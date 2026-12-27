"""Profile upgrades and the interactions that must work even when KDE owns Alt+Tab."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
from PyQt5.QtCore import Qt, QCoreApplication, QEvent, QMimeData
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication
import atom_profile as profile
import launcher
import main
import sway_ipc
import window_actions as actions

app = QApplication.instance() or QApplication(["atom-desks"])


class Desks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=tmp.name, ATOM_RUNTIME="", SWAYSOCK="")
        env.start()
        self.addCleanup(env.stop)
        self.cfg = profile.defaults()
        self.client = dict(id=14, app_id="foot", name="Shell", focused=True)
        self.desk = dict(type="workspace", name="1", num=1, nodes=[self.client])
        self.hidden = dict(type="workspace", name="__i3_scratch", floating_nodes=[])
        self.tree = dict(nodes=[self.desk, self.hidden])
        self.wm = Mock()
        self.wm.request.side_effect = lambda kind: self.tree if kind == sway_ipc.GET_TREE else [
            dict(num=1, focused=True), dict(num=2, focused=False)]

    def show(self, widget):
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(widget.deleteLater)
        widget.show()
        app.processEvents()
        return widget

    def switcher(self):
        os.environ["ATOM_RUNTIME"] = str(self.root)
        with patch("launcher.sway_ipc.session") as session:
            session.return_value.__enter__.return_value = self.wm
            return self.show(launcher.Launcher(True, self.cfg))

    def test_existing_profile_migrates_in_memory(self):
        old = {k: self.cfg[k] for k in ("gap", "mode", "scene", "accent", "power", "welcome")}
        old["keys"] = {k: self.cfg["keys"][k] for k in profile.ACTIONS}
        old["keys"].update(files="Super+V", launcher="Off")
        profile.write(profile.profile_path(), json.dumps(old))
        cfg = profile.load()
        self.assertEqual(cfg["desks"], 4)
        self.assertTrue(all(cfg["keys"][k] == "Off" for k in profile.OPTIONAL))
        for name, binding in old["keys"].items():
            self.assertEqual(cfg["keys"][name], binding)
        self.assertEqual(json.loads(profile.profile_path().read_text()), old)

    def test_invalid_setup_rejected(self):
        for props in [dict(desks=0), dict(desks=True), dict(desks=10), dict(fixed=1),
                      dict(hover="yes"), dict(letters=None), dict(drag="Alt; exit"), dict(names={})]:
            with self.subTest(props), self.assertRaises(ValueError):
                profile.config(dict(self.cfg, **props), self.root)
        for label in ("one\ntwo", "A"*25, [], None):
            self.cfg["names"]["1"] = label
            with self.assertRaises(ValueError):
                profile.validate(self.cfg)

    def test_names_are_never_interpolated_into_commands(self):
        self.cfg.update(desks=9, hover=True, drag="Super")
        self.cfg["names"]["9"] = '" ; exec false'
        commands = profile.config(self.cfg, self.root)
        self.assertIn("Mod1+9 workspace number 9", commands)
        self.assertIn("floating_modifier Mod4 normal", commands)
        self.assertIn("focus_follows_mouse yes", commands)
        self.assertNotIn("exec false", commands)
        for target in (0, 10, True, "4; exit"):
            with self.assertRaises(ValueError):
                actions.apply(self.wm, self.root, "go", target)
        self.wm.command.assert_not_called()
        actions.apply(self.wm, self.root, "go", 9)
        self.wm.command.assert_called_once_with("workspace number 9")

    def test_names_merge_independently(self):
        local = profile.defaults()
        remote = profile.defaults()
        local["names"]["1"] = "Код"
        remote["names"]["2"] = "Фото"
        result = profile.merge(self.cfg, local, remote)
        self.assertEqual(profile.desk_name(result, 1), "1 · Код")
        self.assertEqual(profile.desk_name(result, 2), "2 · Фото")
        remote["names"]["1"] = "Другое"
        with self.assertRaises(ValueError):
            profile.merge(self.cfg, local, remote)

    def test_new_profile_allows_accepting_defaults(self):
        view = self.show(main.Center(self.cfg, setup=True))
        self.assertEqual(view.stack.currentIndex(), main.SETUP)
        self.assertTrue(view.commit.isEnabled())
        view.commit.click()
        self.assertTrue(profile.profile_path().exists())
        self.assertEqual(profile.load(), self.cfg)
        self.assertFalse(view.commit.isEnabled())

    def test_setup_controls_persist_and_restore(self):
        view = self.show(main.Center(self.cfg, setup=True))
        view.desk_count.activated[int].emit(7)
        self.assertTrue(view.names["8"].isVisible())
        self.assertFalse(view.names["9"].isVisible())
        QTest.keyClicks(view.names["8"], "Code")
        view.layout_mode.activated[int].emit(2)
        view.drag.activated[str].emit("Super")
        view.hover.click()
        view.commit.click()
        cfg = profile.load()
        self.assertEqual((cfg["names"]["8"], cfg["desks"], cfg["drag"], cfg["mode"], cfg["hover"]),
                         ("Code", 8, "Super", 2, True))
        view.desk_count.activated[int].emit(1)
        self.assertTrue(view.names["8"].isHidden())
        view.undo.click()
        self.assertEqual(view.names["8"].text(), "Code")
        self.assertTrue(view.names["8"].isVisible())

    def test_mouse_mode_keeps_custom_bindings(self):
        self.cfg["keys"]["files"] = "Super+B"
        view = self.show(main.Center(self.cfg, setup=True))
        view.mouse_only()
        self.assertEqual(view.cfg["keys"], self.cfg["keys"])
        conf = profile.config(view.cfg, self.root)
        self.assertNotIn("Mod4+b exec atom-ui files", conf)
        self.assertNotIn("Mod1+F4", conf)
        self.assertNotIn("Mod1+1 workspace", conf)
        for line in ("Mod1+Return exec foot", "Mod1+space exec atom-ui launcher", "Mod1+Shift+Escape exec atom-ui logout"):
            self.assertIn(line, conf)
        view.letters.click()
        self.assertIn("Mod4+b exec atom-ui files", profile.config(view.cfg, self.root))

    def test_preset_skips_conflicts_and_custom_keys(self):
        self.cfg["keys"].update(files="Ctrl+Alt+D", pin="Super+B")
        new = profile.binding_preset(self.cfg["keys"], "Ctrl+Alt")
        self.assertEqual(new["files"], "Ctrl+Alt+D")
        self.assertEqual(new["desktop"], "Off")
        self.assertEqual(new["pin"], "Super+B")
        self.assertEqual(new["windows"], "Ctrl+Alt+W")
        self.assertEqual(self.cfg["keys"]["windows"], "Off")

    def test_open_empty_desk_and_search_label(self):
        self.cfg["names"]["1"] = "Код"
        view = self.switcher()
        self.assertEqual(len(view.desks), 4)
        view.search.setText("код")
        self.assertEqual(view.view.count(), 1)
        with patch("window_actions.perform") as perform:
            QTest.mouseClick(view.desks[4], Qt.LeftButton)
            perform.assert_called_once_with("go", number=4)

    def test_drop_from_own_list_only(self):
        view = self.switcher()
        event = Mock()
        data = QMimeData()
        data.setData(view.view.mime, b"14")
        event.mimeData.return_value = data
        button = view.desks[3]
        with patch("window_actions.perform") as perform:
            button.dropEvent(event)
            perform.assert_not_called()
            event.source.return_value = view.view
            data.setData(view.view.mime, b"15")
            button.dropEvent(event)
            perform.assert_not_called()
            data.setData(view.view.mime, b"14")
            button.dropEvent(event)
            perform.assert_called_once_with("workspace-3", number=14)

    def test_switcher_can_move_by_keyboard(self):
        view = self.switcher()
        with patch("window_actions.perform") as perform:
            QTest.keyClick(view.search, Qt.Key_3, Qt.ControlModifier | Qt.ShiftModifier)
            perform.assert_called_once_with("workspace-3", number=14)

    def test_show_desktop_ignores_pinned_other_and_previously_hidden(self):
        self.desk["nodes"].extend([dict(id=20, app_id="app", sticky=True), dict(id=21, app_id="atom-windows")])
        self.tree["nodes"].append(dict(type="workspace", num=3, nodes=[dict(id=22, app_id="other")]))
        self.hidden["floating_nodes"].append(dict(id=23, app_id="minimized"))
        actions.apply(self.wm, self.root, "desktop")
        self.wm.command.assert_called_once_with("[con_id=14] fullscreen disable, move scratchpad")
        self.wm.command.reset_mock()
        self.hidden["floating_nodes"].append(self.desk["nodes"].pop(0))
        actions.apply(self.wm, self.root, "desktop")
        self.assertEqual([cmd.args[0] for cmd in self.wm.command.call_args_list],
                         ["[con_id=14] move container to workspace current",
                          "[con_id=14] floating disable", "[con_id=14] focus"])
        self.assertFalse((self.root/"group-14").exists())

    def test_pin_survives_layout_changes(self):
        actions.apply(self.wm, self.root, "pin", 14)
        self.wm.command.assert_called_once_with("[con_id=14] fullscreen disable, floating enable, sticky enable")
        self.client.update(sticky=True)
        self.desk["floating_nodes"] = self.desk.pop("nodes")
        self.assertEqual(list(sway_ipc.layout_commands(self.tree, 1)), [])
        actions.apply(self.wm, self.root, "pin", 14)
        self.wm.command.assert_called_with("[con_id=14] sticky disable")
