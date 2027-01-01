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

    def test_ensure_profile_uses_atomic_replace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_replace = contributor.os.replace
            with mock.patch.object(contributor.os, "replace", side_effect=real_replace) as replace_mock:
                path, created = contributor.ensure_profile(root, "alice", "Alice")
            self.assertTrue(created)
            replace_mock.assert_called_once()
            src, dst = replace_mock.call_args.args
            self.assertEqual(Path(dst), path)
            self.assertEqual(Path(src).parent, path.parent)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["handle"], "alice")
            self.assertEqual(data["display_name"], "Alice")
            self.assertEqual([p.name for p in path.parent.iterdir()], ["alice.json"])

    def test_ensure_profile_cleans_temp_file_on_replace_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(contributor.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    contributor.ensure_profile(root, "bob")
            contributors_dir = root / "logs" / "contributors"
            self.assertTrue(contributors_dir.exists())
            self.assertEqual(list(contributors_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
