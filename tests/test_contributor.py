import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "tools"
sys.path.insert(0, str(SCRIPTS))

import contributor  # noqa: E402


class ContributorTests(unittest.TestCase):
    def test_handle_rejects_trailing_newline(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                contributor.profile_path(Path(tmp), "alice\n")
            with self.assertRaises(ValueError):
                contributor.profile_path(Path(tmp), "alice\r\n")
            self.assertEqual(
                contributor.profile_path(Path(tmp), "alice"),
                Path(tmp) / "logs" / "contributors" / "alice.json",
            )

    def test_ensure_profile_creates_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path, created = contributor.ensure_profile(root, "alice", "Alice")
            self.assertTrue(created)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["handle"], "alice")
            self.assertEqual(data["display_name"], "Alice")
            self.assertEqual([p.name for p in path.parent.iterdir()], ["alice.json"])

    def test_ensure_profile_does_not_overwrite_concurrent_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = contributor.profile_path(root, "carol")
            target.parent.mkdir(parents=True)
            original = '{"handle": "carol", "marker": "concurrent"}\n'
            real_exists = Path.exists

            def racing_exists(self_path, *args, **kwargs):
                result = real_exists(self_path, *args, **kwargs)
                if self_path == target and not result:
                    # Another process creates the profile right after the check.
                    target.write_text(original, encoding="utf-8")
                return result

            with mock.patch.object(Path, "exists", racing_exists):
                path, created = contributor.ensure_profile(root, "carol")
            self.assertEqual(path, target)
            self.assertFalse(created)
            self.assertEqual(target.read_text(encoding="utf-8"), original)
            self.assertEqual([p.name for p in target.parent.iterdir()], ["carol.json"])

    def test_ensure_profile_cleans_temp_file_on_link_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(contributor.os, "link", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    contributor.ensure_profile(root, "bob")
            contributors_dir = root / "logs" / "contributors"
            self.assertTrue(contributors_dir.exists())
            self.assertEqual(list(contributors_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
