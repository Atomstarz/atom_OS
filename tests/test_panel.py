"""Old profiles, panel changes, preview rollback and isolated drafts."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
from PyQt5.QtCore import QCoreApplication, QEvent
from PyQt5.QtWidgets import QApplication
import atom_profile as prefs
import main
import panel
import presets
import profile_editor
import profile_trial

app = QApplication.instance() or QApplication(["panel-tests"])


class PanelTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=work.name, ATOM_RUNTIME="", SWAYSOCK="")
        env.start()
        self.addCleanup(env.stop)
        self.base = prefs.defaults()
        self.cfg = dict(self.base, panel=dict(panel.narrow(), bottom=True))
        self.preset = presets.capture("Ноутбук", self.cfg, ["panel"])

    def widget(self, w):
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        return w

    def test_existing_users_keep_top_bar_and_original_controls(self):
        older = dict(self.base)
        del older["panel"]
        prefs.write(prefs.profile_path(), json.dumps(older))
        self.assertEqual(prefs.load(), self.base)
        self.assertNotIn("panel", json.loads(prefs.profile_path().read_text()))
        self.assertIn("position top\n    height 34", prefs.config(self.base, self.root))
        self.assertIn("position bottom\n    height 28", prefs.config(self.cfg, self.root))
        for template in presets.templates().values():
            self.assertEqual(template.overlay(self.cfg)["panel"], self.cfg["panel"])

    def test_validate_and_export_only_known_boolean_fields(self):
        for bad in (None, {}, [], dict(panel.narrow(), stats=1), dict(panel.narrow(), app=False),
                    dict(panel.narrow(), bottom="bottom")):
            with self.assertRaises(ValueError):
                prefs.config(dict(self.base, panel=bad), self.root)
        path = self.root/"panel.json"
        presets.export(self.preset, path)
        self.assertEqual(presets.read(path).settings, {"panel": self.cfg["panel"]})
        self.assertIn("Снизу", presets.detail(self.preset, self.base))

    def test_preview_cancel_restores_panel_and_saved_state(self):
        directory = self.root/"private"
        directory.mkdir()
        (directory/"scene0.png").touch()
        os.environ["ATOM_RUNTIME"] = str(directory)
        prefs.prepare(self.base, directory)
        prefs.write(prefs.profile_path(), prefs.encode(self.base))
        original = (directory/"panel").read_bytes()
        original_conf = (directory/"sway.conf").read_bytes()

        def reject():
            self.assertIn("stats", (directory/"panel").read_text().splitlines()[2].split())
            self.assertIn("position bottom", (directory/"sway.conf").read_text())
            self.assertEqual(prefs.load(), self.base)
            return False

        with patch("sway_ipc.session", return_value=nullcontext(Mock())):
            self.assertEqual(profile_trial.trial(self.preset, self.base, False, reject), (False, []))
        self.assertEqual((directory/"panel").read_bytes(), original)
        self.assertEqual((directory/"sway.conf").read_bytes(), original_conf)

    def test_compact_preview_and_independent_changes(self):
        view = self.widget(panel.Panel(None, self.base))
        view.fill(panel.narrow())
        self.assertNotIn("CPU", view.preview.text())
        self.assertIn("Выход", view.preview.text())
        view.boxes["stats"].click()
        self.assertIn("CPU", view.preview.text())
        self.assertEqual(self.base, prefs.defaults())
        ours = dict(self.base, panel=dict(self.base["panel"], bottom=True))
        theirs = dict(self.base, panel=dict(self.base["panel"], files=False))
        result = prefs.merge(self.base, ours, theirs)
        self.assertTrue(result["panel"]["bottom"])
        self.assertFalse(result["panel"]["files"])

    def test_settings_and_profile_editor_only_change_their_drafts(self):
        center = self.widget(main.Center(self.base))
        editor = self.widget(profile_editor.Editor(None, self.base, self.preset))
        with patch("panel.edit", return_value=panel.narrow()):
            center.edit_panel()
            editor.edit_panel()
        self.assertEqual(center.cfg["panel"], panel.narrow())
        self.assertEqual(editor.value().settings, {"panel": panel.narrow()})
        self.assertEqual(self.base, prefs.defaults())
        self.assertFalse(prefs.profile_path().exists())
        center.discard()
        self.assertEqual(center.cfg, self.base)
