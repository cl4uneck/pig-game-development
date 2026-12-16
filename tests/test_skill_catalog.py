"""Keep the project skill files, role matrix and session logger in sync."""
import json
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT / "tools"), *sys.path]), patch.object(sys, "dont_write_bytecode", True):
    import log_session


class TestSkillCatalog(unittest.TestCase):
    def test_skill_files_match_registry(self):
        files = {p.parent.name: p for p in (ROOT / ".agents/skills").glob("*/SKILL.md")}
        self.assertTrue(files)
        text = (ROOT / "skills.md").read_text(encoding="utf-8")
        section = text.split("## 1.", 1)[1].split("## 2.", 1)[0]
        rows = [line for line in section.splitlines() if line.startswith("| `")]
        names = [line.split("`", 2)[1] for line in rows]
        self.assertCountEqual(names, list(files), "Missing, duplicate or unregistered skill")
        for name, row in zip(names, rows):
            with self.subTest(skill=name):
                path = files[name]
                target = path.relative_to(ROOT).as_posix()
                self.assertEqual(row.split("|")[2].strip(), "`home`")
                last_cell = row.rstrip(" |").rsplit("|", 1)[-1].strip()
                self.assertRegex(last_cell, rf"^(?:`{re.escape(target)}`|\[[^]]+\]\({re.escape(target)}\))$")
                lines = path.read_text(encoding="utf-8-sig").splitlines()
                self.assertEqual(lines[:1], ["---"])
                self.assertIn("---", lines[1:], "Missing closing front matter delimiter")
                header = lines[1:lines.index("---", 1)]
                declared = [s[5:].strip() for s in header if s.startswith("name:")]
                self.assertEqual(len(declared), 1)
                self.assertIn(declared[0], (name, f'"{name}"', f"'{name}'"))

    def test_project_names_are_recognized_by_session_logger(self):
        skills = {p.parent.name for p in (ROOT / ".agents/skills").glob("*/SKILL.md")}
        matrix = json.loads((ROOT / "tools/model_matrix.json").read_text(encoding="utf-8"))
        roles = set(matrix["role_tiers"])
        self.assertTrue({"tool-engineer", "tech-writer"} <= roles)
        role_doc = (ROOT / "subagents.md").read_text(encoding="utf-8")
        role_rows = re.findall(r"^\|\s*\*\*`([^`]+)`\*\*", role_doc, re.MULTILINE)
        self.assertCountEqual(role_rows, list(roles))
        catalog = log_session.parse_home_catalog(ROOT)
        for category, expected in (("skill", skills), ("subagent", roles)):
            with self.subTest(category=category):
                self.assertEqual(catalog[category], expected)
                actual = log_session.classify_items(sorted(expected), category, catalog)
                self.assertEqual(actual, [{"name": n, "origin": "home"} for n in sorted(expected)])

    def test_logger_keeps_external_and_historical_origins(self):
        task = {
            "skills_used": ["personal-example", {"name": "machine-inventory", "origin": "external"}],
            "subagents_used": ["implementation", {"name": "pr-reviewer", "origin": "external"}],
            "tools_used": ["tools/log_session.py"],
        }
        data = log_session.validate_and_enrich_session({"tasks": [task]}, ROOT)
        recorded = data["tasks"][0]
        self.assertEqual(recorded["skills_used"], [
            {"name": "personal-example", "origin": "external"},
            {"name": "machine-inventory", "origin": "external"},
        ])
        self.assertEqual(recorded["subagents_used"], [
            {"name": "implementation", "origin": "external"},
            {"name": "pr-reviewer", "origin": "external"},
        ])
        self.assertEqual(recorded["tools_used"], [{"name": "tools/log_session.py", "origin": "home"}])
