"""Small archives only. No external API or physical device needed."""
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"desktop"))
import live_iso as live


class LiveISO(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.dest = self.directory/"Atom Live.iso"
        self.data = b"live image" * 1234
        self.job = dict(id=14, head_branch="main", head_sha="ab"*20, repository_id=1,
                        head_repository_id=1)
        self.run = dict(self.job, path=".github/workflows/check.yml",
                        event="push", status="completed", conclusion="success")

    def archive(self, bad=False, extra=False):
        data = io.BytesIO()
        digest = hashlib.sha256(self.data).hexdigest()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(live.ISO, b"wrong" if bad else self.data)
            z.writestr("SHA256SUMS", f"{digest}  {live.ISO}\n")
            if extra:
                z.writestr("../unexpected", "unexpected")
        metadata = dict(name=live.NAME, workflow_run=self.job, id=1, expired=False,
                        created_at="2026-12-31T15:37:26Z",
                        size_in_bytes=data.tell(), digest="sha256:" + hashlib.sha256(data.getvalue()).hexdigest())
        return data, metadata

    def test_select_successful_main_and_skip_other_branches_and_expired(self):
        _, good = self.archive()
        other = dict(good, id=4, workflow_run=dict(self.job, head_branch="testing"))
        expired = dict(good, id=3, expired=True)
        untested = dict(good, id=2, workflow_run=dict(self.job, id=15), created_at="2026-12-31T15:38:00Z")
        with patch.object(live, "github", side_effect=[dict(artifacts=[good, other, expired, untested]),
                                                      dict(self.run, conclusion=None), self.run]) as api:
            self.assertEqual(live.latest(), good)
            self.assertEqual(api.call_count, 3)

    def test_artifact_ids_do_not_determine_age(self):
        _, later = self.archive()
        earlier = dict(later, id=23, workflow_run=dict(self.job, id=13),
                       created_at="2026-12-31T15:30:00Z")
        with patch.object(live, "github", side_effect=[dict(artifacts=[earlier, later]), self.run]) as api:
            self.assertEqual(live.latest(), later)
            api.assert_called_with("runs/14")

    def test_no_wrong_workflow_or_commit(self):
        _, good = self.archive()
        for field in ("path", "head_sha", "event", "head_branch"):
            with patch.object(live, "github", side_effect=[dict(artifacts=[good]),
                                                          dict(self.run, **{field: "other"})]):
                with self.assertRaises(ValueError):
                    live.latest()

    def test_verify_then_publish_and_keep_other_images(self):
        other = self.directory/"old.iso"
        other.write_bytes(b"keep")
        self.assertTrue(live.publish(*self.archive(), self.dest))
        self.assertFalse(live.publish(*self.archive(), self.dest))
        self.assertEqual(self.dest.read_bytes(), self.data)
        self.assertEqual(other.read_bytes(), b"keep")

    def test_never_replace_a_different_file_or_link(self):
        self.dest.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            live.publish(*self.archive(), self.dest)
        self.assertEqual(self.dest.read_bytes(), b"keep")
        other = self.directory/"link.iso"
        other.symlink_to(self.dest)
        with self.assertRaises(ValueError):
            live.publish(*self.archive(), other)
        self.assertTrue(other.is_symlink())

    def test_bad_zip_hash_iso_hash_or_members_leave_no_partial_image(self):
        data, info = self.archive()
        for fixture in ((data, dict(info, digest="sha256:"+"0"*64)),
                        self.archive(bad=True), self.archive(extra=True)):
            with self.assertRaises(ValueError):
                live.publish(*fixture, self.dest)
            self.assertEqual(list(self.directory.iterdir()), [])

    def test_ventoy_refuses_unmounted_folder(self):
        with patch.object(Path, "is_mount", return_value=False), patch.object(Path, "mkdir") as mkdir:
            with self.assertRaises(ValueError):
                live.ventoy()
            mkdir.assert_not_called()
