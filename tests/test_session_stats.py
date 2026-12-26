import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import session_stats  # noqa: E402

REPO = "cl4uneck/pig-game-development"
D = "2026-12-10T"


def ev(type_, hhmm, issue, actor, pr=None, task_id=None, details=None):
    hh, mm = hhmm.split(":")[:2]
    ss = hhmm.split(":")[2] if hhmm.count(":") == 2 else "00"
    return {"type": type_, "at": f"{D}{hh}:{mm}:{ss}Z", "repo": REPO, "issue": issue, "pr": pr,
            "task_id": task_id, "actor": actor, "machine": None, "details": details or {}}


def session(handle, events, runs=None, version=2):
    data = {"schema_version": version, "session_id": f"s_{handle}", "date": "2026-12-10", "contributor": handle,
            "milestone": "swarm", "branch": "b", "worktree": True, "base_sha": "x", "orchestrator_model": "m",
            "orchestrator_effort": "high", "tasks": [], "swarm_events": events}
    if runs:
        data["tasks"] = [{"task_id": "T", "title": "t", "summary": "", "status": "completed", "runs": runs}]
    return data


def run(tokens_in, tokens_out, cost):
    return {"role": "gameplay-programmer", "model": "m", "effort": "medium", "active_time_sec": 60,
            "tokens": {"input": tokens_in, "cached_input": 0, "output": tokens_out, "accuracy": "exact"},
            "estimated_api_cost_usd": cost}


def synthetic_sessions():
    """3 participants (L, C, S), 5 tasks: return, takeover, lost race, no merge."""
    l_events = [
        ev("claim", "10:00", 1, "L"), ev("pr_open", "11:00", 1, "L", pr=11),
        ev("review", "10:40", 2, "L", pr=12), ev("return", "10:41", 2, "L", pr=12),
        ev("review", "11:10", 2, "L", pr=12),
        ev("reap", "15:00", 3, "L"), ev("takeover", "15:00:30", 3, "L"),
        ev("pr_open", "16:00", 3, "L", pr=13), ev("merge", "17:00", 3, "L", pr=13),
        ev("review", "11:20", 4, "L", pr=14),
    ]
    c_events = [
        ev("claim", "10:00", 2, "C"), ev("pr_open", "10:30", 2, "C", pr=12),
        ev("merge", "11:30", 2, "C", pr=12),
        ev("review", "11:30", 1, "C", pr=11), ev("merge", "12:00", 1, "L", pr=11),
        ev("review", "16:20", 3, "C", pr=13),
        ev("claim", "10:00:01", 4, "C", details={"result": "lost"}),
        ev("claim", "12:00", 5, "C"), ev("heartbeat", "13:00", 5, "C"),
        ev("stop", "18:00", None, "C", details={"ready": 4}),
    ]
    s_events = [
        ev("claim", "09:00", 3, "S"),
        ev("claim", "10:00", 4, "S"), ev("needs_human", "10:20", 4, "S"), ev("unblock", "10:40", 4, "L"),
        ev("pr_open", "10:50", 4, "S", pr=14), ev("merge", "11:50", 4, "S", pr=14),
    ]
    return [
        session("L", l_events, [run(1000, 500, 0.5)]),
        session("C", c_events, [run(2000, 0, 0.2)]),
        session("S", s_events),
    ]


