"""Offline checks for the dashboard manifest and its roadmap sources."""

import importlib.util
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "docs/flow/dashboard-widgets.json"
ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# Offline expected GitHub labels for this manifest; update when repository labels change.
KNOWN_LABELS = {"M0", "M1a", "M1b", "M2", "M3", "M4", "M5", "M6",
                "duplicate", "invalid", "wontfix", "bug"}


class DashboardWidgetsTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(MANIFEST.is_file())
        raw = MANIFEST.read_bytes()
        self.assertLessEqual(len(raw), 64 * 1024)
        self.doc = json.loads(raw.decode("utf-8"))

    def keys(self, value, allowed):
        self.assertIsInstance(value, dict)
        self.assertFalse(set(value) - set(allowed))

    def text(self, value, limit):
        self.assertIsInstance(value, str)
        self.assertTrue(value.strip())
        self.assertLessEqual(len(value.encode("utf-16-le")) // 2, limit)
        self.assertIsNone(CONTROL.search(value))

    def ident(self, value):
        self.assertIsInstance(value, str)
        self.assertIsNotNone(ID.fullmatch(value))

    def labels(self, value, minimum, maximum):
        self.assertIsInstance(value, list)
        self.assertTrue(minimum <= len(value) <= maximum)
        for label in value:
            self.text(label, 40)
            self.assertIn(label.casefold(), {x.casefold() for x in KNOWN_LABELS})

    def test_contract(self):
        self.keys(self.doc, {"version", "widgets"})
        self.assertIs(type(self.doc["version"]), int)
        self.assertEqual(self.doc["version"], 1)
        widgets = self.doc["widgets"]
        self.assertIsInstance(widgets, list)
        self.assertTrue(1 <= len(widgets) <= 6)
        seen = set()
        for w in widgets:
            self.assertIsInstance(w, dict)
            self.ident(w["id"])
            self.assertNotIn(w["id"], seen)
            seen.add(w["id"])
            self.text(w["title"], 80)
            if w["kind"] == "roadmap-progress":
                # This project uses the server defaults for all other roadmap options.
                self.keys(w, {"id", "kind", "title", "commitWindowDays"})
                if "commitWindowDays" in w:
                    self.assertIs(type(w["commitWindowDays"]), int)
                    self.assertTrue(7 <= w["commitWindowDays"] <= 14)
            else:
                self.assertEqual(w["kind"], "milestones")
                self.keys(w, {"id", "kind", "title", "milestones", "active", "exclude", "techDebt", "failedRuns", "executors"})
                milestones = w["milestones"]
                self.assertIsInstance(milestones, list)
                self.assertTrue(1 <= len(milestones) <= 20)
                ids = set()
                for m in milestones:
                    self.keys(m, {"id", "title", "label", "gateIssue"})
                    self.ident(m["id"])
                    self.assertNotIn(m["id"], ids)
                    ids.add(m["id"])
                    self.text(m["title"], 80)
                    self.labels([m["label"]], 1, 1)
                    self.assertEqual(m["label"].lower(), m["id"].lower())
                    self.assertIn("gateIssue", m)
                    gate = m["gateIssue"]
                    self.assertTrue(gate is None or (type(gate) is int and 0 < gate <= 2**53 - 1))
                active = w["active"]
                self.keys(active, {"rule", "milestone"})
                self.assertIn(active["rule"], {"fixed", "first-open-gate", "first-with-remaining"})
                if active["rule"] == "fixed":
                    self.assertIn(active.get("milestone"), ids)
                else:
                    self.assertEqual(set(active), {"rule"})
                if "exclude" in w:
                    ex = w["exclude"]
                    self.keys(ex, {"labels", "closedAsNotPlanned"})
                    self.labels(ex.get("labels", []), 0, 20)
                    if "closedAsNotPlanned" in ex:
                        self.assertIs(type(ex["closedAsNotPlanned"]), bool)
                if "techDebt" in w:
                    self.keys(w["techDebt"], {"labels"})
                    self.labels(w["techDebt"]["labels"], 1, 20)
                if "failedRuns" in w:
                    self.keys(w["failedRuns"], {"sources"})
                    sources = w["failedRuns"]["sources"]
                    self.assertIsInstance(sources, list)
                    self.assertTrue(1 <= len(sources) <= 2)
                    self.assertEqual(len(sources), len(set(sources)))
                    self.assertTrue(set(sources) <= {"flow-runs", "coordinator-rework"})
                if "executors" in w:
                    self.assertIs(type(w["executors"]), bool)

    def test_roadmap_matches_sources(self):
        spec = importlib.util.spec_from_file_location("stats_roadmap", ROOT / "tools/stats_roadmap.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        widgets = [w for w in self.doc["widgets"] if w["kind"] == "milestones"]
        self.assertEqual(len(widgets), 1)
        milestones = widgets[0]["milestones"]
        self.assertEqual([(m["id"], m["title"]) for m in milestones],
                         [(key, value[0]) for key, value in module.STAGES.items()])
        gates = json.loads((ROOT / "logs/milestone-gates.json").read_text(encoding="utf-8"))["gates"]
        self.assertEqual(set(gates), {key for key, (_, gate) in module.STAGES.items() if gate is not None})
        for m in milestones:
            self.assertEqual(m["gateIssue"], gates.get(m["id"], {}).get("issue"))
            self.assertEqual(m["gateIssue"], module.STAGES[m["id"]][1])


if __name__ == "__main__":
    unittest.main()
