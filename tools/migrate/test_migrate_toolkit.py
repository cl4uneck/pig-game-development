"""Regression checks for citations after the research repository move."""
import json
import os
import re
import subprocess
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


class DodEvidenceTests(unittest.TestCase):
    """Resolve every historical evidence citation, rather than only its prefix."""

    def test_asset_red_evidence_exists(self):
        self.check_evidence("asset-3d.yaml", "asset.build")

    def test_animation_red_evidence_exists(self):
        self.check_evidence("animation.yaml", "anim.check")

    def test_deathclip_red_evidence_exists(self):
        self.check_evidence("animation.yaml", "anim.deathclip_lint")

    def check_evidence(self, filename, check_id):
        repo = Path(__file__).resolve().parents[2]
        common = subprocess.check_output(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=repo, text=True,
        ).strip()
        base = Path(os.environ.get("PIG_BASE_PATH") or
                    Path(common).parent.parent / "pig-game-base")
        if not base.is_dir():
            self.skipTest("Set PIG_BASE_PATH to validate historical evidence in pig-game-base")
        definition = json.loads((repo / "tools/dod" / filename).read_text())
        check = next(item for item in definition["checks"] if item["id"] == check_id)
        citations = re.findall(r"pig-game-base/([^\s(),;]+)", check["red_test"])
        self.assertTrue(citations, f"{check_id}: no historical evidence citation")
        for citation in citations:
            with self.subTest(check=check_id, citation=citation):
                self.assertTrue((base / citation).is_file(), f"Missing evidence: {citation}")


if __name__ == "__main__":
    unittest.main()
