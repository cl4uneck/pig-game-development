import json
import os
import platform
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / ".agents" / "skills" / "machine-inventory" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import merge_inventory as mi  # noqa: E402

BASE = """# header
decisions:
  second_steam_machine: null

machines:
- label: "o-mac"
  owner: "O"
  ram_gb: 24
  at_or_below_reference_pc: false   # comment
  second_steam_account: null
  notes: "Основная машина Oleksandr"
"""


def entry(label: str, ram: int) -> str:
    return (
        f'- label: "{label}"\n  owner: "O"\n  ram_gb: {ram}\n'
        "  at_or_below_reference_pc: null   # comment\n  second_steam_account: null\n"
        '  notes: ""\n'
    )


class TestMergeInventory(unittest.TestCase):
    def test_append_new_label(self) -> None:
        out = mi.merge(BASE, entry("s-win", 32))
        self.assertEqual(out.count("- label:"), 2)
        self.assertTrue(out.rstrip().endswith('notes: ""'))

    def test_replace_keeps_human_fields(self) -> None:
        out = mi.merge(BASE, entry("o-mac", 48))
        self.assertEqual(out.count("- label:"), 1)
        self.assertIn("ram_gb: 48", out)
        self.assertIn("at_or_below_reference_pc: false   # comment", out)
        self.assertIn('notes: "Основная машина Oleksandr"', out)
        self.assertIn("decisions:\n  second_steam_machine: null", out)

    def test_marker_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, XDG_STATE_HOME=tmp, LOCALAPPDATA=tmp)
            cmd = [sys.executable, str(SCRIPTS / "merge_inventory.py")]
            self.assertEqual(subprocess.run(cmd + ["--check"], env=env, capture_output=True, timeout=60).returncode, 1)
            subprocess.run(cmd + ["--mark", "o-mac"], env=env, check=True, capture_output=True, timeout=60)
            self.assertEqual(subprocess.run(cmd + ["--check"], env=env, capture_output=True, timeout=60).returncode, 0)

    def test_marker_stores_pr_and_check_uses_same_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, XDG_STATE_HOME=tmp, LOCALAPPDATA=tmp, PYTHONIOENCODING="ascii")
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp, "LOCALAPPDATA": tmp}):
                expected = mi.marker_path()
            cmd = [sys.executable, str(SCRIPTS / "merge_inventory.py")]
            res = subprocess.run(cmd + ["--check"], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            self.assertEqual(res.returncode, 1)
            self.assertIn(str(expected), res.stdout)
            self.assertEqual(res.stderr, "")
            url = "https://github.com/cl4uneck/pig-game-development/pull/7"
            subprocess.run(cmd + ["--mark", "s-win", "--pr", url], env=env, check=True, capture_output=True, timeout=60)
            self.assertEqual(json.loads(expected.read_text(encoding="utf-8"))["pr"], url)
            res = subprocess.run(cmd + ["--check"], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            self.assertEqual(res.returncode, 0)
            self.assertIn(url, res.stdout)

    def test_trailing_comment_and_top_level_key_preserved(self) -> None:
        text = BASE + "\n# конец списка машин\nextra:\n  key: 1\n"
        out = mi.merge(text, entry("s-win", 32))
        self.assertEqual(out.count("- label:"), 2)
        self.assertTrue(out.endswith("# конец списка машин\nextra:\n  key: 1\n"))
        self.assertLess(out.index('- label: "s-win"'), out.index("# конец списка машин"))
        again = mi.merge(out, entry("s-win", 64))
        self.assertEqual(again.count("- label:"), 2)
        self.assertIn("ram_gb: 64", again)
        self.assertTrue(again.endswith("# конец списка машин\nextra:\n  key: 1\n"))

    def test_comment_between_entries_keeps_second_entry(self) -> None:
        text = BASE + "\n# вторая машина\n" + entry("s-win", 32)
        out = mi.merge(text, entry("s-win", 64))
        self.assertEqual(out.count("- label:"), 2)
        self.assertIn("# вторая машина", out)
        self.assertIn("ram_gb: 64", out)

    def test_indented_label_with_comment(self) -> None:
        self.assertEqual(mi.label_of('  - label: "s-win"   # машина S\n'), "s-win")
        self.assertEqual(mi.label_of("- label: c-deck # Steam Deck\n"), "c-deck")
        text = "machines:\n" + "".join("  " + line for line in entry("o-mac", 24).splitlines(keepends=True))
        text = text.replace('- label: "o-mac"', '- label: "o-mac"   # Oleksandr')
        out = mi.merge(text, entry("s-win", 32))
        self.assertIn('\n  - label: "s-win"\n    owner: "O"\n', out)
        replaced = mi.merge(out, entry("o-mac", 48))
        self.assertEqual(replaced.count("- label:"), 2)
        self.assertIn("    ram_gb: 48", replaced)

    def test_field_keeps_hash_inside_quotes(self) -> None:
        old = entry("o-mac", 24).replace('notes: ""', 'notes: "см. #12, раннер #2"   # спросить S')
        self.assertEqual(mi.field(old, "notes"), '"см. #12, раннер #2"')
        self.assertEqual(mi.field("  notes: 'a #b'\n", "notes"), "'a #b'")
        out = mi.merge("machines:\n" + old, entry("o-mac", 48))
        self.assertIn('notes: "см. #12, раннер #2"   # спросить S', out)

    def test_machines_first_line(self) -> None:
        out = mi.merge("machines:\n" + entry("o-mac", 24), entry("s-win", 32))
        self.assertTrue(out.startswith('machines:\n- label: "o-mac"'))
        self.assertEqual(out.count("- label:"), 2)

    def test_machines_last_line_without_newline(self) -> None:
        out = mi.merge("# header\nmachines:", entry("s-win", 32))
        self.assertEqual(out, "# header\nmachines:\n" + entry("s-win", 32))

    def test_machines_empty_flow_list(self) -> None:
        out = mi.merge("decisions: {}\nmachines: []   # пока пусто\nother: 1\n", entry("s-win", 32))
        self.assertEqual(out, "decisions: {}\nmachines: # пока пусто\n" + entry("s-win", 32) + "other: 1\n")

    def test_crlf_input(self) -> None:
        out = mi.merge(BASE.replace("\n", "\r\n"), entry("o-mac", 48).replace("\n", "\r\n"))
        self.assertNotIn("\r", out)
        self.assertEqual(out.count("- label:"), 1)
        self.assertIn("ram_gb: 48", out)
        self.assertIn('notes: "Основная машина Oleksandr"', out)

    def test_cli_reads_utf8_stdin_and_writes_lf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "machines.yaml"
            target.write_bytes(BASE.replace("\n", "\r\n").encode("utf-8"))
            new = entry("s-win", 32).replace('notes: ""', 'notes: "Ноутбук S"')
            env = dict(os.environ, PYTHONIOENCODING="ascii")
            res = subprocess.run(
                [sys.executable, str(SCRIPTS / "merge_inventory.py"), "--file", str(target)],
                input=("\ufeff" + new.replace("\n", "\r\n")).encode("utf-8"),
                env=env,
                capture_output=True,
                timeout=60,
            )
            self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", "replace"))
            data = target.read_bytes()
            self.assertNotIn(b"\r", data)
            self.assertIn('notes: "Ноутбук S"'.encode("utf-8"), data)
            self.assertIn('notes: "Основная машина Oleksandr"'.encode("utf-8"), data)
            self.assertIn(b"s-win -> ", res.stdout)

    @unittest.skipUnless(platform.system() in ("Darwin", "Linux"), "bash-скрипт описи только для macOS и Linux")
    def test_shell_inventory_output_merges(self) -> None:
        res = subprocess.run(
            ["bash", str(SCRIPTS / "machine-inventory.sh"), "test-box", "C"], capture_output=True, text=True, check=True
        , encoding="utf-8", errors="replace", timeout=60)
        for key in ("label:", "owner:", "collected_on:", "os:", "ram_gb:", "gpu:", "second_steam_account:"):
            self.assertIn(key, res.stdout)
        self.assertNotIn("runner_candidate:", res.stdout)
        self.assertEqual(mi.label_of(res.stdout), "test-box")
        out = mi.merge(BASE, res.stdout)
        self.assertEqual(out.count("- label:"), 2)



class TestBlockScalar(unittest.TestCase):
    def test_block_scalar_notes_survive_reinventory(self) -> None:
        base = BASE.replace('  notes: "Основная машина Oleksandr"\n', "  notes: |\n    multi line\n    second\n")
        out = mi.merge(base, entry("o-mac", 48))
        self.assertIn("  notes: |\n    multi line\n    second\n", out)
        self.assertEqual(out.count("- label:"), 1)

if __name__ == "__main__":
    unittest.main()
