"""Atom's terminal must preserve personal foot settings and stay a normal shell."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"desktop"))
import atom_profile as prefs
import terminal
import themes


class Terminal(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=work.name, ATOM_RUNTIME=work.name)
        env.start()
        self.addCleanup(env.stop)

    def test_hotkeys_and_active_profile_match(self):
        cfg = prefs.defaults()
        cfg["theme"] = "wada-318-day"
        cfg["keys"]["terminal"] = "Super+V"
        prefs.write(self.root/"active.json", prefs.encode(cfg))
        rendered = prefs.config(cfg, self.root)
        options = terminal.session_options()
        for binding in ("Mod1+Return", "Mod4+v"):
            self.assertIn(binding + " exec foot " + " ".join(options) + "\n", rendered)
        self.assertTrue(options)
        self.assertEqual(options, terminal.options(cfg))
        (self.root/"active.json").write_text("bad")
        self.assertEqual(terminal.session_options(), [])

    def test_personal_config_wins_without_rewriting(self):
        ini = self.root/"foot"/"foot.ini"
        ini.parent.mkdir()
        original = "[main]\npad=2x2\n"
        ini.write_text(original)
        self.assertEqual(terminal.options(prefs.defaults()), [])
        self.assertIn("Mod1+Return exec foot\n", prefs.config(prefs.defaults(), self.root))
        self.assertEqual(ini.read_text(), original)

    def test_all_palettes_legible_and_no_shell_syntax(self):
        for theme in themes.NAMES:
            args = terminal.options(dict(prefs.defaults(), theme=theme))
            self.assertEqual(args[0], "--override=pad=10x8")
            for arg in args[1:]:
                self.assertRegex(arg, r"^--override=colors\.[a-z0-9-]+=[a-f0-9]{6}$")
            colors = {arg.split("=")[1].split(".")[1]: "#" + arg.split("=")[2] for arg in args[1:]}
            self.assertGreaterEqual(themes.contrast(colors["selection-foreground"],
                                                    colors["selection-background"]), 4.5)
            for key, color in colors.items():
                if key != "background" and not key.startswith("selection-"):
                    self.assertGreaterEqual(themes.contrast(color, colors["background"]), 4.5, (theme, key))

    @unittest.skipUnless(shutil.which("foot"), "foot is verified on Debian in CI")
    def test_real_foot_config(self):
        for theme in themes.NAMES:
            args = terminal.options(dict(prefs.defaults(), theme=theme))
            subprocess.run(["foot", "--check-config", *args], check=True, timeout=5)

    def test_info_needs_no_display_or_password(self):
        result = subprocess.run([ROOT/"atom", "terminal", "--info"], text=True,
                                capture_output=True, check=True, timeout=4,
                                env=dict(os.environ, WAYLAND_DISPLAY=""))
        self.assertIn("Alt+Enter", result.stdout)

    @patch("packages.os.access", return_value=True)
    @patch.dict(os.environ, ATOM_KIND="nested")
    def test_nested_warning(self, access):
        with patch.object(Path, "exists", return_value=False):
            info = terminal.help_text()
        self.assertIn("основную систему", info)
        self.assertIn("sudo -k", info)

    def test_lazy_completion(self):
        for line, expected in (("ter", "terminal"), ("terminal --i", "--info"),
                               ("profiles sh", "show"), ("profiles apply abc --", "--open")):
            result = subprocess.run(["bash", "--noprofile", "--norc", "-c",
                                     'source "$1"; shift; COMP_WORDS=(atom-desktop "$@"); '
                                     'COMP_CWORD=$#; _atom_desktop; echo "${COMPREPLY[@]}"',
                                     "test", ROOT/"packaging"/"atom-desktop.bash", *line.split()],
                                    check=True, text=True, capture_output=True)
            self.assertEqual(result.stdout.strip(), expected)
