import os
import platform
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / ".agents" / "skills" / "machine-inventory" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import merge_inventory as mi  # noqa: E402

BASE = """# header
decisions:
  runner_machine: null

machines:
- label: "lead-mac"
  owner: "L"
  ram_gb: 24
  at_or_below_reference_pc: false   # comment
  second_steam_account: null
  runner_candidate: null
  notes: "Основная машина лида"
"""


def entry(label: str, ram: int) -> str:
    return (
        f'- label: "{label}"\n  owner: "L"\n  ram_gb: {ram}\n'
        "  at_or_below_reference_pc: null   # comment\n  second_steam_account: null\n"
        '  runner_candidate: null\n  notes: ""\n'
    )


class TestMergeInventory(unittest.TestCase):
    def test_append_new_label(self) -> None:
        out = mi.merge(BASE, entry("s-win", 32))
        self.assertEqual(out.count("- label:"), 2)
        self.assertTrue(out.rstrip().endswith('notes: ""'))

    def test_replace_keeps_human_fields(self) -> None:
        out = mi.merge(BASE, entry("lead-mac", 48))
        self.assertEqual(out.count("- label:"), 1)
        self.assertIn("ram_gb: 48", out)
        self.assertIn("at_or_below_reference_pc: false   # comment", out)
        self.assertIn('notes: "Основная машина лида"', out)
        self.assertIn("decisions:\n  runner_machine: null", out)

    def test_marker_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, XDG_STATE_HOME=tmp, LOCALAPPDATA=tmp)
            cmd = [sys.executable, str(SCRIPTS / "merge_inventory.py")]
            self.assertEqual(subprocess.run(cmd + ["--check"], env=env, capture_output=True).returncode, 1)
            subprocess.run(cmd + ["--mark", "lead-mac"], env=env, check=True, capture_output=True)
            self.assertEqual(subprocess.run(cmd + ["--check"], env=env, capture_output=True).returncode, 0)

    @unittest.skipUnless(platform.system() in ("Darwin", "Linux"), "bash-скрипт описи только для macOS и Linux")
    def test_shell_inventory_output_merges(self) -> None:
        res = subprocess.run(
            ["bash", str(SCRIPTS / "machine-inventory.sh"), "test-box", "C"], capture_output=True, text=True, check=True
        )
        for key in ("label:", "owner:", "collected_on:", "os:", "ram_gb:", "gpu:", "runner_candidate:"):
            self.assertIn(key, res.stdout)
        self.assertEqual(mi.label_of(res.stdout), "test-box")
        out = mi.merge(BASE, res.stdout)
        self.assertEqual(out.count("- label:"), 2)


if __name__ == "__main__":
    unittest.main()
