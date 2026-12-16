"""M2 2.20.13: compare the checked-out corpus with a pinned Git commit."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
IMPORT = ROOT / "tools/loc/import_strings.py"
HEADER = "key,context,max_chars,en,ru,origin_en,origin_ru,status,notes\n"
KEY = "legal.test.notice"
LOCKED = f"{KEY},Test,80,Example,Пример,human,human,draft,legal-locked\n"


class GitBaselineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                        GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid")
        self.git("init", "-q")
        loc = self.repo / "content/loc"
        loc.mkdir(parents=True)
        for name in ("actions.json", "glossary.csv", "electric_fence.cutscene.json", "death.csv"):
            shutil.copyfile(ROOT / "content/loc" / name, loc / name)
        clip = Path("content/deathclips/electric_fence.none.json")
        (self.repo / clip.parent).mkdir()
        shutil.copyfile(ROOT / clip, self.repo / clip)
        self.table = loc / "legal.csv"
        self.table.write_text(HEADER + LOCKED, encoding="utf-8")
        self.base = self.commit("base")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, env=self.env,
                                       encoding="utf-8").strip()

    def commit(self, message):
        self.git("add", "content")
        self.git("commit", "-qm", message, "--allow-empty")
        return self.git("rev-parse", "HEAD")

    def check_import(self, expected, ref=None):
        self.assertNotEqual(self.base, self.commit("head"))
        run = subprocess.run(
            [sys.executable, "-X", "utf8", IMPORT, "--baseline-ref", self.base if ref is None else ref,
             "--out", "projection.json", "--report", "report.json"],
            cwd=self.repo, env=self.env, capture_output=True, encoding="utf-8",
        )
        self.assertEqual(expected, run.returncode, run.stdout + run.stderr)
        self.assertEqual((self.repo / "projection.json").exists(), expected == 0)
        report = json.loads((self.repo / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "pass" if expected == 0 else "fail")
        return report["findings"]

    def check_update(self, row, expected):
        if row is None:
            self.table.unlink()
        else:
            self.table.write_text(HEADER + row, encoding="utf-8")
        code = 1 if any(severity == "error" for severity, _ in expected) else 0
        findings = self.check_import(code)
        self.assertEqual([(f["severity"], f["code"]) for f in findings if f["key"] == KEY], expected)

    def test_unchanged(self):
        self.check_update(LOCKED, [])

    def test_text_changed(self):
        self.check_update(LOCKED.replace("Пример", "Замена"), [("error", "legal_locked_changed")])

    def test_lock_removed(self):
        self.check_update(LOCKED.replace("legal-locked", ""), [("error", "legal_locked_changed")])

    def test_row_deleted(self):
        self.check_update("", [("error", "legal_locked_removed")])

    def test_table_deleted(self):
        self.check_update(None, [("error", "legal_locked_removed")])

    def test_claim_still_requires_human_approval(self):
        row = LOCKED.replace("Example", "Changed").replace("legal-locked", "legal-locked legal-approved:O")
        self.check_update(row, [("warning", "legal_approval_claimed")])

    def check_unavailable(self, ref, detail):
        findings = self.check_import(1, ref)
        errors = [item for item in findings if item["severity"] == "error"]
        self.assertEqual([item["code"] for item in errors], ["no_baseline"])
        self.assertIn(ref, errors[0]["message"])
        self.assertIn(detail, errors[0]["message"])

    def test_missing_commit(self):
        self.check_unavailable("0" * len(self.base), "rev-parse")

    def test_empty_ref(self):
        self.check_unavailable("", "rev-parse")

    def test_missing_baseline_directory(self):
        self.git("rm", "-qr", "--cached", "content/loc")
        self.git("commit", "-qm", "no tables")
        self.check_unavailable(self.git("rev-parse", "HEAD"), "ls-tree")

    def test_unreadable_blob(self):
        # Build an incomplete tree without touching any real Git object.
        missing = "a" * len(self.base)
        self.git("update-index", "--info-only", "--cacheinfo", f"100644,{missing},content/loc/legal.csv")
        tree = self.git("write-tree", "--missing-ok")
        ref = self.git("commit-tree", tree, "-p", self.base, "-m", "missing blob")
        self.check_unavailable(ref, "show")

    def test_invalid_utf8(self):
        self.table.write_bytes(b"\xff")
        ref = self.commit("bad encoding")
        self.table.write_text(HEADER + LOCKED, encoding="utf-8")
        self.check_unavailable(ref, "legal.csv")

    def test_malformed_csv(self):
        self.table.write_text(HEADER + '"unfinished', encoding="utf-8")
        ref = self.commit("bad CSV")
        self.table.write_text(HEADER + LOCKED, encoding="utf-8")
        self.check_unavailable(ref, "legal.csv")