class TestMetrics(unittest.TestCase):
    def setUp(self) -> None:
        self.sessions = synthetic_sessions()
        self.events = session_stats.collect_events(self.sessions)
        self.result = session_stats.compute_metrics(self.events, self.sessions)
        self.sw = self.result["swarm"]

    def test_events_sorted(self) -> None:
        times = [e["at"] for e in self.events]
        self.assertEqual(times, sorted(times))
        self.assertEqual(len(self.events), 26)

    def test_per_task(self) -> None:
        rows = {r["label"]: r for r in self.result["tasks"]}
        t1 = rows[f"{REPO}#1"]
        self.assertEqual((t1["claim_to_pr"], t1["pr_to_review"], t1["review_to_merge"], t1["claim_to_merge"]),
                         (3600, 1800, 1800, 7200))
        t2 = rows[f"{REPO}#2"]
        self.assertEqual((t2["returns"], t2["review_to_merge"], t2["claim_to_merge"]), (1, 1200, 5400))
        self.assertEqual(rows[f"{REPO}#3"]["takeovers"], 1)
        self.assertFalse(rows[f"{REPO}#5"]["merged"])
        self.assertIsNone(rows[f"{REPO}#5"]["claim_to_merge"])

    def test_swarm_parts(self) -> None:
        parts = self.sw["parts"]
        self.assertEqual(parts["claim_to_pr"], {"n": 4, "median_sec": 3300, "p90_sec": 25200})
        self.assertEqual(parts["pr_to_review"], {"n": 4, "median_sec": 1500, "p90_sec": 1800})
        self.assertEqual(parts["review_to_merge"], {"n": 4, "median_sec": 1800, "p90_sec": 2400})
        self.assertEqual(parts["claim_to_merge"], {"n": 4, "median_sec": 6900, "p90_sec": 28800})

    def test_swarm_counters(self) -> None:
        sw = self.sw
        self.assertEqual((sw["tasks_seen"], sw["tasks_merged"]), (5, 4))
        self.assertEqual(sw["lost_races"], 1)
        self.assertEqual(sw["stale_claims_reaped"], 1)
        self.assertEqual(sw["takeovers"], 1)
        self.assertEqual(sw["returns"], 1)
        self.assertEqual(sw["pr_return_share"], 0.25)
        self.assertEqual(sw["queue_depth_last_stop"], 4)
        self.assertEqual(sw["needs_human"], 1)
        self.assertEqual(sw["needs_human_age_median_sec"], 1200)
        self.assertEqual(sw["merged_without_needs_human_share"], 0.75)

    def test_participants(self) -> None:
        p = self.result["participants"]
        self.assertEqual(sorted(p), ["C", "L", "S"])
        self.assertEqual((p["L"]["claims"], p["L"]["merged_tasks"], p["L"]["reviews"], p["L"]["takeovers"]), (1, 2, 3, 1))
        self.assertEqual((p["C"]["claims"], p["C"]["merged_tasks"], p["C"]["reviews"], p["C"]["returns"]), (2, 1, 2, 1))
        self.assertEqual((p["S"]["claims"], p["S"]["merged_tasks"], p["S"]["reviews"]), (2, 1, 0))
        self.assertEqual(p["L"]["claim_to_merge_median_sec"], 18000)
        # tokens and cost per merged task come from tasks[].runs[]
        self.assertEqual(p["L"]["tokens_per_merged_task"], 750)
        self.assertEqual(p["L"]["cost_usd_per_merged_task"], 0.25)
        self.assertEqual(p["C"]["tokens_per_merged_task"], 2000)
        self.assertIsNone(p["S"]["tokens_per_merged_task"])

    def test_since_filter(self) -> None:
        events = session_stats.collect_events(self.sessions, since=f"{D}16:00:00Z")
        self.assertTrue(all(e["at"] >= f"{D}16:00:00Z" for e in events))
        self.assertLess(len(events), 26)

    def test_empty(self) -> None:
        res = session_stats.compute_metrics([], [])
        self.assertEqual(res["participants"], {})
        self.assertIsNone(res["swarm"]["parts"]["claim_to_merge"]["median_sec"])
        self.assertIn("—", session_stats.render_markdown(res))

    def test_markdown(self) -> None:
        md = session_stats.render_markdown(self.result)
        self.assertIn("| `L` | 1 | 2 | 3 | 0 | 1 | 5h 0m |", md)
        self.assertIn("Проиграно гонок: 1", md)


class TestFixC(unittest.TestCase):
    def test_dedup_and_cross_repo_linking(self):
        base = "cl4uneck/pig-game-base"
        claim = ev("claim", "10:00", 7, "L")
        a = dict(ev("pr_open", "11:00", 7, "L", pr=70), repo=base)  # PR in base, issue in queue repo
        b = dict(ev("review", "11:10", None, "C", pr=70), repo=base)
        c = dict(ev("merge", "11:20", None, "L", pr=70), repo=base)
        s1 = session("L", [claim, a, b, c])
        s2 = session("C", [dict(b), dict(a)])  # duplicates from a second log
        s2["session_id"] = "other"
        events = session_stats.collect_events([s1, s2])
        self.assertEqual(len(events), 4)
        tasks = session_stats.per_task(events)
        self.assertEqual(len(tasks), 1)
        t = next(iter(tasks.values()))
        self.assertEqual(t["claim_to_merge"], 4800)
        self.assertTrue(t["merged"])

    def test_lost_and_stale_counters(self):
        events = [
            ev("claim", "10:00", 1, "A", details={"result": "lost"}),
            ev("takeover", "11:00", 2, "B"),
            ev("reap", "12:00", None, "L", details={"actions": [
                {"issue": 3, "action": "label_stale"}, {"issue": 4, "action": "repair_mirror"},
                {"issue": 5, "action": "return_to_ready"}]}),
            ev("reap", "13:00", None, "L", details={"actions": 1}),
        ]
        sw = session_stats.compute_metrics(events, [])["swarm"]
        self.assertEqual(sw["lost_races"], 1)
        self.assertEqual(sw["stale_claims_reaped"], 3)


