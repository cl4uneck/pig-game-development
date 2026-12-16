from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from collections import Counter, defaultdict
from hashlib import sha256
import re

from . import counts, distribution, group, items, nearest_rank, numeric, overlay, seconds, select
from ..constants import parse_utc


def normalize_message(message):
    text = str(message or "").replace("\\", "/")
    for pattern, replacement in (
        (r"\b\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)?", "<time>"),
        (r"\b[0-9a-f]{7,64}\b", "<sha>"),
        (r"(?:[a-z]:/[^:\s]*?/temp/|/(?:var/)?tmp/)[^/\s:]+", "<tmp>"),
        (r"\bline\s+\d+|(?<=\w):\d+(?::\d+)?|\(\d+,\s*\d+\)", "<line>"),
    ):
        text = re.sub(pattern, replacement, text, flags=re.I)
    return " ".join(text.split())


def incident_signature(check_name, error_type, message, affected_paths=()):
    parts = [check_name, error_type, normalize_message(message),
             ",".join(sorted({normalize_message(p) for p in items(affected_paths)}))]
    return sha256("|".join(str(p or "") for p in parts).encode()).hexdigest()


CATEGORIES = dict(compile=r"compil|error cs\d+", dependency=r"dependenc|package|nuget",
                  environment=r"environment|\benv\b|runner", configuration=r"config|yaml|workflow",
                  architecture=r"arch.*bound|architecture|asmdef", meta_guid=r"\.meta|guid|meta_guid",
                  asset=r"asset", build=r"build", tool=r"tool|command")


def outcome(e):
    s = str(e.get("conclusion") or e.get("outcome") or e.get("status")).lower()
    return {"failed":"failure", "passed":"success", "succeeded":"success", "canceled":"cancelled",
            "error":"failure", "timed_out":"failure", "notexecuted":"skipped"}.get(s, s)


def _main(e):
    return (e.get("branch") or e.get("head_branch") or e.get("ref")) in ("main", "refs/heads/main") and (
        e.get("trigger") or e.get("event")) not in ("pull_request", "pull_request_target")


def _name(e):
    return e.get("check_name") or e.get("name") or e.get("workflow_name") or e.get("workflow_id")


def _incidents(rows):
    incidents, categories = {}, Counter()
    for e in rows:
        at = e.get("completed_at") or e.get("finished_at") or e.get("occurred_at")
        repo, check = e["repository_id"], _name(e)
        if outcome(e) == "success" and _main(e) and at and check:
            for inc in incidents.values():
                if (inc["repository_id"] == repo and inc["check_name"] == check
                        and inc["event_type"] == e["event_type"] and inc["first_main_failure"]
                        and parse_utc(at) > parse_utc(inc["last_seen"]) and not inc["resolved_on_main"]):
                    inc.update(resolved_on_main=True, recovered_at=at,
                               recovery_time_sec=seconds(inc["first_main_failure"], at))
            continue
        if outcome(e) != "failure" and not (e["event_type"]=="incident_event" and e.get("signature") and e.get("status") in ("open", "repeat")):
            continue
        for err in items(e.get("errors")) or [e]:
            err = err if isinstance(err, dict) else {"message": err}
            msg = err.get("message") or err.get("error_message") or err.get("error") or e.get("message")
            kind = err.get("error_type") or err.get("category") or e.get("error_type")
            category = next((k for k, pattern in CATEGORIES.items()
                             if re.search(pattern, f"{kind} {msg}", re.I)), "unknown")
            if not msg and not kind and not e.get("signature"):
                continue  # No error evidence beyond a red check.
            sig = err.get("signature") or e.get("signature") or incident_signature(check, kind, msg, err.get("affected_paths", e.get("affected_paths")))
            inc = incidents.setdefault((repo, sig), dict(signature=sig, repository_id=repo,
                check_name=check, event_type=e["event_type"], category=category, first_seen=at,
                first_sha=e.get("commit_sha"), occurrences=0, run_urls=[], linked_tasks=[], linked_prs=[],
                recovery_time_sec=None, first_main_failure=None, resolved_on_main=False))
            if inc["resolved_on_main"] and _main(e):
                inc.update(first_main_failure=None, resolved_on_main=False, recovery_time_sec=None, recovered_at=None)
            if _main(e) and not inc["first_main_failure"]:
                inc["first_main_failure"] = at
            inc.update(last_seen=at, last_sha=e.get("commit_sha"), occurrences=inc["occurrences"]+1)
            categories[category] += 1
            for dest, key in (("run_urls", "run_url"), ("linked_tasks", "task_key"), ("linked_prs", "pr_id")):
                for value in items(e.get(dest))+items(e.get(key)):
                    if value not in inc[dest]:
                        inc[dest].append(value)
    return list(incidents.values()), dict(categories)


