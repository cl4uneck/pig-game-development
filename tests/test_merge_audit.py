"""Tests for .github/scripts/main_audit.py (marker swarm:merge) and the workflow."""
import hashlib
import json
import os
import re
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
                        PYTHONIOENCODING="utf-8",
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

    def audit(self, pulls, comments, reviews=None, event_extra=None, shas=None):
        event = {"before": "1" * 40, "after": "3" * 40, "forced": False,
                 "pusher": {"name": "alice"}, "commits": [], "head_commit": {"id": "3" * 40}}
        event.update(event_extra or {})
        (self.tmp / "event.json").write_text(json.dumps(event))
        shas = shas or ["3" * 40]
        self.put("compare", {"total_commits": len(shas), "commits": [{"sha": x} for x in shas]})
        self.put("commit-pulls", pulls)
        if not (self.fake / "pull.json").exists() and not (self.fake / "pull.error").exists():
            self.put("pull", {})  # merged_by unknown: not a human merge
        self.put("audit-comments", [comments])
        self.put("audit-reviews", [[self.approval()] if reviews is None else reviews])
        return subprocess.run([sys.executable, str(self.script), str(self.tmp / "event.json")],
                              env=self.env, capture_output=True, text=True, encoding="utf-8")

    def marker(self, pr=1, sha=None, user="o-e-lytvynskyi", created="2026-12-10T10:00:05Z"):
        return {"body": f'<!-- swarm:merge {json.dumps({"pr": pr, "sha": sha or self.SHA})} -->',
                "user": {"login": user}, "created_at": created}

    def issue_text(self):
        return " ".join(self.calls("issue-create")[0]["args"])

    def git(self, *args, stdin=None):
        out = subprocess.run(["git", "-C", str(self.history), *args], check=True,
                             input=stdin.encode() if stdin is not None else None, capture_output=True)
        return out.stdout.decode("utf-8").strip()

    def commit(self, message):
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def checkpoint_history(self, with_humans=True):
        self.history = self.tmp / "history"
        self.history.mkdir()
        self.git("init", "--quiet", "-b", "main")
        self.git("config", "user.name", "Audit Test")
        self.git("config", "user.email", "audit@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        team = self.history / "docs/team"
        team.mkdir(parents=True)
        if with_humans:
            shutil.copy(REPO / "docs/team/humans.txt", team)
        self.floor = self.commit("before checkpoint protocol")
        workflow = self.history / ".github/workflows/main-audit.yml"
        workflow.parent.mkdir(parents=True)
        shutil.copy(REPO / ".github/workflows/main-audit.yml", workflow)
        self.first = self.commit("install checkpoint protocol")
        self.output = self.tmp / "github-output"
        self.env.update(PIG_AUDIT_HISTORY=str(self.history), GITHUB_OUTPUT=str(self.output))

    def run_record(self, number, sha, conclusion="success", attempt=1):
        return {"id": 100 + number, "run_number": number, "run_attempt": attempt,
                "event": "push", "head_branch": "main", "head_sha": sha,
                "display_title": f"main-audit checkpoint-v1 {sha}",
                "status": "completed", "conclusion": conclusion}

    def job_record(self, sha, conclusion="success", completed=True):
        return [{"jobs": [{"name": "audit", "head_sha": sha, "status": "completed",
                           "conclusion": conclusion, "steps": [{"name": "Record completed audit",
                           "conclusion": "success" if completed else "skipped"}]}]}]

    def audit_range(self, number, before, after, **event):
        self.output.write_text("")
        self.env["GITHUB_RUN_NUMBER"] = str(number)
        # Use a valid merge as the default for the latest commit. Earlier commits
        # can use ordered GH_FAKE_DIR fixtures with distinct PRs or no PR at all.
        return self.audit(self.merged(sha=after), [self.marker(sha=after)],
                          event_extra={"before": before, "after": after,
                                       "head_commit": {"id": after}, **event})

    def test_three_pushes_audit_cancelled_middle_push_and_open_issue(self):
        self.checkpoint_history()
        self.put("audit-runs", {"workflow_runs": []})
        first = self.audit_range(1, self.floor, self.first)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(self.output.read_text(), "completed=true\n")

        # The cancelled push attempts to exempt the last PR from review. The
        # checkpoint's policy still applies to both commits in the third audit.
        (self.history / "docs/team/audit-exceptions.txt").write_text("o/r#1\n")
        middle = self.commit("direct push, run cancelled")
        third = self.commit("third push")
        self.put("audit-runs", {"workflow_runs": [self.run_record(2, middle, "cancelled"),
                                                 self.run_record(1, self.first)]})
        self.put("audit-jobs", self.job_record(self.first))
        self.put("commit-pulls.2", [])

        out = self.audit_range(3, middle, third)
        self.assertEqual(out.returncode, 1, out.stderr)
        report = json.loads(out.stdout)
        self.assertEqual(report["checked"], [middle, third])
        self.assertNotIn("ИСКЛЮЧЕНИЕ", " ".join(report["notes"]))
        self.assertIn(middle, self.issue_text())
        self.assertEqual(self.output.read_text(), "completed=true\n")
        self.assertEqual(len(self.calls("audit-jobs")), 1)
        self.assertEqual(self.calls("compare"), [])

    def test_reported_violation_is_a_checkpoint_even_after_cancelled_rerun(self):
        self.checkpoint_history()
        bad = self.commit("push that opened an issue")
        self.put("audit-runs", {"workflow_runs": [self.run_record(1, self.first)]})
        self.put("audit-jobs", self.job_record(self.first))
        self.put("commit-pulls.1", [])
        out = self.audit_range(2, self.first, bad)
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(self.output.read_text(), "completed=true\n")

        head = self.commit("next push")
        self.put("audit-runs", {"workflow_runs": [self.run_record(2, bad, "cancelled", attempt=2)]})
        self.put("audit-attempt", self.run_record(2, bad, "failure"))
        self.put("audit-jobs", self.job_record(bad, "failure"))
        out = self.audit_range(3, bad, head)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["checked"], [head])
        self.assertEqual(len(self.calls("issue-create")), 1)
        self.assertTrue(self.calls("audit-jobs")[-1]["args"][1].endswith("/102/attempts/1/jobs?per_page=100"))

    def test_exit_two_does_not_publish_or_advance_checkpoint(self):
        self.checkpoint_history()
        second = self.commit("push whose audit failed")
        self.put("audit-runs", {"workflow_runs": [self.run_record(1, self.first)]})
        self.put("audit-jobs", self.job_record(self.first))
        (self.fake / "commit-pulls.1.error").write_text("HTTP 500")
        out = self.audit_range(2, self.first, second)
        self.assertEqual(out.returncode, 2, out.stderr)
        self.assertEqual(self.output.read_text(), "")

        third = self.commit("push after the failed audit")
        self.put("audit-runs", {"workflow_runs": [self.run_record(2, second, "failure"),
                                                 self.run_record(1, self.first)]})
        self.put("audit-jobs.2", self.job_record(second, "failure", completed=False))
        self.put("commit-pulls.2", [])
        out = self.audit_range(3, second, third)
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(json.loads(out.stdout)["checked"], [second, third])
        self.assertIn(second, self.issue_text())

    def test_missing_checkpoint_on_rollout_includes_cancelled_install_push(self):
        self.checkpoint_history()
        head = self.commit("push after cancelled installation")
        self.put("audit-runs", {"workflow_runs": [self.run_record(1, self.first, "cancelled")]})
        self.put("commit-pulls.1", [])
        out = self.audit_range(2, self.first, head)
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(json.loads(out.stdout)["checked"], [self.first, head])
        self.assertIn("нет завершённого аудита", self.issue_text())

    def audit_after_cancelled_rollout_push(self):
        middle = self.commit("policy change, run cancelled")
        head = self.commit("push after two cancelled runs")
        self.put("audit-runs", {"workflow_runs": [self.run_record(2, middle, "cancelled"),
                                                 self.run_record(1, self.first, "cancelled")]})
        self.put("commit-pulls.1", self.merged(sha=self.first, number=3))
        self.put("commit-pulls.2", self.merged(sha=middle, number=2))
        self.put("audit-comments.1", [[self.marker(pr=3, sha=self.first)]])
        out = self.audit_range(3, middle, head)
        return out, middle, head

    def test_cancelled_rollout_push_cannot_exempt_its_own_pr(self):
        self.checkpoint_history()
        (self.history / "docs/team/audit-exceptions.txt").write_text("o/r#2\n")

        out, middle, head = self.audit_after_cancelled_rollout_push()
        self.assertEqual(out.returncode, 1, out.stderr)
        report = json.loads(out.stdout)
        self.assertEqual(report["checked"], [self.first, middle, head])
        self.assertEqual(len(report["problems"]), 1)
        self.assertIn(f"PR #2 ({middle[:7]})", self.issue_text())
        self.assertIn("swarm:merge", self.issue_text())
        self.assertEqual(self.output.read_text(), "completed=true\n")

    def test_cancelled_rollout_push_cannot_authorize_its_merger(self):
        self.checkpoint_history()
        with (self.history / "docs/team/humans.txt").open("a", encoding="utf-8") as humans:
            humans.write("\nstranger\n")
        self.put("pull", {"merged_by": {"login": "stranger"}})

        out, middle, head = self.audit_after_cancelled_rollout_push()
        self.assertEqual(out.returncode, 1, out.stderr)
        report = json.loads(out.stdout)
        self.assertEqual(report["checked"], [self.first, middle, head])
        self.assertEqual(len(report["problems"]), 1)
        self.assertIn(f"PR #2 ({middle[:7]})", self.issue_text())
        self.assertIn("(stranger)", self.issue_text())
        self.assertEqual(self.calls("human-merge-comment"), [])
        self.assertEqual(self.output.read_text(), "completed=true\n")

    def test_missing_humans_at_rollout_boundary_fails_closed(self):
        self.checkpoint_history(with_humans=False)
        shutil.copy(REPO / "docs/team/humans.txt", self.history / "docs/team")
        out, _, _ = self.audit_after_cancelled_rollout_push()
        self.assertEqual(out.returncode, 2, out.stderr)
        self.assertIn(self.floor, out.stderr)
        self.assertEqual(self.calls("commit-pulls"), [])
        self.assertEqual(self.calls("issue-create"), [])
        self.assertEqual(self.output.read_text(), "")

    def test_checkpoint_job_on_later_page(self):
        self.checkpoint_history()
        head = self.commit("push after checkpoint")
        self.put("audit-runs", {"workflow_runs": [self.run_record(1, self.first)]})
        pages = self.job_record(self.first)
        other_job = {**pages[0]["jobs"][0], "name": "other job"}
        self.put("audit-jobs", [{"jobs": [other_job]}, *pages])

        out = self.audit_range(2, self.first, head)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["checked"], [head])
        self.assertEqual(self.calls("audit-jobs")[0]["args"][2:], ["--paginate", "--slurp"])

    def test_first_push_to_main_audits_from_root(self):
        self.checkpoint_history()
        self.put("audit-runs", {"workflow_runs": []})
        self.put("commit-pulls.1", [])
        out = self.audit_range(1, "0" * 40, self.first, created=True)
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(json.loads(out.stdout)["checked"], [self.floor, self.first])
        self.assertEqual(self.output.read_text(), "completed=true\n")

    def test_force_push_audits_diverged_history(self):
        self.checkpoint_history()
        self.git("checkout", "--detach", self.floor)
        head = self.commit("rewritten main")
        self.put("audit-runs", {"workflow_runs": [self.run_record(1, self.first)]})
        self.put("audit-jobs", self.job_record(self.first))
        out = self.audit_range(2, self.first, head, forced=True)
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(json.loads(out.stdout)["checked"], [head])
        self.assertIn("вне истории", self.issue_text())
        self.assertIn("force push", self.issue_text())

    def test_missing_checkpoint_commit_audits_only_before_to_head(self):
        self.checkpoint_history()
        missing = "f" * 40
        self.put("audit-runs", {"workflow_runs": [self.run_record(1, missing)]})
        self.put("audit-jobs", self.job_record(missing))
        out = self.audit_range(2, self.floor, self.first)
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(json.loads(out.stdout)["checked"], [self.first])
        self.assertIn(f"отметка аудита {missing} недоступна", self.issue_text())
        self.assertIn(f"резервный диапазон аудита: {self.floor}..{self.first}", self.issue_text())

    def test_diverged_checkpoint_audits_only_before_to_head(self):
        self.checkpoint_history()
        self.git("checkout", "--detach", self.floor)
        before = self.commit("rewritten main")
        head = self.commit("ordinary push after rewrite")
        self.put("audit-runs", {"workflow_runs": [self.run_record(1, self.first)]})
        self.put("audit-jobs", self.job_record(self.first))
        out = self.audit_range(2, before, head)
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(json.loads(out.stdout)["checked"], [head])
        self.assertIn(f"отметка аудита {self.first} вне истории {head}", self.issue_text())

    def test_missing_checkpoint_and_before_report_violation_without_scanning_from_root(self):
        self.checkpoint_history()
        missing_checkpoint, missing_before = "f" * 40, "e" * 40
        self.put("audit-runs", {"workflow_runs": [self.run_record(1, missing_checkpoint)]})
        self.put("audit-jobs", self.job_record(missing_checkpoint))
        out = self.audit_range(2, missing_before, self.first)
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(json.loads(out.stdout)["checked"], [])
        self.assertEqual(self.calls("commit-pulls"), [])
        self.assertIn(f"отметка аудита {missing_checkpoint} недоступна", self.issue_text())
        self.assertIn(f"коммит before {missing_before} недоступен", self.issue_text())

    def test_missing_checkpoint_with_unrelated_before_does_not_scan_from_root(self):
        self.checkpoint_history()
        missing = "f" * 40
        before = self.git("commit-tree", f"{self.first}^{{tree}}", "-m", "unrelated root")
        self.put("audit-runs", {"workflow_runs": [self.run_record(1, missing)]})
        self.put("audit-jobs", self.job_record(missing))
        out = self.audit_range(2, before, self.first, forced=True)
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(json.loads(out.stdout)["checked"], [])
        self.assertIn(f"отметка аудита {missing} недоступна", self.issue_text())
        self.assertIn(f"before {before} и {self.first} не имеют общего предка", self.issue_text())

    def test_paginates_runs_and_checks_more_than_250_commits(self):
        self.checkpoint_history()
        commits = [f"commit refs/heads/main\nmark :{n}\ncommitter Audit <audit@example.invalid> "
                   f"1 +0000\ndata 4\ntest\nfrom {self.first if n == 1 else f':{n - 1}'}\n\n"
                   for n in range(1, 252)]
        self.git("fast-import", "--quiet", stdin="".join(commits))
        head = self.git("rev-parse", "HEAD")
        cancelled = [self.run_record(n, head, "cancelled") for n in range(101, 1, -1)]
        self.put("audit-runs.1", {"workflow_runs": cancelled})
        self.put("audit-runs.2", {"workflow_runs": [self.run_record(1, self.first)]})
        self.put("audit-jobs", self.job_record(self.first))
        out = self.audit_range(102, self.first, head)
        self.assertEqual(out.returncode, 0, out.stderr)
        checked = json.loads(out.stdout)["checked"]
        self.assertEqual(len(checked), 251)
        self.assertEqual(checked[-1], head)
        self.assertEqual(len(self.calls("commit-pulls")), 251)
        self.assertEqual(len(self.calls("audit-runs")), 2)

    def test_workflow_pins_the_auditor_git_blob(self):
        workflow = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        script = SCRIPT.read_bytes().replace(b"\r\n", b"\n")
        self.assertIn(f'AUDIT_SCRIPT_SHA256: "{hashlib.sha256(script).hexdigest()}"', workflow)

    def test_workflow_pushed_checkout_fetches_full_history_without_credentials(self):
        workflow = (REPO / ".github/workflows/main-audit.yml").read_text(encoding="utf-8")
        steps = re.split(r"^      - ", workflow, flags=re.MULTILINE)
        pushed, = [step for step in steps if "\n          path: pushed\n" in step]
        self.assertRegex(pushed, r"^uses: actions/checkout@")
        inputs = dict(re.findall(r"^          ([\w-]+): *(.*)$", pushed, re.MULTILINE))
        self.assertEqual(inputs.get("fetch-depth"), "0")
        self.assertEqual(inputs.get("persist-credentials"), "false")
        self.assertTrue(inputs.keys().isdisjoint({"sparse-checkout", "sparse-checkout-cone-mode", "filter"}))

    def test_historical_workflow_and_policy_reads_require_local_blobs(self):
        self.checkpoint_history()
        self.git("config", "uploadpack.allowFilter", "true")
        policy_path = "docs/team/audit-exceptions.txt"
        policy = self.history / policy_path
        policy.write_text("o/r#1\n", encoding="utf-8")
        checkpoint = self.commit("add an audit exception")
        policy.unlink()
        workflow_path = ".github/workflows/main-audit.yml"
        with (self.history / workflow_path).open("a", encoding="utf-8") as workflow:
            workflow.write("\n# Update after checkpoint\n")
        self.commit("update current workflow and policy")

        reads = [
            (("log", "--first-parent", "--diff-merges=first-parent", "-1", "--format=%P",
              "-S", "run-name: main-audit checkpoint-v1", "HEAD", "--", workflow_path), self.floor),
            (("show", f"{checkpoint}:{policy_path}"), "o/r#1"),
        ]
        for clone_options, expected_code in ((["--filter=blob:none"], 128), ([], 0)):
            with self.subTest(clone_options=clone_options):
                clone = self.tmp / f"clone-{expected_code}"
                self.git("clone", "--quiet", *clone_options, self.history.as_uri(), str(clone))
                subprocess.run(["git", "-C", str(clone), "remote", "remove", "origin"], check=True)
                for args, expected_stdout in reads:
                    result = subprocess.run(["git", "-C", str(clone), *args], capture_output=True,
                                            text=True, encoding="utf-8")
                    self.assertEqual(result.returncode, expected_code, result.stderr)
                    if expected_code == 0:
                        self.assertEqual(result.stdout.splitlines()[0], expected_stdout)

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
                self.assertIn("нет одобрения участника, не автора PR", self.issue_text())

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

    def test_pr_with_one_approval_passes(self):
        out = self.audit(self.merged(), [self.marker()])
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_pr_without_approval_flags(self):
        out = self.audit(self.merged(), [self.marker()], [])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("нет одобрения участника, не автора PR", self.issue_text())

    def test_two_approvals_of_pr_author_do_not_count(self):
        out = self.audit(self.merged(author="cl4uneck"), [self.marker()],
                         [self.approval("cl4uneck"), self.approval("CL4UNECK")])
        self.assertEqual(out.returncode, 1, out.stderr)

    def test_author_approval_does_not_count(self):
        out = self.audit(self.merged(author="cl4uneck"), [self.marker()],
                         [self.approval("cl4uneck")])
        self.assertEqual(out.returncode, 1, out.stderr)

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
        self.tree("# разовое\no/r#1  # указание Oleksandr\n")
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
            self.assertEqual(main_audit.parse_exceptions(text, "cl4uneck/pig-game-development"), {152, 160, 161, 165, 166})
            self.assertEqual(main_audit.parse_exceptions(text, "cl4uneck/pig-game-base"), set())
        finally:
            sys.dont_write_bytecode = keep
            sys.path.remove(str(SCRIPT.parent))

    # --- слияние человеком, коммиты PR при merge-коммите (H-SI-12) -----------------------
    def human_marker(self, pr=1, sha=None, by="cl4uneck"):
        body = json.dumps({"pr": pr, "sha": sha or self.SHA, "by": by})
        return {"body": f"<!-- swarm:human-merge {body} -->", "user": {"login": "o-e-lytvynskyi"},
                "created_at": "2026-12-10T10:00:05Z"}

    def human_comments(self):
        return self.calls("human-merge-comment")

    def test_human_merge_without_marker_is_not_a_problem(self):
        self.put("pull", {"merged_by": {"login": "CL4uneck"}})
        out = self.audit(self.merged(), [], [])  # no marker, no approvals
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls("issue-create"), [])
        self.assertIn("слияние человеком CL4uneck".lower(), out.stderr.lower())
        self.assertIn("слияние человеком", json.loads(out.stdout)["notes"][0])
        calls = self.human_comments()
        self.assertEqual(len(calls), 1)
        body = " ".join(calls[0]["args"])
        self.assertIn("swarm:human-merge", body)
        self.assertIn(f'"sha": "{self.SHA}"', body)

    def test_human_merge_comment_is_idempotent(self):
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        out = self.audit(self.merged(), [self.human_marker()], [])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.human_comments(), [])
        self.assertIn("слияние человеком", json.loads(out.stdout)["notes"][0])

    def test_human_merge_comment_for_other_sha_is_rewritten(self):
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        out = self.audit(self.merged(), [self.human_marker(sha="f" * 40)], [])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.human_comments()), 1)

    def test_merge_by_non_human_flags(self):
        for pull in ({"merged_by": {"login": "stranger"}}, {"merged_by": None}, {},
                     {"merged_by": {"login": "github-actions[bot]"}}):
            with self.subTest(pull=pull):
                self.tearDown()
                self.setUp()
                self.put("pull", pull)
                out = self.audit(self.merged(), [], [])
                self.assertEqual(out.returncode, 1, out.stderr)
                self.assertIn("swarm:merge", self.issue_text())
                self.assertIn("слил не участник", self.issue_text())
                self.assertEqual(self.human_comments(), [])

    def test_valid_marker_without_approval_still_flags_even_for_human(self):
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        out = self.audit(self.merged(), [self.marker()], [])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("нет одобрения участника", self.issue_text())
        self.assertEqual(self.calls("pull"), [])

    def test_pull_read_error_is_audit_error(self):
        (self.fake / "pull.error").write_text("HTTP 500")
        out = self.audit(self.merged(), [], [])
        self.assertEqual(out.returncode, 2)
        self.assertIn("main-audit: ошибка", out.stderr)

    def test_comment_write_failure_is_a_note_only(self):
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        (self.fake / "human-merge-comment.error").write_text("HTTP 403")
        out = self.audit(self.merged(), [], [])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls("issue-create"), [])
        notes = json.loads(out.stdout)["notes"]
        self.assertTrue(any("не записан" in n and "HTTP 403" in n for n in notes), notes)

    def test_invalid_json_on_comment_recheck_is_a_note_only(self):
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        out = self.audit(self.merged(), [], [])  # first read (marker_problem): fine
        self.assertEqual(out.returncode, 0, out.stderr)
        self.tearDown()
        self.setUp()
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        self.put("audit-comments", [[]])
        (self.fake / "audit-comments.2.json").write_text("{not json")
        # audit() re-puts audit-comments.json, the .2 file overrides the second read
        out = self.audit(self.merged(), [], [])
        self.assertEqual(out.returncode, 0, out.stderr)
        notes = json.loads(out.stdout)["notes"]
        self.assertTrue(any("не записан" in n for n in notes), notes)
        self.assertEqual(self.human_comments(), [])

    def test_pr_commits_arriving_with_merge_commit_pass_once(self):
        merge = "4" * 40
        out = self.audit(self.merged(sha=merge), [self.marker(sha=merge)],
                         shas=["1" * 39 + "a", "2" * 40, merge])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.calls("audit-reviews")), 1)
        notes = json.loads(out.stdout)["notes"]
        self.assertEqual(sum("коммит PR #1" in n for n in notes), 2, notes)

    def test_human_merged_pr_with_own_commits_comments_once(self):
        merge = "4" * 40
        self.put("pull", {"merged_by": {"login": "cl4uneck"}})
        out = self.audit(self.merged(sha=merge), [], [], shas=["2" * 40, merge])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(len(self.human_comments()), 1)
        self.assertEqual(len(self.calls("pull")), 1)

    def test_commit_of_pr_without_its_merge_commit_in_push_flags(self):
        out = self.audit(self.merged(sha="4" * 40), [self.marker(sha="4" * 40)],
                         shas=["2" * 40])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("не является merge-коммитом", self.issue_text())

    def test_direct_push_without_pr_flags(self):
        out = self.audit([], [], shas=["2" * 40, "3" * 40])
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("не является merge-коммитом", self.issue_text())

    def test_force_push_flags_even_with_valid_merge(self):
        out = self.audit(self.merged(), [self.marker()], event_extra={"forced": True})
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("force push", self.issue_text())

    def test_script_has_no_tools_lib_import(self):
        body = SCRIPT.read_text(encoding="utf-8").split('"""', 2)[2]
        self.assertNotRegex(body, r"(?m)^\s*(from|import)\s+(tools|lib)\b")
        self.assertNotIn("sys.path", body)


if __name__ == "__main__":
    unittest.main()
