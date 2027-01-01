"""Regression tests for #1548: PR gate coverage, required checks, macOS system symlinks."""
import importlib.util
import json
from pathlib import Path, PurePosixPath
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ("no-secrets", "lfs-pointers", "unity-meta-pairs", "case-collisions", "versions-manifest")


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MockPath(PurePosixPath):
    def absolute(self):
        return self

    def is_symlink(self):
        return False


class CiGateGaps(unittest.TestCase):
    def test_workflow_pins_python_and_runs_stdlib_checks(self):
        text = (ROOT / ".github/workflows/checks.yml").read_text(encoding="utf-8")
        self.assertNotIn('python-version: "3.x"', text)
        self.assertIn('python-version: "3.12"', text)
        self.assertIn("python3 tools/check.py --only " + ",".join(CHECKS), text)

    def test_session_publication_is_required(self):
        config = json.loads((ROOT / "tools/team_config.json").read_text(encoding="utf-8"))
        self.assertIn("session publication", config["required_checks"]["cl4uneck/pig-game-development"])

    def test_macos_system_symlinks_are_normalized(self):
        for name in ("flow", "flow_push_guard"):
            module = load(name)
            with patch.object(module.sys, "platform", "darwin"):
                for raw, want in (("/tmp/x/a.json", "/private/tmp/x/a.json"),
                                  ("/var/folders/ab/T/a.json", "/private/var/folders/ab/T/a.json")):
                    got = module.macos_system_path(MockPath(raw))
                    self.assertEqual(PurePosixPath(got), PurePosixPath(want))
                for raw in ("/home/u/tmp/a", "/opt/var/a", "/tmpx/a", "/private/tmp/a"):
                    self.assertEqual(PurePosixPath(module.macos_system_path(MockPath(raw))), PurePosixPath(raw))
            with patch.object(module.sys, "platform", "linux"):
                self.assertEqual(PurePosixPath(module.macos_system_path(MockPath("/tmp/a"))), PurePosixPath("/tmp/a"))

    def test_nested_symlink_still_rejected(self):
        module = load("flow")
        with patch.object(module.sys, "platform", "darwin"), patch.object(module, "Path", MockPath), \
                patch.object(MockPath, "is_symlink", lambda self: self.name == "link"):
            with self.assertRaises(module.Refused):
                module.checked_path("/tmp/link/a.json")
            self.assertEqual(PurePosixPath(module.checked_path("/tmp/ok/a.json")), PurePosixPath("/private/tmp/ok/a.json"))


if __name__ == "__main__":
    unittest.main()
