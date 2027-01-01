import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "tools"
sys.path.insert(0, str(SCRIPTS))

import unity_slots  # noqa: E402
import whoami  # noqa: E402
from unittest import mock

MACHINES = """\
reference_pc:
  ram_gb: 16

machines:
- label: "big"
  owner: "O"
  ram_gb: 32
  unity_editor_slots: 3   # задано вручную
- label: "mid"
  owner: "C"
  ram_gb: 24
- label: "tiny"
  owner: "S"
  ram_gb: 8
- label: "noram"
  ram_gb: null
decisions_after: 1
"""
UNITY = {"ram_reserve_gb": 8, "ram_per_editor_gb": 8}


class ParseMachines(unittest.TestCase):
    def test_parse(self):
        ms = unity_slots.parse_machines(MACHINES)
        self.assertEqual([m["label"] for m in ms], ["big", "mid", "tiny", "noram"])
        self.assertEqual(ms[0]["unity_editor_slots"], 3)
        self.assertEqual(ms[1]["ram_gb"], 24)
        self.assertIsNone(ms[3]["ram_gb"])

    def test_empty_list(self):
        self.assertEqual(unity_slots.parse_machines("machines: []\n"), [])


class TotalSlots(unittest.TestCase):
    def setUp(self):
        self.ms = {m["label"]: m for m in unity_slots.parse_machines(MACHINES)}

    def test_explicit_field_wins(self):
        self.assertEqual(unity_slots.total_slots(self.ms["big"], UNITY)[0], 3)

    def test_formula(self):
        self.assertEqual(unity_slots.total_slots(self.ms["mid"], UNITY)[0], 2)

    def test_formula_min_one(self):
        self.assertEqual(unity_slots.total_slots(self.ms["tiny"], UNITY)[0], 1)

    def test_unknown_machine(self):
        total, source = unity_slots.total_slots(None, UNITY)
        self.assertEqual(total, 1)
        self.assertIn("no inventory", source)

    def test_no_ram(self):
        self.assertEqual(unity_slots.total_slots(self.ms["noram"], UNITY)[0], 1)

    def test_bool_slots_and_ram_rejected(self):
        self.assertEqual(
            unity_slots.total_slots({"unity_editor_slots": True, "ram_gb": 32}, UNITY),
            (3, "formula(ram_gb)"),
        )
        self.assertEqual(
            unity_slots.total_slots({"unity_editor_slots": False, "ram_gb": True}, UNITY),
            (1, "default(no inventory)"),
        )


class RunningEditors(unittest.TestCase):
    @mock.patch.object(unity_slots.os, "name", "posix")
    def test_workers_do_not_consume_slots(self):
        mac = "/Applications/Unity/Hub/Editor/6000.0.40f1/Unity.app/Contents/MacOS/Unity"
        linux = "/opt/unity/Editor/Unity"
        ps = "\n".join([
            f"{mac} -projectPath /tmp/AssetImportWorker0/game -batchmode",
            f"{mac} -projectPath /tmp/game -assetImportWorker -workerId 0 -batchmode",
            f"{linux} -projectPath /tmp/game -name AssetImportWorker0 -batchmode",
            f"{linux} -projectPath /tmp/second -batchmode",
            f"{linux} -projectPath /tmp/assetImportWorker-game -name MainEditor",
            "/usr/bin/python3 -projectPath /tmp/game",
        ])
        self.assertEqual(unity_slots.count_running_editors(ps), 3)

    @mock.patch.object(unity_slots.os, "name", "posix")
    def test_only_workers_and_other_processes(self):
        ps = "/opt/unity/Editor/Unity -projectPath /tmp/game -name AssetImportWorker1\n/usr/bin/python3 other.py"
        self.assertEqual(unity_slots.count_running_editors(ps), 0)

    @mock.patch.object(unity_slots.os, "name", "nt")
    def test_windows_counts_all_unity_exe_conservatively(self):
        ps = '"Unity.exe","100","Console","1","500,000 K"\n"Unity.exe","101","Console","1","100,000 K"\n"Unity Hub.exe","102","Console","1","50,000 K"'
        self.assertEqual(unity_slots.count_running_editors(ps), 2)

    def test_counts_only_editors(self):
        if unity_slots.os.name == "nt":
            self.skipTest("posix ps format")
        ps = "\n".join([
            "/Applications/Unity/Hub/Editor/6000.3.1f1/Unity.app/Contents/MacOS/Unity -projectpath /w/a -useHub",
            "/Applications/Unity/Hub/Editor/6000.3.1f1/Unity.app/Contents/MacOS/Unity -projectPath /w/b",
            "/Applications/Unity Hub.app/Contents/MacOS/Unity Hub",
            "/Applications/Unity/Hub/Editor/6000.3.1f1/Unity.app/Contents/Helpers/UnityCrashHandler64 -projectpath x",
            "/usr/bin/python3 other.py",
        ])
        self.assertEqual(unity_slots.count_running_editors(ps), 2)

    def test_empty(self):
        self.assertEqual(unity_slots.count_running_editors(""), 0)

    @mock.patch.object(unity_slots.os, "name", "posix")
    def test_subprocess_uses_errors_replace_posix(self):
        fake = mock.Mock(stdout="/opt/unity/Editor/Unity -projectPath /tmp/game\n")
        with mock.patch.object(unity_slots.subprocess, "run", return_value=fake) as run:
            self.assertEqual(unity_slots.count_running_editors(), 1)
        self.assertEqual(run.call_args.kwargs.get("errors"), "replace")
        self.assertTrue(run.call_args.kwargs.get("text"))

    @mock.patch.object(unity_slots.os, "name", "nt")
    def test_subprocess_uses_errors_replace_windows(self):
        fake = mock.Mock(stdout='"Unity.exe","100","Console","1","500,000 K"\n')
        with mock.patch.object(unity_slots.subprocess, "run", return_value=fake) as run:
            self.assertEqual(unity_slots.count_running_editors(), 1)
        self.assertEqual(run.call_args.kwargs.get("errors"), "replace")
        self.assertTrue(run.call_args.kwargs.get("text"))