class TestCliAndGithub(unittest.TestCase):
    def test_explicit_directory_has_no_git_fallback(self):
        from unittest.mock import patch
        with patch.object(session_stats.session_store, "_run", side_effect=AssertionError):
            self.assertTrue(session_stats.load_sessions(self.logs))
        with patch.object(session_stats.session_store, "snapshot",
                          return_value=session_stats.session_store.snapshot_directory(self.logs)) as lookup:
            session_stats.build()
            lookup.assert_called_once_with(Path.cwd(), include_local=True, strict=True)

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="pig_test_session_stats_"))
        self.logs = self.tmp / "logs" / "sessions"
        self.logs.mkdir(parents=True)
        for s in synthetic_sessions():
            (self.logs / f"{s['session_id']}.json").write_text(json.dumps(s), encoding="utf-8")
        (self.logs / "broken.json").write_text("{not json", encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, *argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = session_stats.main(list(argv))
        return rc, buf.getvalue()

    def test_non_string_handles_fall_back_before_deduplication(self):
        event = {"type": "review", "at": "2026-12-14T10:00:00Z", "actor": ["alice"]}
        sessions = [{"contributor": {}, "swarm_events": [event]},
                    {"contributor": "Bob", "swarm_events": [dict(event, actor=42)]}]
        session_stats.canonicalize_handles(sessions)
        self.assertCountEqual([e["actor"] for e in session_stats.collect_events(sessions)], ["unknown", "Bob"])

    def test_handle_case_before_event_deduplication(self):
        event = {"type": "review", "at": "2026-12-14T10:00:00Z", "actor": "alice"}
        sessions = [{"contributor": "ALICE", "swarm_events": [event, dict(event, actor="Alice")]}]
        session_stats.canonicalize_handles(sessions, ["aLiCe"])
        self.assertEqual(sessions[0]["contributor"], "aLiCe")
        events = session_stats.collect_events(sessions)
        self.assertEqual([e["actor"] for e in events], ["aLiCe"])

    def test_events_cli(self) -> None:
        rc, out = self.call("events", "--logs", str(self.logs))
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(out)), 26)

    def test_metrics_cli_deterministic(self) -> None:
        rc1, out1 = self.call("metrics", "--logs", str(self.logs))
        rc2, out2 = self.call("metrics", "--logs", str(self.logs))
        self.assertEqual((rc1, rc2), (0, 0))
        self.assertEqual(out1, out2)
        self.assertEqual(json.loads(out1)["swarm"]["tasks_merged"], 4)

    def test_metrics_markdown_and_missing_dir(self) -> None:
        rc, out = self.call("metrics", "--logs", str(self.logs), "--markdown")
        self.assertEqual(rc, 0)
        self.assertIn("| Участник |", out)
        rc, out = self.call("metrics", "--logs", str(self.tmp / "nope"))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["swarm"]["events_total"], 0)

    def test_bad_since(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            rc, _ = self.call("metrics", "--logs", str(self.logs), "--since", "yesterday")
        self.assertEqual(rc, 2)

    def test_github_with_fake_runner(self) -> None:
        calls = []

        def runner(args):
            calls.append(args)
            path = args[1]
            if path.endswith("/commits") and "pulls" in path:
                return 0, json.dumps([
                    {"commit": {"committer": {"date": f"{D}09:30:00Z"}}},
                    {"commit": {"committer": {"date": f"{D}09:10:00Z"}}},
                ]), ""
            if path.endswith("/check-runs"):
                return 0, json.dumps({"check_runs": [{"completed_at": f"{D}09:50:00Z"}, {"completed_at": f"{D}09:55:00Z"}]}), ""
            if "pulls/13" in path:
                return 1, "", "HTTP 404"
            return 0, json.dumps({"merged_at": f"{D}12:00:00Z", "head": {"sha": "abc"}}), ""

        result = session_stats.build(self.logs, github=True, runner=runner)
        gh = result["github"]
        rec = gh[f"{REPO}#1"]
        self.assertEqual(rec["pr"], 11)
        self.assertEqual(rec["first_commit_at"], f"{D}09:10:00Z")
        self.assertEqual(rec["checks_completed_at"], f"{D}09:55:00Z")
        self.assertEqual(rec["first_commit_to_merge_sec"], 2 * 3600 + 50 * 60)
        self.assertIn("404", gh[f"{REPO}#3"]["error"])
        self.assertNotIn(f"{REPO}#5", gh)  # no PR, no gh calls
        offline = session_stats.build(self.logs)
        self.assertNotIn("github", offline)
        self.assertTrue(calls)


if __name__ == "__main__":
    unittest.main()
