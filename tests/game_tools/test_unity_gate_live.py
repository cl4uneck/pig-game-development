"""Red runs of the real Unity gate on a temporary copy of game/ (opt-in: PIG_UNITY_GATE_LIVE=1).

    PIG_UNITY_GATE_LIVE=1 python3 -B -m unittest tests.game_tools.test_unity_gate_live -v

Each case exports the committed game/ and sim/Sim.Core (git archive HEAD) into a temporary folder, copies one
fixture from tests/game_tools/fixtures/unity_gate/<case>/ over it and runs tools/checks/unity_gate.py on that copy.
game/ in the worktree is never touched. Needs the Unity CLI, editor 6000.3.30f1 and a free Unity slot; each case
pays a cold import (~40 s, docs/team/unity-cold-import.md). Reports go to
Reports/runs/<HEAD sha>/unity-red/<case>/ so they can be attached to a PR.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tools" / "checks" / "unity_gate.py"
FIXTURES = ROOT / "tests" / "game_tools" / "fixtures" / "unity_gate"
LIVE = os.environ.get("PIG_UNITY_GATE_LIVE") == "1"


def head() -> str:
    return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True,
                          check=True).stdout.strip()


def export_project(target: Path) -> Path:
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", "--format=tar", "HEAD", "game", "sim/Sim.Core"],
                             capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(target, filter="data")
    return target / "game"


@unittest.skipUnless(LIVE, "live Unity gate runs are opt-in: PIG_UNITY_GATE_LIVE=1")
class LiveRedGateTest(unittest.TestCase):
    def run_case(self, case: str, steps: str) -> tuple[int, dict, str]:
        report_dir = ROOT / "Reports" / "runs" / head() / "unity-red" / case
        shutil.rmtree(report_dir, ignore_errors=True)
        with tempfile.TemporaryDirectory(prefix=f"unity-gate-{case}-") as tmp:
            copy = Path(tmp).resolve()
            project = export_project(copy)
            shutil.copytree(FIXTURES / case, project, dirs_exist_ok=True)
            proc = subprocess.run([sys.executable, "-B", str(GATE), "--repo", str(copy), "--project", str(project),
                                   "--steps", steps, "--report-dir", str(report_dir)],
                                  capture_output=True, text=True, timeout=3600)
        record = json.loads((report_dir / "gate.json").read_text(encoding="utf-8"))
        return proc.returncode, record, proc.stdout + proc.stderr

    def test_red_cs0618_fails_recompile_strict(self):
        code, record, output = self.run_case("cs0618", "recompile,editmode")
        self.assertEqual((code, record["status"]), (1, "fail"), output)
        recompile, editmode = record["steps"]
        self.assertEqual(recompile["status"], "fail", output)
        self.assertIn("CS0618", json.dumps(recompile), output)
        self.assertEqual(editmode["status"], "not-run")
        # The red exit leaves the report log redacted too (second review of PR #770).
        log = Path(record["report_dir"]) / "Editor.log"
        if log.is_file():
            leaked = re.findall(r"-(?:accessToken|hubSessionId)\s+(?!<redacted by unity-gate>)\S+",
                                log.read_text(encoding="utf-8", errors="replace"))
            self.assertEqual(leaked, [], "Hub token left in the red Editor.log")

    def test_red_failing_editmode_test(self):
        code, record, output = self.run_case("failing_editmode", "recompile,editmode")
        self.assertEqual((code, record["status"]), (1, "fail"), output)
        recompile, editmode = record["steps"]
        self.assertEqual(recompile["status"], "pass", output)
        self.assertEqual(editmode["status"], "fail", output)
        failed = [t["name"] for t in editmode["tests"]["failed_tests"]]
        self.assertIn("Pig.GateFixtures.EditMode.GateRedFixture.FailsOnPurpose", failed)
        self.assertNotIn("Pig.GateFixtures.EditMode.GateRedFixture.PassesAlongside", failed)


if __name__ == "__main__":
    unittest.main()
