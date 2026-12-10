"""Tests for .github/scripts/main_audit.py (marker swarm:merge) and the workflow."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / ".github/scripts/main_audit.py"


class MainAuditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.fake = self.tmp / "gh"
        self.fake.mkdir()
        self.env = dict(os.environ, GH_FAKE_DIR=str(self.fake), GH_REPO="o/r",
                        PIG_AUDIT_RETRY_DELAY="0", PIG_AUDIT_PULLS_ATTEMPTS="1")
        self.script = SCRIPT

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, key, data):
        (self.fake / f"{key}.json").write_text(json.dumps(data))

    def calls(self, key):
        log = self.fake / "calls.jsonl"
        rows = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        return [r for r in rows if r["key"] == key]

    SHA, HEAD = "3" * 40, "9" * 40

    @classmethod
    def merged(cls, sha=None, number=1, labels=(), author="alice-agent"):
        return [{"number": number, "merged_at": "2026-12-10T10:00:00Z",
                 "merge_commit_sha": sha or cls.SHA, "base": {"ref": "main"},
                 "labels": [{"name": n} for n in labels], "user": {"login": author},
                 "head": {"sha": cls.HEAD}}]

    @classmethod
    def approval(cls, login="cl4uneck", commit=None, state="APPROVED"):
        return {"user": {"login": login}, "state": state, "commit_id": commit or cls.HEAD}

    def audit(self, pulls, comments, reviews=None, event_extra=None):
        event = {"before": "1" * 40, "after": "3" * 40, "forced": False,
                 "pusher": {"name": "alice"}, "commits": [], "head_commit": {"id": "3" * 40}}
        event.update(event_extra or {})
        (self.tmp / "event.json").write_text(json.dumps(event))
        self.put("compare", {"total_commits": 1, "commits": [{"sha": "3" * 40}]})
        self.put("commit-pulls", pulls)
        self.put("audit-comments", [comments])
        self.put("audit-reviews", [[self.approval()] if reviews is None else reviews])
        if not (self.fake / "audit-files.json").exists():
            self.put("audit-files", [[{"filename": "README.md"}]])
        return subprocess.run([sys.executable, str(self.script), str(self.tmp / "event.json")],
                              env=self.env, capture_output=True, text=True, encoding="utf-8")

    def marker(self, pr=1, sha=None, user="o-e-lytvynskyi", created="2026-12-10T10:00:05Z"):
        return {"body": f'<!-- swarm:merge {json.dumps({"pr": pr, "sha": sha or self.SHA})} -->',
                "user": {"login": user}, "created_at": created}

    def issue_text(self):
        return " ".join(self.calls("issue-create")[0]["args"])

    def test_clean_push(self):
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls("issue-create"), [])

    def test_direct_commit_opens_issue_with_labels(self):
        out = self.audit([], [])
        self.assertEqual(out.returncode, 1, out.stderr)
        args = self.calls("issue-create")[0]["args"]
        self.assertIn("guard-change", args)
        self.assertIn("prio:1", args)

    def test_merge_without_marker_opens_issue(self):
        out = self.audit(self.merged(), [{"body": "LGTM"}, self.marker(pr=99)])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("swarm:merge", self.issue_text())

    def test_marker_from_non_participant_or_before_merge_flags(self):
        out = self.audit(self.merged(), [self.marker(user="stranger")])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("не участник", self.issue_text())
        self.tearDown()
        self.setUp()
        out = self.audit(self.merged(), [self.marker(created="2026-12-10T09:59:59Z")])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("раньше слияния", self.issue_text())

    def test_marker_sha_mismatch_flags(self):
        out = self.audit(self.merged(), [self.marker(sha="f" * 40)])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("merge_commit_sha", self.issue_text())

    def test_forged_marker_without_head_approval_flags(self):
        for reviews in ([], [self.approval(commit="8" * 40)],  # approval on another head
                        [self.approval(login="alice-agent")],  # the author approves himself
                        [self.approval(login="stranger")],  # not a participant
                        [self.approval(state="COMMENTED")], [self.approval(state="DISMISSED")]):
            with self.subTest(reviews=reviews):
                self.tearDown()
                self.setUp()
                out = self.audit(self.merged(), [self.marker()], reviews=reviews)
                self.assertEqual(out.returncode, 1, out.stderr)
                self.assertIn("нет одобрения APPROVED", self.issue_text())

    def test_history_import_merge_commits_pass(self):
        pulls = self.merged(sha="4" * 40, labels=["history-import"])
        out = self.audit(pulls, [self.marker(sha="4" * 40)])
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_issue_creation_failure_is_loud_and_nonzero(self):
        (self.fake / "issue-create.error").write_text("HTTP 403")
        (self.fake / "issue-create-nolabels.error").write_text("HTTP 403")
        out = self.audit([], [])
        self.assertEqual(out.returncode, 2)
        self.assertIn("создание issue", out.stderr)
        self.assertIn("HTTP 403", out.stderr)

    def test_issue_falls_back_to_no_labels(self):
        (self.fake / "issue-create.error").write_text("label guard-change not found")
        out = self.audit([], [])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(len(self.calls("issue-create-nolabels")), 1)

    def test_api_error_exits_nonzero_with_message(self):
        (self.fake / "audit-reviews.error").write_text("HTTP 500")
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 2)
        self.assertIn("main-audit: ошибка", out.stderr)

    def files(self, *names):
        self.put("audit-files", [[{"filename": n} for n in names]])

    def test_guard_path_pr_with_one_approval_flags(self):
        self.files(".claude/settings.json", "docs/x.md")
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("2", self.issue_text())

    def test_guard_path_pr_with_two_approvals_passes(self):
        self.files("tools/merge.py")
        reviews = [self.approval("cl4uneck"), self.approval("o-e-lytvynskyi")]
        out = self.audit(self.merged(), [self.marker(user="o-e-lytvynskyi")], reviews)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_same_participant_twice_counts_once(self):
        self.files("AGENTS.md")
        out = self.audit(self.merged(), [self.marker()],
                         [self.approval("cl4uneck"), self.approval("cl4uneck")])
        self.assertEqual(out.returncode, 1, out.stderr)

    def test_author_approval_does_not_count_for_guard(self):
        self.files(".githooks/pre-push")
        out = self.audit(self.merged(author="cl4uneck"), [self.marker()],
                         [self.approval("cl4uneck"), self.approval("o-e-lytvynskyi")])
        self.assertEqual(out.returncode, 1, out.stderr)

    def test_non_guard_pr_needs_one_approval(self):
        self.files("decisions/README.md", ".github/ISSUE_TEMPLATE/task.yml")
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_renamed_away_from_guard_path_counts(self):
        self.put("audit-files", [[{"filename": "old/x.md", "previous_filename": ".claude/hooks/guard.sh"}]])
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 1, out.stderr)

    def test_case_variant_of_guard_path_counts(self):
        self.files("TOOLS/MERGE.PY")
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 1, out.stderr)

    def test_truncated_file_list_counts_as_guard(self):
        self.put("audit-files", [[{"filename": f"f{i}.md"} for i in range(3000)]])
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 1, out.stderr)

    def test_guard_constants_equal_policy_file(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("main_audit", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        policy = json.loads((REPO / "tools/merge_policy.json").read_text(encoding="utf-8"))
        self.assertEqual(list(mod.GUARD_EXCLUDE), policy["guard_exclude"])
        for name, repo in policy["repos"].items():
            with self.subTest(repo=name):
                self.assertEqual(list(mod.GUARD_PATHS), repo["guard_paths"])

    def test_docs_say_how_to_rerun_and_what_audit_proves(self):
        text = SCRIPT.read_text(encoding="utf-8")
        yml = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        for blob in (text, yml):
            self.assertIn("gh run rerun", blob)
            self.assertIn("NOT prove", blob)

    def test_workflow_uses_trusted_scripts_and_no_merge_py(self):
        text = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        self.assertIn("github.event.before", text)
        self.assertIn("swarm:merge", text)
        self.assertNotIn("tools/merge.py", text)

    def test_workflow_first_push_falls_back_to_pushed_scripts(self):
        text = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        self.assertIn("-f .github/scripts/main_audit.py", text)  # probe of the trusted commit
        self.assertIn("steps.probe.outputs.present != 'true'", text)
        self.assertIn("path: pushed", text)
        self.assertIn("steps.probe.outputs.present == 'true' && '.' || 'pushed'", text)
        self.assertIn("::warning::", text)  # the fallback is written to the log
        self.assertIn("docs/team", text)  # humans.txt travels with the scripts
        self.assertNotIn("tools/lib", text)  # main_audit.py is self-contained
        flat = " ".join(line.lstrip("# ") for line in text.splitlines())
        self.assertIn("NO server-side protection", flat)  # truth about CODEOWNERS
        self.assertNotIn("(CODEOWNERS)", text)

    # --- docs/team/audit-exceptions.txt -------------------------------------------------
    def tree(self, exceptions=None, name="root"):
        """A copy of the script with its own docs/team: the script reads exceptions beside itself."""
        root = self.tmp / name
        (root / ".github/scripts").mkdir(parents=True)
        (root / "docs/team").mkdir(parents=True)
        shutil.copy(SCRIPT, root / ".github/scripts/main_audit.py")
        shutil.copy(REPO / "docs/team/humans.txt", root / "docs/team/humans.txt")
        if exceptions is not None:
            (root / "docs/team/audit-exceptions.txt").write_text(exceptions, encoding="utf-8")
        self.script = root / ".github/scripts/main_audit.py"

    def test_exception_from_trusted_tree_passes_and_is_reported(self):
        self.tree("# разовое\no/r#1  # указание участника\n")
        out = self.audit(self.merged(), [])  # no marker, no approval
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls("issue-create"), [])
        self.assertIn("ИСКЛЮЧЕНИЕ аудита", out.stderr)
        self.assertIn("ИСКЛЮЧЕНИЕ аудита", json.loads(out.stdout)["notes"][0])

    def test_exception_is_per_pr_number(self):
        self.tree("o/r#2\n")
        out = self.audit(self.merged(number=1), [])
        self.assertEqual(out.returncode, 1, out.stderr)

    def test_exception_only_in_pushed_commit_does_not_count(self):
        # The trusted tree (ROOT) has no entry; the pushed commit would add it. The audit
        # never looks at the pushed commit in the normal mode, so the PR is not exempt.
        self.tree(None)
        pushed = self.tmp / "pushed"
        (pushed / "docs/team").mkdir(parents=True)
        (pushed / "docs/team/audit-exceptions.txt").write_text("o/r#1\n", encoding="utf-8")
        out = self.audit(self.merged(), [])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertNotIn("ИСКЛЮЧЕНИЕ", out.stderr)

    def test_first_push_reads_exceptions_of_pushed_commit(self):
        # In the first-push fallback the workflow runs the script from the `pushed` checkout,
        # so ROOT is the pushed commit and its list counts.
        self.tree("o/r#1\n", name="pushed")
        out = self.audit(self.merged(), [])
        self.assertEqual(out.returncode, 0, out.stderr)
        text = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        self.assertIn("path: pushed", text)
        self.assertIn("steps.probe.outputs.present == 'true' && '.' || 'pushed'", text)

    def test_other_repository_entry_does_not_match(self):
        self.tree("other/repo#1\nO/R-x#1\n")
        out = self.audit(self.merged(), [])
        self.assertEqual(out.returncode, 1, out.stderr)

    def test_repository_name_is_case_insensitive(self):
        self.tree("O/R#1\n")
        out = self.audit(self.merged(), [])
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_missing_file_is_empty_list(self):
        self.tree(None)
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_broken_line_is_an_audit_error(self):
        for bad in ("o/r#1x\n", "o/r 1\n", "#1\n o/r#\n", "o/r#1 comment\n", "o/r#1#2\n", "o/r #1\n"):
            with self.subTest(bad=bad):
                self.tree(bad, name="bad" + str(abs(hash(bad))))
                out = self.audit(self.merged(), [self.marker()])
                self.assertEqual(out.returncode, 2, out.stderr)
                self.assertIn("некорректная строка", out.stderr)
                self.assertEqual(self.calls("issue-create"), [])

    def test_real_exception_files_parse(self):
        sys.path.insert(0, str(SCRIPT.parent))
        keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            import main_audit
            text = (REPO / "docs/team/audit-exceptions.txt").read_text(encoding="utf-8")
            self.assertEqual(main_audit.parse_exceptions(text, "cl4uneck/pig-game-development"), {152})
            self.assertEqual(main_audit.parse_exceptions(text, "cl4uneck/pig-game-base"), set())
        finally:
            sys.dont_write_bytecode = keep
            sys.path.remove(str(SCRIPT.parent))

    def test_script_has_no_tools_lib_import(self):
        body = SCRIPT.read_text(encoding="utf-8").split('"""', 2)[2]
        self.assertNotRegex(body, r"(?m)^\s*(from|import)\s+(tools|lib)\b")
        self.assertNotIn("sys.path", body)


if __name__ == "__main__":
    unittest.main()