def compute_incidents(events):
    ci = []
    for kind, key in (("ci_workflow_run", "run_id"), ("ci_job", "job_id"), ("check_run", "check_id")):
        indexed = {}
        for i, e in enumerate(select(events, kind)):
            identity = (e["repository_id"], e.get("run_id"), e.get("run_attempt", e.get("attempt", 1)), e.get(key, i))
            indexed.setdefault(identity, {}).update(e)
        ci.extend(indexed.values())
    ci.sort(key=lambda e: parse_utc(e.get("completed_at") or e.get("finished_at") or e["occurred_at"]))
    for e in ci:
        if _name(e):
            e.setdefault("check_name", _name(e))
    workflows = select(ci, "ci_workflow_run")
    checks = select(ci, "check_run")
    evidence = ci + select(events, "incident_event")
    evidence.sort(key=lambda e: parse_utc(e.get("completed_at") or e.get("finished_at") or e["occurred_at"]))
    incidents, categories = _incidents(evidence)
    tests = []
    for e in select(events, "test_result") + ci:
        if "tests" in e:
            tests.extend({**e, **test} for test in e["tests"] if isinstance(test, dict))
        elif e["event_type"] == "test_result" and outcome(e) in ("success", "failure", "skipped", "cancelled"):
            tests.append(e)
    for t in tests:
        if numeric(t.get("duration_ms")):
            t.setdefault("duration_sec", t["duration_ms"]/1000)
    flaky, slow = [], []
    for suite in group(tests, "repository_id", "suite").values():
        p95 = nearest_rank((t.get("duration_sec") for t in suite), 95)
        slow.extend(t.get("test_id") for t in suite if numeric(t.get("duration_sec")) and t["duration_sec"] > p95)
    for key, rows in group(tests, "repository_id", "suite", "test_id", "environment", "machine").items():
        if not key[2]:
            continue
        for a, b in zip(rows, rows[1:]):
            if {outcome(a), outcome(b)} == {"success", "failure"} and (
                    (a.get("commit_sha") and a["commit_sha"] == b.get("commit_sha")) or
                    (a.get("run_id") and b.get("run_id") and a["run_id"] != b["run_id"])):
                flaky.append(dict(repository_id=key[0], suite=key[1], test_id=key[2], heuristic=True))
                break
    def elapsed(e):
        return e.get("duration_sec", seconds(e.get("started_at"), e.get("completed_at") or e.get("finished_at")))
    builds = [e for e in events if e.get("build_id") or e.get("is_build")]
    latest = {(e["repository_id"], e["event_type"], _name(e)): outcome(e) for e in ci if _main(e)}
    jobs = select(ci, "ci_job")
    return dict(workflows=len(workflows) or None, jobs=len(jobs) or None, checks=len(checks) or None,
                outcomes={k: dict(Counter(map(outcome, rs))) for k, rs in group(ci, "event_type").items()},
                skip_reasons=counts([e for e in ci if outcome(e)=="skipped"], "skip_reason"),
                duration=distribution(map(elapsed, checks)),
                by_check={str(k): distribution(map(elapsed, rs)) for k, rs in group(checks, "check_name").items()},
                queue=distribution(seconds(e.get("queued_at"), e.get("started_at")) for e in ci),
                reruns=sum(int(e.get("run_attempt", e.get("attempt", 1))) > 1 for e in workflows) if workflows else None,
                tests=len(tests) or None, test_outcomes=dict(Counter(map(outcome, tests))), slow_tests=slow, flaky=flaky,
                errors=sum(categories.values()) if ci else None, incidents=incidents, repeats=sum(i["occurrences"]-1 for i in incidents) if evidence else None,
                recovery=distribution(i["recovery_time_sec"] for i in incidents), red_main="failure" in latest.values()
                if latest else None, failure_categories=categories,
                build_size=distribution(e.get("build_size_bytes") for e in events),
                build_time=distribution(e.get("build_duration_sec", elapsed(e)) for e in builds),
                **{k+"_errors": categories.get(k, 0) if ci else None for k in CATEGORIES})
