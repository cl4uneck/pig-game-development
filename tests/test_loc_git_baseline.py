"""M2 2.20.13: compare the checked-out corpus with a pinned Git commit."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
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
            timeout=60,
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
        self.check_update(LOCKED.replace("Пример", "Замена"), [("info", "legal_locked_changed")])
        projection = json.loads((self.repo / "projection.json").read_text(encoding="utf-8"))
        self.assertEqual([r["ru"] for r in projection["records"] if r["key"] == KEY], ["Замена"])

    def test_lock_removed(self):
        self.check_update(LOCKED.replace("legal-locked", ""), [("info", "legal_locked_changed")])

    def test_row_deleted(self):
        self.check_update("", [("info", "legal_locked_removed")])

    def test_table_deleted(self):
        self.check_update(None, [("info", "legal_locked_removed")])

    def test_placeholder_mismatch_still_fails(self):
        self.check_update(LOCKED.replace("Example", "Example {id}"), [
            ("info", "legal_locked_changed"), ("error", "placeholder_mismatch")])

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash") and shutil.which("jq"),
                         "requires the GitHub runner shell and jq")
    def test_pr_step_uses_base_tools_and_rejects_only_technical_defects(self):
        workflow = (ROOT / ".github/workflows/checks.yml").read_text(encoding="utf-8")
        step = workflow.split("      - name: Localization against the PR base\n", 1)[1].split("\n      - ", 1)[0]
        self.assertIn("BASE_SHA: ${{ github.event.pull_request.base.sha }}", step)
        script = textwrap.dedent(step.split("run: |\n", 1)[1])
        tools = self.repo / "tools/loc"
        tools.mkdir(parents=True)
        for name in ("check_strings.py", "import_strings.py"):
            shutil.copyfile(IMPORT.with_name(name), tools / name)
        self.git("add", "tools")
        base = self.commit("trusted importer")
        # A PR cannot make the comparison pass by replacing the importer or its report.
        (tools / "import_strings.py").write_text(
            "import sys, pathlib\n"
            """pathlib.Path(sys.argv[sys.argv.index('--report')+1]).write_text('{"status":"pass","findings":[]}')""",
            encoding="utf-8")
        self.git("add", "tools")
        self.commit("replace importer in PR")

        def run_step(ref=base):
            return subprocess.run(
                ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
                env=dict(self.env, RUNNER_TEMP=str(self.repo), BASE_SHA=ref),
                cwd=self.repo, capture_output=True, encoding="utf-8",
                timeout=60,
            )

        unchanged = run_step()
        self.assertEqual(unchanged.returncode, 0, unchanged.stdout + unchanged.stderr)
        self.assertNotEqual(run_step("0" * 40).returncode, 0)
        self.assertNotEqual(run_step("").returncode, 0)
        self.table.write_text(HEADER + LOCKED.replace("Example", "Changed"), encoding="utf-8")
        self.commit("edit legal text")
        for _ in range(2):
            changed = run_step()
            self.assertEqual(changed.returncode, 0, changed.stdout + changed.stderr)
            result = json.loads(changed.stdout)
            self.assertEqual(result["summary"]["warnings"], 0)
            self.assertEqual(result["summary"]["codes"]["legal_locked_changed"], 1)

        self.table.write_text(HEADER + LOCKED.replace("Пример", ""), encoding="utf-8")
        self.commit("break translation")
        broken = run_step()
        self.assertEqual(broken.returncode, 1, broken.stdout + broken.stderr)
        self.assertIn("missing_ru", broken.stdout)
        self.table.write_text(HEADER + LOCKED, encoding="utf-8")
        self.commit("restore protected row")
        restored = run_step()
        self.assertEqual(restored.returncode, 0, restored.stdout + restored.stderr)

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
