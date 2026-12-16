"""TEAM-01: совместимость со старым форматом (lead_* в логах, буква `L`, флаги --lead-*)."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import log_session  # noqa: E402
import swarm_lib as lib  # noqa: E402
import swarm_seed as ss  # noqa: E402
from test_swarm_queue import L, S, CFG, issue, run, snap  # noqa: E402


class TestLogCompat(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def init(self, *flags, sid="s1"):
        rc = log_session.main(["--root", str(self.tmp), "init", "--contributor", "cl4uneck", "--milestone", "M0",
                               "--branch", "b", "--session-id", sid, *flags])
        return rc, self.tmp / "logs" / "sessions" / f"{sid}.json"

    def test_new_flags_write_new_keys(self):
        rc, path = self.init("--orchestrator-model", "m", "--orchestrator-effort", "medium")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(rc, 0)
        self.assertEqual((data["orchestrator_model"], data["orchestrator_effort"]), ("m", "medium"))
        self.assertNotIn("lead_model", data)
        self.assertNotIn("lead_effort", data)

    def test_old_flags_still_work_and_write_new_keys(self):
        rc, path = self.init("--lead-model", "old-m", "--lead-effort", "low")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(rc, 0)
        self.assertEqual((data["orchestrator_model"], data["orchestrator_effort"]), ("old-m", "low"))
        self.assertNotIn("lead_model", data)

    def test_model_required(self):
        rc, _ = self.init()
        self.assertNotEqual(rc, 0)

    def test_old_log_with_old_keys_is_read(self):
        rc, path = self.init("--orchestrator-model", "m")
        data = json.loads(path.read_text(encoding="utf-8"))
        data.pop("orchestrator_model"), data.pop("orchestrator_effort")
        data["lead_model"], data["lead_effort"] = "old-m", "high"
        path.write_text(json.dumps(data), encoding="utf-8")
        rc = log_session.main(["--root", str(self.tmp), "add-task", "--session", str(path), "--task-id", "T1",
                               "--title", "t", "--role", "tool-engineer", "--model", "anthropic/claude-sonnet-5-5",
                               "--effort", "medium", "--active-sec", "1"])
        self.assertEqual(rc, 0)
        out = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((out["orchestrator_model"], out["orchestrator_effort"]), ("old-m", "high"))
        self.assertNotIn("lead_model", out)
        self.assertNotIn("lead_effort", out)


class TestLetterAlias(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(lib.normalize_letter("L"), "O")
        self.assertEqual(lib.normalize_letter("O"), "O")
        self.assertEqual(lib.normalize_letter("S"), "S")
        self.assertIsNone(lib.normalize_letter(None))
        self.assertEqual(lib.normalize_letter("L", {"letter_aliases": {}}), "L")

    def test_config(self):
        self.assertEqual(CFG["participants"]["o-e-lytvynskyi"], "O")
        self.assertEqual(CFG["letter_aliases"], {"L": "O"})

    def test_old_label_for_L_is_for_O(self):
        s = snap([issue(1, "A1", labels=["for:S"]), issue(2, "A2", labels=["for:L"]), issue(3, "A3")])
        _, res = run(["next", "--handle", L], s)
        self.assertEqual([c["issue"] for c in res["candidates"]], [2, 3])
        _, res = run(["next", "--handle", S], s)
        self.assertEqual([c["issue"] for c in res["candidates"]], [1, 3])

    def test_old_marker_for_L_and_letter_arg(self):
        row = issue(1, "H-A1", status="", labels=["needs-human", "type:human"])
        row["body"] = lib.render_marker("human", {"id": "H-A1", "for": "L", "blocks": [], "kind": "auth"})
        s = snap([row])
        res = run(["humans", "--letter", "L"], s)[1]
        self.assertEqual(res["letter"], "O")
        self.assertEqual(sorted(res["groups"]), ["O"])
        self.assertNotIn("L", res["groups"])

    def test_seed_accepts_L_writes_O(self):
        o = ss.normalize([{"id": "A1", "for": "L"}])[0]
        self.assertEqual(o["for"], "O")


if __name__ == "__main__":
    unittest.main()
