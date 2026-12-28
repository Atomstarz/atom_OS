"""Portable profiles, selective switching and startup. Never alter host settings."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
from PyQt5.QtCore import QCoreApplication, QEvent, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog
import atom_profile as prefs
import control_backend
import presets
import profile_editor
import profile_start
import profiles

app = QApplication.instance() or QApplication(["profile-tests"])


class Sandbox(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=work.name, ATOM_RUNTIME="", SWAYSOCK="")
        env.start()
        self.addCleanup(env.stop)
        self.base = prefs.defaults()
        self.base["names"]["1"] = "Код"
        self.base["keys"]["terminal"] = "Super+V"
        self.full = presets.capture("Разработка", self.base)

    def session(self):
        os.environ["ATOM_RUNTIME"] = str(self.root)
        (self.root/"scene0.png").touch()
        prefs.prepare(self.base, self.root)
        prefs.write(prefs.profile_path(), prefs.encode(self.base))
        wm = Mock()
        wm.request.return_value = {"nodes": []}
        guard = patch("sway_ipc.session", return_value=nullcontext(wm))
        guard.start()
        self.addCleanup(guard.stop)
        return wm


class Library(Sandbox):
    def test_selective_export_excludes_private_fields(self):
        self.assertEqual(self.full.settings, self.base)
        capture = presets.capture("Только окна", self.base, ["windows"])
        self.assertEqual(set(capture.settings), {"mode", "gap"})
        dest = self.root/"export.json"
        presets.export(capture, dest)
        self.assertEqual(presets.read(dest), capture)
        self.assertNotIn("Код", dest.read_text())
        self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
        self.assertFalse(prefs.profile_path().exists())
        with self.assertRaises(ValueError):
            presets.export(capture, prefs.profile_path())

    def test_roundtrip_independent_snapshot_and_stale_update(self):
        ident = presets.store(self.full)
        self.base["names"]["1"] = "Другое"
        self.assertEqual(presets.library()[0][ident].settings["names"]["1"], "Код")
        renamed = presets.capture("Личный", self.base)
        presets.store(renamed, ident, self.full)
        with self.assertRaises(ValueError):
            presets.remove(ident, self.full)
        with self.assertRaises(ValueError):
            presets.store(self.full, ident, self.full)
        with self.assertRaises(ValueError):
            presets.store(presets.capture("личный", self.base))
        self.assertEqual(presets.library()[0], {ident: renamed})
        presets.remove(ident, renamed)
        self.assertFalse(presets.library()[0])

    def test_invalid_files_and_path_names(self):
        for ident in ("gaming", "../escape", "/tmp/file"):
            with self.assertRaises(ValueError):
                presets.path_for(ident)
        for name in ("", " ", "name\n", "а"*41, "Developer", "Текущие"):
            with self.assertRaises(ValueError):
                presets.store(presets.capture(name, self.base))
        ident = presets.store(presets.capture("../имя", self.base))
        self.assertEqual(presets.path_for(ident).parent, presets.folder())
        bad = presets.path_for("f"*32)
        bad.write_text("{broken")
        self.assertEqual(presets.library()[1], [bad.name])
        self.assertEqual(bad.read_text(), "{broken")

    def test_malformed_import_never_publishes_or_runs(self):
        file = self.root/"test.json"
        raw = json.loads(self.full.encode())
        for data in ("["*3000, self.full.encode().replace('"version": 1', '"version":0, "version":1'),
                     " "*65537, json.dumps(dict(raw, version=True)), json.dumps(dict(raw, version=2)),
                     json.dumps(dict(raw, command="oops")), json.dumps(dict(raw, settings={"gap": 5})),
                     json.dumps(dict(raw, settings={"mode": 1, "gap": 42})),
                     json.dumps(dict(raw, settings={"startup": [{"app": "../cmd", "background": True}]}))):
            file.write_text(data)
            with self.assertRaises(ValueError):
                presets.read(file)
        link = self.root/"alias.json"
        link.symlink_to(file)
        with self.assertRaises(OSError):
            presets.read(link)
        self.assertFalse(prefs.profile_path().exists())

    def test_previous_version_keeps_custom_bindings(self):
        old = json.loads(prefs.encode(self.base))
        del old["keys"]["profiles"], old["startup"], old["quiet"], old["pause_monitor"]
        prefs.write(prefs.profile_path(), json.dumps(old))
        self.assertEqual(prefs.load(), self.base)
        self.assertEqual(json.loads(prefs.profile_path().read_text()), old)
        new = prefs.binding_preset(self.base["keys"], "Ctrl+Alt")
        self.assertEqual(new["profiles"], "Ctrl+Alt+Y")
        self.assertEqual(new["terminal"], "Super+V")

    def test_bad_values_and_duplicate_startup_rejected(self):
        row = dict(app="terminal", background=True)
        for entries in ([[row]], [row, row], [dict(row, command="id")], [dict(row, background=1)],
                        [dict(row, app="app;foo.desktop")], [dict(row, app="~/.x.desktop")],
                        [dict(row, app=str(i)+".desktop") for i in range(13)]):
            with self.assertRaises(ValueError):
                prefs.validate(dict(self.base, startup=entries))
        with self.assertRaises(ValueError):
            prefs.validate(dict(self.base, quiet=1))
        cfg = dict(self.base, startup=[dict(row, app="org.test.app.desktop")], quiet=True)
        rendered = prefs.config(cfg, self.root)
        self.assertIn("exec atom-ui profile-start", rendered)
        self.assertNotIn("org.test.app.desktop", rendered)
        self.assertNotIn("exec_always", rendered)

    def test_template_overlay_and_backup(self):
        prefs.save(self.base)
        target = presets.templates()["gaming"]
        self.assertEqual(profile_start.activate(target, self.base), [])
        new = prefs.load()
        self.assertEqual(new["keys"], self.base["keys"])
        self.assertEqual(new["names"], self.base["names"])
        self.assertEqual(new["power"], 2)
        self.assertTrue(new["quiet"])
        with self.assertRaises(ValueError):
            profile_start.activate(self.full, self.base)
        old = presets.capture("Назад", prefs.read_profile(prefs.backup_path()))
        profile_start.activate(old, new)
        self.assertEqual(self.base, prefs.load())

    def test_details_show_changed_keys_even_with_same_count(self):
        changes = presets.detail(self.full, prefs.defaults())
        self.assertIn("Alt+T → Super+V", changes)
        self.assertIn("Код", changes)


class Startup(Sandbox):
    def test_editor_present_and_missing(self):
        for key in ("org.kde.kate.desktop", None):
            with patch("presets.preferred_editor", return_value=key):
                rows = presets.templates()["developer"].settings["startup"]
                self.assertEqual([r["app"] for r in rows], ["terminal"] + ([key] if key else []))

    def test_priority_and_single_launch(self):
        rows = [dict(app="terminal", background=True), dict(app="files", background=False)]
        tree = dict(nodes=[dict(id=4, app_id="atom-files")])
        with patch("profile_start.subprocess.Popen") as popen:
            notes = profile_start.start_apps(rows, tree)
            self.assertIn("уже открыто", notes[0])
            self.assertEqual(popen.call_count, 1)
            self.assertEqual(popen.call_args.args[0], ["/usr/bin/nice", "-n", "10", "/usr/bin/foot"])
            self.assertNotIn("shell", popen.call_args.kwargs)

    def test_installed_apps_only_and_nice_in_helper(self):
        entry = Mock()
        with patch("profile_start.applications", return_value={"example.desktop": entry}), \
                patch("profile_start.os.nice") as nice:
            self.assertFalse(profile_start.launch_desktop("gone.desktop", True))
            nice.assert_not_called()
            profile_start.launch_desktop("example.desktop", True)
            nice.assert_called_once_with(10)
            entry.launch.assert_called_once_with([], None)

    def test_failure_after_save_is_reported_without_relaunch(self):
        self.session()
        preset = presets.capture("Старт", dict(self.base, startup=[
            dict(app="old.desktop", background=False)]), ["startup"])
        with patch("profile_start.launch", side_effect=OSError("gone")) as launch:
            result = profile_start.activate(preset, self.base, start=True)
            self.assertIn("old.desktop", result[0])
            self.assertEqual(launch.call_count, 1)
            self.assertEqual(prefs.load()["startup"], preset.settings["startup"])

    def test_no_launch_on_switch_unless_requested_or_on_repeated_login(self):
        self.session()
        with patch("profile_start.launch", return_value=True) as launch:
            new = presets.capture("Терминал", dict(self.base, startup=[
                dict(app="terminal", background=False)]), ["startup"])
            profile_start.activate(new, self.base)
            launch.assert_not_called()
            profile_start.login()
            profile_start.login()
            self.assertEqual(launch.call_count, 1)

    def test_rollback_precedes_all_optional_effects(self):
        wm = self.session()
        wm.apply.side_effect = [OSError("refused"), None]
        with patch("profile_start.effects") as effects:
            with self.assertRaises(OSError):
                profile_start.activate(presets.templates()["developer"], self.base, True)
            effects.assert_not_called()
        self.assertEqual(prefs.load(), self.base)
        self.assertEqual(prefs.read_profile(self.root/"active.json"), self.base)
        self.assertEqual(wm.apply.call_count, 2)

    def test_temporary_session_cannot_launch_or_modify_real_collection(self):
        self.session()
        ident = presets.store(self.full)
        (self.root/"temporary").mkdir()
        self.assertFalse(presets.library()[0])
        with patch("profile_start.launch") as launch, patch("profile_start.quiet_mode") as quiet:
            profile_start.activate(presets.templates()["developer"], prefs.defaults(), True)
            profile_start.login()
            launch.assert_not_called()
            quiet.assert_not_called()
        os.environ["ATOM_RUNTIME"] = ""
        self.assertEqual(presets.library()[0], {ident: self.full})

    def test_return_to_manual_restores_existing_quiet_state(self):
        with patch("control_backend.mako", side_effect=[[control_backend.QUIET], [], []]), \
                patch("control_backend.set_enabled") as switch:
            profile_start.quiet_mode(self.root, False)
            switch.assert_called_once_with("notifications", False)
            profile_start.quiet_mode(self.root, False)
            profile_start.quiet_mode(self.root, None)
            self.assertEqual(switch.call_count, 2)
            switch.assert_called_with("notifications", True)
            self.assertFalse((self.root/"manual-quiet").exists())


class Interface(Sandbox):
    def view(self, w):
        w.show()
        app.processEvents()
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        return w

    def test_background_monitor_stops_sampling_and_respects_manual_pause(self):
        import monitor
        self.session()
        prefs.write(self.root/"active.json", prefs.encode(dict(self.base, pause_monitor=True)))
        with patch.object(monitor.Monitor, "isActiveWindow", return_value=False) as active, \
                patch.object(monitor.Sampler, "start") as sample:
            view = self.view(monitor.Monitor())
            view.sample()
            sample.assert_not_called()
            self.assertTrue(view.auto_paused)
            view.pause()
            active.return_value = True
            view.changeEvent(QEvent(QEvent.ActivationChange))
            sample.assert_not_called()
            view.pause()
            sample.assert_called_once_with()
            self.assertFalse(view.auto_paused)

    def test_long_profile_and_desktop_id_fit_small_window(self):
        startup = [dict(app="x"*177+".desktop", background=True)]
        preset = presets.capture("Ж"*40, dict(self.base, startup=startup))
        ident = presets.store(preset)
        view = self.view(profiles.Profiles())
        view.resize(570, 440)
        view.reload(ident)
        app.processEvents()
        self.assertEqual(view.title.accessibleName(), preset.name)
        self.assertLessEqual(view.minimumSizeHint().width(), 570)
        self.assertLessEqual(view.scroll.widget().width(), view.scroll.viewport().width())
        dialog = self.view(profiles.Confirm(view, preset, self.base))
        self.assertIn(startup[0]["app"], dialog.details.toPlainText())

    def test_import_never_includes_startup_by_default(self):
        preset = presets.templates()["developer"]
        dialog = self.view(profile_editor.Editor(None, self.base, preset, importing=True, copy=True))
        self.assertFalse(dialog.choices["startup"].isChecked())
        self.assertNotIn("startup", dialog.value().settings)
        dialog.save()
        self.assertNotIn("startup", presets.read(presets.path_for(dialog.saved)).settings)
        self.assertFalse(prefs.profile_path().exists())

    def test_editor_customization_and_priority(self):
        editor = self.view(profile_editor.Editor(None, self.base, self.full))
        editor.choices["input"].click()
        editor.mode.setCurrentIndex(2)
        editor.gap.setCurrentIndex(23)
        with patch("profile_start.applications", return_value={}):
            editor.tabs.setCurrentIndex(2)
        editor.picker.setCurrentIndex(editor.picker.findData("terminal"))
        editor.add.click()
        editor.background.click()
        editor.append()
        self.assertIn("уже", editor.note.text())
        data = editor.value().settings
        self.assertEqual(data["startup"], [dict(app="terminal", background=True)])
        self.assertNotIn("keys", data)
        self.assertEqual(data["gap"], 23)
        self.assertEqual(data["mode"], 2)
        editor.remove.click()
        self.assertFalse(editor.value().settings["startup"])

    def test_confirmation_safe_default_and_async_switch(self):
        prefs.save(self.base)
        view = self.view(profiles.Profiles())
        view.reload("gaming")
        dialog = self.view(profiles.Confirm(view, view.items["gaming"], self.base))
        QTest.keyClick(dialog, Qt.Key_Return)
        self.assertEqual(dialog.result(), QDialog.Rejected)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(prefs.load(), self.base)
        with patch.object(profiles.Confirm, "exec_", return_value=QDialog.Accepted):
            view.confirm()
            for _ in range(120):
                QTest.qWait(8)
                if view.job is None:
                    break
        self.assertIsNone(view.job)
        self.assertTrue(view.isEnabled())
        self.assertEqual(prefs.load()["power"], 2)
        self.assertIn("previous", view.items)
        self.assertFalse(view.delete.isEnabled())
        self.assertEqual(view.items["previous"].settings, self.base)


class CommandLine(Sandbox):
    def command(self, *args, success=True):
        script = Path(__file__).resolve().parents[1]/"atom"
        result = subprocess.run([script, "profiles", *args], capture_output=True,
                                text=True, timeout=6)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stdout

    def test_terminal_roundtrip_and_preview_without_writes(self):
        self.assertIn("Developer", self.command("list"))
        self.assertIn("Только срочные", self.command("show", "gaming"))
        self.assertFalse(prefs.profile_path().exists())
        self.command("save", "До игры")
        self.command("apply", "Gaming")
        self.assertEqual(prefs.load()["power"], 2)
        self.assertTrue(prefs.load()["pause_monitor"])
        self.assertIn("✓ Gaming", self.command("list"))
        self.command("apply", "До игры")
        self.assertEqual(prefs.load(), prefs.defaults())
        self.command("apply", "Developer", "--open", success=False)
        self.assertEqual(prefs.load(), prefs.defaults())

    def test_terminal_export_never_overwrites_or_uses_shell(self):
        destination = self.root/"профиль.json"
        self.command("export", "Текущие", str(destination))
        self.assertEqual(presets.read(destination).settings, prefs.defaults())
        before = destination.read_bytes()
        self.command("export", "Gaming", str(destination), success=False)
        self.command("apply", "Gaming; echo bad", success=False)
        self.assertEqual(destination.read_bytes(), before)


class Preview(Sandbox):
    def setUp(self):
        super().setUp()
        import profile_trial
        self.api = profile_trial
        self.wm = self.session()
        self.target = presets.templates()["developer"]

    def test_timeout_and_disconnect_are_cancel(self):
        reader, writer = os.pipe()
        try:
            self.assertFalse(self.api.decision(reader, seconds=.015))
            os.write(writer, b"N")
            self.assertFalse(self.api.decision(reader, seconds=.1))
            os.write(writer, b"Y")
            self.assertTrue(self.api.decision(reader, seconds=.1))
        finally:
            os.close(writer)
        try:
            self.assertFalse(self.api.decision(reader, seconds=.1))
        finally:
            os.close(reader)

    def test_cancel_never_writes_private_files_or_starts_clients(self):
        prefs.write(prefs.backup_path(), prefs.encode(dict(self.base, gap=26)))
        paths = (prefs.profile_path(), prefs.backup_path())
        original = [p.read_bytes() for p in paths]

        def checking():
            self.assertEqual(prefs.load(), self.base)
            self.assertEqual(prefs.read_profile(self.root/"active.json"), self.target.overlay(self.base))
            with self.assertRaisesRegex(ValueError, "проверку профиля"):
                prefs.cycle()
            return False

        with patch("profile_start.effects") as effects:
            result = self.api.trial(self.target, self.base, True, checking)
            self.assertEqual(result, (False, []))
            effects.assert_not_called()
        self.assertEqual([p.read_bytes() for p in paths], original)
        self.assertEqual(prefs.read_profile(self.root/"active.json"), self.base)
        self.assertEqual((self.root/"sway.conf").read_text(), prefs.config(self.base, self.root))
        self.assertFalse((self.root/"profile-trial").exists())

    def test_broken_confirmation_pipe_rolls_back(self):
        with self.assertRaises(BrokenPipeError):
            self.api.trial(self.target, self.base, True, Mock(side_effect=BrokenPipeError))
        self.assertEqual(prefs.read_profile(self.root/"active.json"), self.base)
        self.assertFalse(prefs.backup_path().exists())

    def test_keep_applies_effects_after_disk_commit(self):
        def effects(cfg, notifications, start):
            self.assertEqual(prefs.load(), cfg)
            self.assertTrue(notifications)
            self.assertTrue(start)
            return ["ok"]

        with patch("profile_start.effects", effects):
            result = self.api.trial(self.target, self.base, True, lambda: True)
        self.assertEqual(result, (True, ["ok"]))
        self.assertEqual(prefs.read_profile(prefs.backup_path()), self.base)
        self.assertEqual(prefs.load(), self.target.overlay(self.base))

    def test_new_bindings_default_to_trial(self):
        modified = dict(self.base, keys=dict(self.base["keys"], files="Super+J"))
        dialog = profiles.Confirm(None, presets.capture("Input", modified), self.base)
        self.assertTrue(dialog.preview.isChecked())
        self.assertFalse(dialog.launch.isChecked())
        dialog.deleteLater()

    def test_restore_geometry_skips_replaced_and_pinned_windows(self):
        info = dict(id=134, pid=3, app_id="foot", rect=dict(x=10, y=8, width=500, height=300))
        tree = dict(type="workspace", num=1, floating_nodes=[info, dict(info, id=22, sticky=True)])
        saved = self.api.geometry_snapshot(tree)
        self.assertEqual(list(saved), [134])
        self.wm.request.return_value = dict(tree, floating_nodes=[dict(info, pid=9)])
        self.api.restore_geometry(self.root, saved)
        self.wm.command.assert_not_called()
        self.wm.request.return_value = tree
        self.api.restore_geometry(self.root, saved)
        self.assertIn("move absolute position 10 px 8 px", self.wm.command.call_args.args[0])
