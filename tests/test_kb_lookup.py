import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import kb_lookup  # noqa: E402


class KbLookupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "README.md").write_text("# kb\n", encoding="utf-8")
        (self.root / "decisions" / "adr").mkdir(parents=True)
        (self.root / "decisions" / "adr" / "ADR-007.md").write_text("# ADR-007\nСтатус: принято\n", encoding="utf-8")
        (self.root / "production" / "roadmap").mkdir(parents=True)
        (self.root / "production" / "roadmap" / "README.md").write_text("# Роадмапа\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_index_sees_new_layout(self):
        sections = {s["section"]: s for s in kb_lookup.list_sections(self.root)}
        self.assertIn("decisions/adr/ADR-007.md", sections["decisions"]["files"])
        self.assertIn("production/roadmap/README.md", sections["production"]["files"])

    def test_search_adr_in_decisions(self):
        hits = kb_lookup.search_kb(self.root, "ADR-007", section="decisions")
        self.assertTrue(hits)
        self.assertTrue(all(h["file"].startswith("decisions/") for h in hits))

    def test_resolve_explicit_path(self):
        self.assertEqual(kb_lookup.resolve_kb_path(str(self.root)), self.root.resolve())


if __name__ == "__main__":
    unittest.main()
