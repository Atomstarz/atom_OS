"""First-use, per-user color selection, session styling and old profiles."""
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
from PyQt5.QtWidgets import QApplication
import atom_profile as prefs
import main
import presets
import profile_editor
import themes
import theme_ui

app = QApplication.instance() or QApplication(["atom-themes"])


class ThemeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=tmp.name, ATOM_RUNTIME="")
        env.start()
        self.addCleanup(env.stop)
        self.base = dict(prefs.defaults(), accent=prefs.ACCENTS[3], scene=2)
        self.addCleanup(main.style, prefs.defaults())
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.DeferredDelete)

    def test_setup_preview_cancel_save_and_reopen(self):
        initial = prefs.defaults()
        view = main.Center(initial, setup=True)
        self.addCleanup(view.deleteLater)
        view.resize(550, 430)
        view.show()
        app.processEvents()
        picker = view.theme_picker_setup
        self.assertTrue(picker.isVisible())
        self.assertEqual(picker.palette_box.count(), 13)
        picker.palette_box.activated[int].emit(picker.palette_box.findData(302))
        self.assertEqual(view.cfg["theme"], "wada-302-day")
        self.assertEqual(view.theme_picker_main.mode.currentData(), "day")
        self.assertFalse(prefs.profile_path().exists())
        view.undo.click()
        self.assertEqual(view.cfg, initial)
        self.assertTrue(picker.mode.isHidden())
        view.colors[3].click()
        view.scenes.button(2).click()
        picker.palette_box.activated[int].emit(picker.palette_box.findData(318))
        picker.mode.activated[int].emit(picker.mode.findData("day"))
        self.assertEqual(view.cfg["theme"], "wada-318-day")
        view.select(1)
        self.assertEqual(view.theme_picker_main.palette_box.currentData(), 318)
        self.assertTrue(view.classic.isHidden())
        view.change("theme", themes.CLASSIC)
        self.assertEqual(view.cfg, self.base)
        view.change("theme", "wada-318-day")
        view.commit.click()
        self.assertEqual(prefs.load(), dict(self.base, theme="wada-318-day"))
        existing = main.Center(prefs.load(), setup=True)
        self.addCleanup(existing.deleteLater)
        self.assertIsNone(existing.theme_picker_setup)
        self.assertEqual(existing.theme_picker_main.mode.currentData(), "day")

    def test_all_modes_render_and_match_sway(self):
        self.assertEqual(len(themes.NAMES), 25)
        picker = theme_ui.Picker()
        self.addCleanup(picker.deleteLater)
        for key in themes.NAMES:
            if key == themes.CLASSIC:
                continue
            with self.subTest(key=key):
                cfg = dict(self.base, theme=key)
                picker.set_theme(key)
                self.assertEqual(key, f"wada-{picker.palette_box.currentData()}-{picker.mode.currentData()}")
                t = themes.get(key)
                for bg in (t.rail, t.base, t.selected):
                    for fg in (t.accent, t.text, t.alert):
                        self.assertGreaterEqual(themes.contrast(fg, bg), 4.5)
                for bg in (t.rail, t.base):
                    self.assertGreaterEqual(themes.contrast(t.dim, bg), 4.5)
                main.style(cfg)
                self.assertIn(t.base, app.styleSheet())
                self.assertIn(t.accent, app.styleSheet())
                self.assertNotIn("ACCENT", app.styleSheet())
                rendered = prefs.config(cfg, self.root)
                self.assertIn(f"scene{key}.png fill", rendered)
                self.assertIn(f"focused_workspace {t.accent} {t.accent} {t.base}", rendered)
                prefs.publish_panel(cfg, self.root)
                self.assertEqual((self.root/"panel").read_text().splitlines()[3].split(),
                                 [t.accent, t.text, t.alert])

    def test_profile_and_legacy_import(self):
        path = self.root/"portable.json"
        draft = dict(self.base, theme="wada-348-night")
        preset = presets.capture("Цвет", draft, ["appearance"])
        presets.export(preset, path)
        editor = profile_editor.Editor(None, self.base, presets.read(path))
        self.addCleanup(editor.deleteLater)
        self.assertEqual(editor.value().overlay(self.base), draft)
        self.assertFalse(editor.scene.isEnabled())
        editor.theme.setCurrentIndex(0)
        self.assertTrue(editor.color.isEnabled())
        self.assertEqual(editor.value().overlay(self.base), self.base)
        data = json.loads(path.read_text())
        del data["settings"]["theme"]
        path.write_text(json.dumps(data))
        self.assertEqual(presets.read(path).overlay(draft), self.base)
        old = dict(self.base)
        del old["theme"]
        path.write_text(json.dumps(old))
        self.assertEqual(prefs.read_profile(path), self.base)
        self.assertNotIn("theme", json.loads(path.read_text()))

    def test_reject_invalid_keys_before_render(self):
        for bad in (None, {}, [], "wada-318-auto", "wada-348-day/../x", "classic\nexec x"):
            with self.assertRaises(ValueError):
                prefs.prepare(dict(self.base, theme=bad), self.root)
        self.assertFalse((self.root/"sway.conf").exists())

    def test_wallpaper_cache_separates_modes(self):
        for mode in ("night", "day"):
            prefs.prepare(dict(self.base, theme="wada-318-"+mode), self.root)
        night = (self.root/"scenewada-318-night.png").read_bytes()
        day = (self.root/"scenewada-318-day.png").read_bytes()
        self.assertNotEqual(night, day)
        with patch("wallpaper.wallpaper", side_effect=AssertionError):
            prefs.prepare(dict(self.base, theme="wada-318-night"), self.root)

    def test_windows_follow_apply_and_rollback(self):
        path = self.root/"active.json"
        prefs.write(path, prefs.encode(self.base))
        main.style(self.base)
        original = app.styleSheet()
        watcher = main.follow_style(app, self.root, self.base)
        self.addCleanup(watcher.deleteLater)
        for key in ("wada-302-day", "wada-279-night", themes.CLASSIC):
            prefs.write(path, prefs.encode(dict(self.base, theme=key)))
            for _ in range(50):
                QTest.qWait(10)
                if key == themes.CLASSIC and app.styleSheet() == original:
                    break
                if key != themes.CLASSIC and themes.get(key).base in app.styleSheet():
                    break
            else:
                self.fail("Window did not follow " + key)
