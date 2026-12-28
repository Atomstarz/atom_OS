"""No sudo, network or host package changes. Exercise Debian's real resolver on a tiny index."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, call, Mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
from PyQt5.QtCore import Qt, QCoreApplication, QEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog
import atom_profile as profile
import apps
import packages as pkg

app = QApplication.instance() or QApplication(["atom-apps-test"])


class AptFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        arch = subprocess.check_output([pkg.DPKG, "--print-architecture"], text=True).strip()
        for directory in ("dpkg/info", "dpkg/updates", "lists/partial", "archives/partial", "empty"):
            (root/directory).mkdir(parents=True)
        config = root/"test.conf"
        config.write_text(f"""Dir::Etc::parts "{root}/empty";
Dir::Etc::main "/dev/null";
Dir::Etc::sourceparts "{root}/empty";
Dir::Etc::sourcelist "{root}/sources.list";
Dir::State::status "{root}/dpkg/status";
Dir::State::lists "{root}/lists";
Dir::State::extended_states "{root}/extended";
Dir::Cache "{root}";
Dir::Cache::archives "{root}/archives";
Dir::Cache::pkgcache "";
Dir::Cache::srcpkgcache "";
Dir::Log "{root}";
APT::Architecture "{arch}";
Acquire::Languages "none";
""")
        (root/"sources.list").write_text("deb file:/example stable main\n")

        def paragraph(name, version="1.0", extra="", local=False):
            source = "Status: install ok installed" if local else f"Filename: pool/{name}.deb\nSize: 345"
            return (f"Package: {name}\nArchitecture: {arch}\nVersion: {version}\n{source}\n"
                    f"Maintainer: Test <test@example.com>\nPriority: optional\nSection: utils\n"
                    f"{extra}Description: Example {name}\n\n")
        (root/"dpkg/status").write_text(
            paragraph("example-app", local=True) + paragraph("example-old", local=True)
            + paragraph("example-core", extra="Essential: yes\n", local=True)
            + paragraph("example-used", local=True)
            + paragraph("example-user", extra="Depends: example-used\n", local=True))
        (root/f"lists/_example_dists_stable_main_binary-{arch}_Packages").write_text(
            paragraph("example-app", "2.0") + paragraph("example-dep")
            + paragraph("example-new", extra="Depends: example-dep\n"))
        run = subprocess.run

        def isolated(args, **kwargs):
            if args[0] == "/usr/bin/dpkg-query":
                args = [args[0], "--admindir=" + str(root/"dpkg"), *args[1:]]
            elif args[0] == pkg.DPKG:
                self.assertIn(args[1], ("--print-architecture", "--compare-versions"))
            else:
                self.assertIn(args[0], ("/usr/bin/apt", "/usr/bin/apt-cache", pkg.GET))
                if args[0] == pkg.GET:
                    self.assertIn("--simulate", args)
                kwargs["env"]["APT_CONFIG"] = str(config)
            return run(args, **kwargs)

        guard = patch.object(subprocess, "run", isolated)
        guard.start()
        self.addCleanup(guard.stop)

    def test_all_packages_including_installed_only_and_update(self):
        rows, warning = pkg.catalog()
        self.assertFalse(warning)
        self.assertEqual(len(rows), 7)
        by_name = {p.name: p for p in rows}
        self.assertEqual(by_name["example-app"].update, "2.0")
        self.assertEqual(by_name["example-old"].version, "1.0")
        self.assertTrue(by_name["example-core"].protected)
        self.assertFalse(by_name["example-new"].version)

    def test_install_and_upgrade_plan_with_real_apt(self):
        add = pkg.preview("install", "example-new")
        self.assertEqual(len(add.lines), 2)
        self.assertIn("example-dep", add.lines[0])
        self.assertIn("--no-remove", add.command)
        self.assertIn("--no-upgrade", add.command)
        self.assertEqual(add.command[-1], "example-new=1.0")
        upgrade = pkg.preview("upgrade", "example-app")
        self.assertEqual(upgrade.lines, ("example-app    1.0 → 2.0",))
        self.assertIn("--only-upgrade", upgrade.command)
        self.assertIn("--no-remove", upgrade.command)
        self.assertEqual(upgrade.command[-1], "example-app=2.0")
        self.assertNotIn("-y", upgrade.command)

    def test_remove_single_only(self):
        self.assertEqual(pkg.preview("remove", "example-old").command,
                         (pkg.DPKG, "--remove", "example-old"))
        with self.assertRaisesRegex(pkg.Problem, "example-user"):
            pkg.preview("remove", "example-used")
        with self.assertRaisesRegex(pkg.Problem, "защищает"):
            pkg.preview("remove", "example-core")
        with self.assertRaises(pkg.Problem):
            pkg.preview("install", "example-old")


class Safety(unittest.TestCase):
    def test_invalid_operands_fail_before_running_any_process(self):
        with patch.object(subprocess, "run") as run:
            for name in ("", "--yes", "foo:amd64", "./app.deb", "app=42", "app*", "x y", "foo\n", "a;id"):
                with self.subTest(name=name), self.assertRaises(pkg.Problem):
                    pkg.preview("install", name)
            with self.assertRaises(pkg.Problem):
                pkg.preview("purge", "abc")
            with self.assertRaises(pkg.Problem):
                pkg.preview("refresh", "abc")
            run.assert_not_called()

    def test_reject_held_package_critical_changes_and_ambiguous_simulations(self):
        with patch.object(pkg, "installed", return_value={"firefox-esr": pkg.Package(
                "firefox-esr", "", "1", held=True)}), patch.object(pkg, "read") as read:
            with self.assertRaises(pkg.Problem):
                pkg.preview("upgrade", "firefox-esr")
            with self.assertRaises(pkg.Problem):
                pkg.preview("install", "atom-desktop")
            read.assert_not_called()
        for result in ("Inst test [2] (1 main)", "Inst test (1 main)\nRemv foo",
                       "Inst test (1 main)\nConf bar", "Inst other (1 main)",
                       "Inst test (1 main)\nPurg foo", "Inst test", ""):
            with self.subTest(result=result), self.assertRaises(pkg.Problem):
                pkg.changes(result, "install", "test", {})

    @patch("packages.available", return_value="")
    @patch("packages.os.geteuid", return_value=1000)
    def test_changed_plan_rejected_after_auth(self, *_):
        plan = pkg.preview("refresh")
        with patch.object(subprocess, "run", return_value=Mock(returncode=0)) as run:
            with self.assertRaisesRegex(pkg.Problem, "изменился"):
                pkg.execute("refresh", "", "a"*64)
            run.assert_called_once_with([pkg.SUDO, "-v"])
            run.reset_mock()
            pkg.execute("refresh", "", plan.fingerprint())
            self.assertEqual(run.call_args_list, [call([pkg.SUDO, "-v"]),
                                                  call([pkg.SUDO, "--", pkg.GET, "--error-on=any", "update"])])

    def test_previous_profile_and_opt_in_binding(self):
        cfg = profile.defaults()
        del cfg["keys"]["apps"]
        del cfg["keys"]["profiles"]
        cfg["keys"]["controls"] = "Super+V"
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)/"profile.json"
            path.write_text(json.dumps(cfg))
            new = profile.read_profile(path)
            self.assertEqual(new["keys"], dict(cfg["keys"], apps="Off", profiles="Off"))
            self.assertEqual(json.loads(path.read_text()), cfg)
            new["keys"] = profile.binding_preset(new["keys"], "Ctrl+Alt")
            self.assertIn("Ctrl+Mod1+a exec atom-ui apps", profile.config(new, path.parent))


class Window(unittest.TestCase):
    def setUp(self):
        data = [pkg.Package("atom-desktop", "Session", "0.8.0", protected=True),
                pkg.Package("example", "Music editor"),
                pkg.Package("tool", "Image editor", "1.0", "2.0")]
        for mock in (patch("packages.catalog", return_value=(data, "")),
                     patch("packages.available", return_value="")):
            mock.start()
            self.addCleanup(mock.stop)
        self.w = apps.Apps()
        self.w.show()
        self.addCleanup(self.close)
        self.settle()

    def settle(self):
        for _ in range(120):
            QTest.qWait(8)
            if self.w.job is None:
                return
        self.fail("Worker did not finish")

    def close(self):
        self.w.close()
        self.settle()
        self.w.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_all_by_default_then_filter_and_search(self):
        w = self.w
        self.assertEqual(w.group.checkedId(), 0)
        self.assertEqual(w.model.rowCount(), 3)
        self.assertFalse(w.remove.isEnabled())
        w.group.button(1).click()
        self.assertEqual(w.model.rowCount(), 2)
        w.group.button(2).click()
        self.assertEqual(w.selected().name, "tool")
        self.assertEqual(w.install.text(), "Обновить")
        w.group.button(0).click()
        w.search.setText("MUSIC editor")
        QTest.keyClick(w.search, Qt.Key_Return)
        self.assertEqual(w.selected().name, "example")
        self.assertFalse(w.remove.isVisible())
        self.assertEqual(w.install.text(), "Установить")
        w.search.setText("no match")
        w.filter()
        self.assertIsNone(w.selected())
        self.assertFalse(w.install.isVisible())

    def test_cancel_does_not_open_the_terminal(self):
        with patch.object(apps.Review, "exec_", return_value=QDialog.Rejected), \
                patch("apps.QProcess.start") as launch:
            self.w.sync.click()
            self.settle()
            launch.assert_not_called()
            self.assertIn("отменены", self.w.status.text())

    def test_approval_runs_only_the_reviewed_target_and_reloads(self):
        plan = pkg.Plan("install", "example", ("example    + 1",), (pkg.GET, "install", "example=1"))
        with patch("packages.preview", return_value=plan) as simulate, \
                patch.object(apps.Review, "exec_", return_value=QDialog.Accepted), \
                patch("packages.FOOT", "/usr/bin/true"), \
                patch("packages.terminal_args", wraps=pkg.terminal_args) as terminal:
            self.w.table.selectRow(1)
            self.w.install.click()
            for _ in range(120):
                QTest.qWait(8)
                if not self.w.busy():
                    break
            self.assertFalse(self.w.busy())
            simulate.assert_called_once_with("install", "example")
            terminal.assert_called_once_with(plan)
            self.assertEqual(pkg.terminal_args(plan)[-3:], ["install", "example", plan.fingerprint()])
            self.assertEqual(pkg.catalog.call_count, 2)
            self.assertEqual(self.w.selected().name, "example")
            self.assertIn("завершена", self.w.status.text())

    def test_enter_cancels_the_dialog(self):
        dialog = apps.Review(self.w, pkg.preview("refresh"))
        dialog.show()
        QTest.qWait(35)
        QTest.keyClick(dialog, Qt.Key_Return)
        self.assertEqual(dialog.result(), QDialog.Rejected)
        self.assertFalse(dialog.isVisible())

    def test_live_mode_blocks_mutations(self):
        with patch.object(pkg, "preview") as preview:
            self.w.restriction = "Live"
            self.w.table.selectRow(1)
            self.w.sync.click()
            self.w.install.click()
            self.assertFalse(self.w.sync.isEnabled())
            self.assertFalse(self.w.install.isEnabled())
            preview.assert_not_called()