class Compute(unittest.TestCase):
    def test_free_slots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            (root / "docs" / "team").mkdir(parents=True)
            (root / "tools" / "team_config.json").write_text(json.dumps({"unity": UNITY}), encoding="utf-8")
            (root / "docs" / "team" / "machines.yaml").write_text(MACHINES, encoding="utf-8")
            res = unity_slots.compute(root, "mid", 1)
            self.assertEqual((res["slots_total"], res["running_editors"], res["slots_free"]), (2, 1, 1))
            res = unity_slots.compute(root, "mid", 5)
            self.assertEqual(res["slots_free"], 0)

    def test_main_missing_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(unity_slots.main(["--repo-root", tmp, "--label", "x"]), 2)


class Whoami(unittest.TestCase):
    def test_marker_path(self):
        p = whoami.marker_path({"XDG_STATE_HOME": "/s"}, nt=False)
        self.assertEqual(p, Path("/s/pig-game/machine-inventory.json"))
        p = whoami.marker_path({"LOCALAPPDATA": "C:/L"}, nt=True)
        self.assertEqual(p, Path("C:/L/pig-game/machine-inventory.json"))

    def test_machine_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "m.json"
            self.assertIsNone(whoami.machine_label(f))
            f.write_text('{"label": "o-mac"}', encoding="utf-8")
            self.assertEqual(whoami.machine_label(f), "o-mac")
            f.write_text("не json", encoding="utf-8")
            self.assertIsNone(whoami.machine_label(f))

    def test_vendor(self):
        self.assertEqual(whoami.detect_vendor({}, "OpenAI"), ("openai", "flag"))
        self.assertEqual(whoami.detect_vendor({"PIG_AGENT_VENDOR": "google"})[0], "google")
        self.assertEqual(whoami.detect_vendor({"CLAUDECODE": "1"})[0], "anthropic")
        self.assertEqual(whoami.detect_vendor({"CODEX_SANDBOX": "x"})[0], "openai")
        self.assertEqual(whoami.detect_vendor({})[0], "unknown")

    def test_resolve(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            (root / "tools" / "team_config.json").write_text(
                json.dumps({"participants": {"cl4uneck": "C"}}), encoding="utf-8")
            marker = root / "m.json"
            marker.write_text('{"label": "pc"}', encoding="utf-8")
            code, res = whoami.resolve(root, "cl4uneck", "anthropic", {}, marker)
            self.assertEqual(code, 0)
            self.assertEqual((res["letter"], res["machine"], res["vendor"]), ("C", "pc", "anthropic"))
            self.assertEqual(res["warnings"], [])
            code, res = whoami.resolve(root, "stranger", "anthropic", {}, marker)
            self.assertEqual(code, 2)
            self.assertTrue(res["warnings"])


if __name__ == "__main__":
    unittest.main()
