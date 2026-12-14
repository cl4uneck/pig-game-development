"""Regression checks for citations after the research repository move."""
import json
from pathlib import Path
import tempfile
import unittest

import migrate_toolkit as migrate


class CitationTests(unittest.TestCase):
    def setUp(self):
        self.pm = json.loads(Path(migrate.HERE, "path-map.json").read_text())
        self.prefix = "pig-game-base/research/architecture/2026-12-09-autonomy-readiness/"

    def test_evidence_rewrite_uses_current_location_and_is_idempotent(self):
        original = "Evidence: toolkit/evidence/models/summary.json"
        expected = "Evidence: " + self.prefix + "toolkit/evidence/models/summary.json"
        rewritten, changes = migrate.rewrite_text(original, {}, {}, self.pm)
        self.assertEqual(rewritten, expected)
        self.assertTrue(changes)
        self.assertEqual(migrate.rewrite_text(rewritten, {}, {}, self.pm), (expected, []))

    def test_rewrite_preserves_configured_citation(self):
        self.pm["citation_prefix"] = "research: "
        text = "research: toolkit/evidence/report.json"
        self.assertEqual(migrate.rewrite_text(text, {}, {}, self.pm), (text, []))

    def test_check_uses_configured_prefix(self):
        self.pm["citation_prefix"] = "research: "
        with tempfile.TemporaryDirectory() as target:
            Path(target, "README.md").write_text("research: toolkit/evidence/report.json\n")
            self.assertEqual(migrate.check_target(target, self.pm)["misses"], [])

    def test_check_allows_current_citation_but_rejects_bare_toolkit_path(self):
        with tempfile.TemporaryDirectory() as target:
            path = Path(target, "README.md")
            path.write_text(self.prefix + "toolkit/evidence/models/summary.json\n")
            self.assertEqual(migrate.check_target(target, self.pm)["misses"], [])
            path.write_text("toolkit/evidence/models/summary.json\n")
            misses = migrate.check_target(target, self.pm)["misses"]
            self.assertEqual(len(misses), 1)
            self.assertEqual(misses[0]["why"], "toolkit path in a shipped file")


if __name__ == "__main__":
    unittest.main()
