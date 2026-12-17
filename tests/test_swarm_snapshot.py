import sys
sys.dont_write_bytecode = True
import argparse
import copy
import hashlib
import json
import re
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from tools import swarm_snapshot as snap
from tools import swarm_queue as queue
from tools import swarm_rules as rules


CFG = snap.lib.load_config()
CFG.update(queue_repo="org/repo", repos={"dev": "org/repo"}, required_checks={"org/repo": ["ci"]})


class FakeRunner:
    def __init__(self):
        self.sha = "head1"
        self.base = "base1"
        self.state = "success"
        self.fail = False
        self.calls = []

    def __call__(self, args, input_text, timeout):
        self.calls.append((args, timeout))
        if self.fail:
            raise subprocess.TimeoutExpired("gh", timeout)
        if args[:2] == ["pr", "view"]:
            data = {"headRefOid": self.sha, "mergeable": "MERGEABLE"}
            if "commits" in args[-1]:
                data["commits"] = ([{"oid": "earlier", "authors": [{"login": "reviewer"}]}] if self.base == "base2" else []) + [{"oid": self.sha, "authors": [{"login": "author"}], "committedDate": "2026-01-01T00:00:00Z"}]
            return 0, json.dumps(data), ""
        path = urlsplit(args[-1]).path
        if path.endswith("/issues"):
            data = []
        elif path.endswith("/pulls"):
            data = [{"number": 1, "title": "PR", "user": {"login": "author"}, "head": {"sha": self.sha, "ref": "branch"}, "base": {"sha": self.base, "ref": "main"}}]
        elif path.endswith("/files"):
            data = [{"filename": self.sha + ".txt"}]
        elif path.endswith("/reviews"):
            data = [{"user": {"login": "reviewer"}, "state": "APPROVED", "commit_id": self.sha, "submitted_at": "2026-01-01T00:00:00Z"}]
        elif path.endswith("/activity") or "matching-refs" in path:
            data = []
        elif path.endswith("/check-runs"):
            data = {"check_runs": [{"name": "ci", "status": "completed", "conclusion": self.state}], "total_count": 1}
        elif path.endswith("/status"):
            data = {"state": self.state}
        else:
            raise AssertionError(path)
        return 0, "HTTP/1.1 200 OK\r\n\r\n" + json.dumps(data), ""


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "cache.json"
        self.runner = FakeRunner()
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def poll(self, *args):
        return snap.run(["poll-fast", "--cache-path", str(self.path), "--ttl", "30", "--timeout", "2", *args], runner=self.runner, cfg=CFG, clock=lambda: self.now)

    def test_cold_warm_expired_and_changed_head(self):
        code, cold = self.poll()
        self.assertEqual(code, 0)
        cold_calls = cold["gh_calls"]
        self.assertEqual(cold_calls, 9)
        self.assertTrue(all(timeout == 2 for _, timeout in self.runner.calls))
        self.assertTrue(self.path.is_file())
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])
        self.now += timedelta(seconds=1)
        code, warm = self.poll()
        self.assertEqual((code, warm["gh_calls"], warm["cache_hits"]), (0, 0, 1))
        self.assertEqual(warm["prs"][0]["checks"]["passed"], ["ci"])
        self.now += timedelta(seconds=31)
        self.runner.state = "failure"
        code, refreshed = self.poll()
        self.assertEqual(code, 0)
        self.assertEqual(refreshed["gh_calls"], 8)
        self.assertEqual(refreshed["cache_hits"], 2)
        self.assertEqual(refreshed["prs"][0]["checks"]["state"], "failure")
        self.assertEqual(refreshed["prs"][0]["checks"]["passed"], [])
        self.assertEqual(refreshed["prs"][0]["files"], ["head1.txt"])
        self.now += timedelta(seconds=31)
        self.runner.sha = "head2"
        code, changed = self.poll()
        self.assertEqual((code, changed["gh_calls"], changed["cache_hits"]), (0, cold_calls, 0))
        self.assertEqual(changed["prs"][0]["files"], ["head2.txt"])

    def test_stale_and_no_cache(self):
        self.assertEqual(self.poll()[0], 0)
        self.now += timedelta(seconds=31)
        self.runner.fail = True
        code, stale = self.poll()
        self.assertEqual(code, 0)
        self.assertTrue(stale["stale"])
        self.assertEqual(stale["stale_reason"], "timeout")
        self.assertEqual(stale["cache_age_seconds"], 31)
        self.path.unlink()
        self.assertEqual(self.poll()[0], 2)

    def test_changed_base_refreshes_commit_authors_and_approval(self):
        code, cold = self.poll()
        self.assertEqual(code, 0)
        self.assertEqual(cold["prs"][0]["commit_authors"], ["author"])
        self.assertEqual(rules.approved_by(cold["prs"][0], ["reviewer"]), ["reviewer"])
        self.now += timedelta(seconds=31)
        self.runner.base = "base2"
        code, refreshed = self.poll()
        self.assertEqual(code, 0)
        self.assertEqual(refreshed["prs"][0]["commit_authors"], ["reviewer", "author"])
        self.assertEqual(rules.approved_by(refreshed["prs"][0], ["reviewer"]), [])
        self.assertEqual(refreshed["cache_hits"], 0)

    def test_output_compatible_with_queue(self):
        out = Path(self.tmp.name) / "snapshot.json"
        code, summary = self.poll("--out", str(out))
        self.assertEqual(code, 0)
        self.assertEqual(summary["out"], str(out))
        for cmd in ("review-queue", "next", "depth"):
            args = [cmd, "--snapshot", str(out)]
            if cmd != "depth":
                args += ["--handle", "tester"]
            code, result = queue.run(args, cfg=CFG)
            self.assertEqual(code, 0, (cmd, result))
        code, result = queue.run(["merge-queue", "--snapshot", str(out), "--handle", "tester"], cfg=CFG)
        self.assertEqual(code, 2)

    def test_poll_fast_accepts_unknown_and_rejects_invalid_or_missing_mergeable(self):
        orig_call = self.runner.__class__.__call__
        mode = ["UNKNOWN"]

        def custom_call(runner, args, input_text, timeout):
            rc, out_s, err_s = orig_call(runner, args, input_text, timeout)
            if args[:2] == ["pr", "view"] and rc == 0:
                data = json.loads(out_s)
                if mode[0] == "MISSING":
                    data.pop("mergeable", None)
                else:
                    data["mergeable"] = mode[0]
                out_s = json.dumps(data)
            return rc, out_s, err_s

        with mock.patch.object(self.runner.__class__, "__call__", custom_call):
            # 1) Cold: UNKNOWN допустим.
            code, cold = self.poll()
            self.assertEqual((code, cold["fresh"], cold["prs"][0]["mergeable"]), (0, True, "UNKNOWN"))

            # 2) Warm (TTL истёк): UNKNOWN допустим.
            self.now += timedelta(seconds=31)
            code, warm = self.poll()
            self.assertEqual((code, warm["fresh"], warm["prs"][0]["mergeable"]), (0, True, "UNKNOWN"))

            # 3) Warm (TTL истёк): отсутствующий или невалидный mergeable не перезаписывает кэш.
            for bad in ("MISSING", None, "BOGUS"):
                mode[0] = bad
                self.now += timedelta(seconds=31)
                code, stale = self.poll()
                self.assertEqual((code, stale["fresh"], stale["stale"]), (0, False, True))
                self.assertEqual(stale["prs"][0]["mergeable"], "UNKNOWN")

            # 4) Cold (без кэша): отсутствующий или невалидный mergeable даёт код 2 без создания кэша.
            self.path.unlink()
            for bad in ("MISSING", None, "BOGUS"):
                mode[0] = bad
                code, err = self.poll()
                self.assertEqual(code, 2, err)
                self.assertFalse(self.path.exists())


# =========================================================================== представительная фикстура
# Сервер GitHub на уровне `gh`: REST `gh api -i` с ETag и `304 Not Modified`, пагинация с `Link`,
# `gh pr view` и `gh api graphql`. Масштаб — очередь разработки на 16.12.2026 с запасом:
# 1450 номеров issues и PR (15 страниц), 24 открытых PR в двух репозиториях, 36 числовых клеймов,
# 2 надгробия и 1 нечисловой ref клейма, чекпоинты, 130 check-runs у одного PR (2 страницы),
# 120 комментариев у одной issue (2 страницы), зоны с несливаемыми файлами Unity.

DEV, BASE = "org/dev", "org/base"
SIM_CFG = snap.lib.load_config()
SIM_CFG.update(queue_repo=DEV, repos={"development": DEV, "base": BASE},
               required_checks={DEV: ["checks / python"], BASE: []})
HOLDERS = ("o-e-lytvynskyi", "cl4uneck", "Serafym-lab")
LETTERS = {"o-e-lytvynskyi": "O", "cl4uneck": "C", "Serafym-lab": "S"}
SIM_HUMANS = frozenset(h.lower() for h in HOLDERS)
SIM_ISSUES, SIM_DEV_PRS, SIM_BASE_PRS, SIM_CLAIMS = 1450, 18, 6, 36
# Пределы обращений на этой фикстуре (SW-QUEUE-SNAPSHOT-RATE). REST «billable» — запросы, которые
# расходуют основной лимит (ответы 304 не расходуют). Меняются только вместе с измерением в PR.
BUDGET_COLD = {"rest": 216, "rest_billable": 216, "graphql": 24}
BUDGET_WARM = {"rest": 178, "rest_billable": 0, "graphql": 2}


def _sha(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _task_body(n: int, files: list[str]) -> str:
    meta = {"id": f"T-{n}", "depends_on": [], "files": files, "unity_editor": False,
            "repo": "development", "role": "build-runner", "size": "S", "for": None}
    return snap.lib.render_marker("task", meta) + "\n\n## Цель\nзадача фикстуры\n"


class GitHubSim:
    """Детерминированный GitHub для измерения расхода API (без сети)."""

    def __init__(self) -> None:
        self.clock = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
        self.counts = {"rest": 0, "rest_304": 0, "graphql": 0}
        self.fail_re: list[re.Pattern[str]] = []
        self.issues: dict[int, dict] = {}
        self.pulls: dict[str, dict[int, dict]] = {DEV: {}, BASE: {}}
        self.reviews: dict[tuple, list] = {}
        self.files: dict[tuple, list] = {}
        self.runs: dict[tuple, list] = {}
        self.statuses: dict[tuple, dict] = {}
        self.activity: dict[tuple, list] = {}
        self.pr_commits: dict[tuple, list] = {}
        self.mergeable: dict[tuple, str] = {}
        self.refs: dict[str, str] = {}
        self.git_commits: dict[str, dict] = {}
        self.comments: dict[int, list] = {}
        self.timelines: dict[int, list] = {}
        self._build()

    # ------------------------------------------------------------------ данные
    def iso(self, minutes: float = 0) -> str:
        return (self.clock - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def touch(self, n: int) -> None:
        self.issues[n]["updated_at"] = self.iso()

    def _issue(self, n: int, labels: list[str], body: str = "", state: str = "open", pr: bool = False) -> None:
        self.issues[n] = {"number": n, "title": f"[T-{n}] задача", "body": body, "state": state,
                          "state_reason": "completed" if state == "closed" else None,
                          "labels": [{"name": x} for x in labels], "assignees": [], "comments": 0,
                          "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-15T00:00:00Z",
                          "closed_at": "2026-12-15T00:00:00Z" if state == "closed" else None}
        if pr:
            self.issues[n]["pull_request"] = {"url": f"https://api.github.com/repos/{DEV}/pulls/{n}"}

    def _open_pr(self, repo: str, n: int, author: str, closes: int | None, files: list[str], runs: int = 3) -> None:
        head = _sha(f"{repo}#{n}@1")
        base = _sha("main@1")
        body = (f"Closes {DEV}#{closes}\n\n" if closes else "") + snap.lib.render_marker(
            "pr", {"task_id": f"T-{closes}", "issue": closes, "session": "s"})
        self.pulls[repo][n] = {"number": n, "title": f"PR {n}", "user": {"login": author}, "draft": False,
                               "head": {"sha": head, "ref": f"task/{n}-x"}, "base": {"sha": base, "ref": "main"},
                               "labels": [], "body": body, "created_at": "2026-12-15T00:00:00Z",
                               "updated_at": "2026-12-15T00:00:00Z", "merged_at": None}
        reviewer = HOLDERS[(HOLDERS.index(author) + 1) % 3]
        self.reviews[(repo, n)] = [{"user": {"login": reviewer}, "state": "APPROVED", "commit_id": head,
                                    "body": "ok", "submitted_at": "2026-12-15T01:00:00Z"}]
        self.files[(repo, n)] = [{"filename": f} for f in files]
        self.runs[(repo, head)] = [{"name": "checks / python", "status": "completed", "conclusion": "success"}] + [
            {"name": f"extra {i}", "status": "completed", "conclusion": "success"} for i in range(runs - 1)]
        self.statuses[(repo, head)] = {"state": "success", "total_count": 1}
        self.activity[(repo, f"task/{n}-x")] = [{"activity_type": "push", "timestamp": "2026-12-15T00:00:00Z",
                                                 "after": head, "ref": f"refs/heads/task/{n}-x"}]
        self.pr_commits[(repo, n)] = [{"oid": head, "authors": [{"login": author}],
                                       "committedDate": "2026-12-15T00:00:00Z"}]
        self.mergeable[(repo, n)] = "MERGEABLE"

    def _claim(self, n: int, holder: str, minutes: float = 30, kind: str = "claim") -> None:
        data = {"issue": n, "task_id": f"T-{n}", "holder": holder, "letter": LETTERS[holder], "session": "s",
                "machine": "m", "vendor": "v", "kind": kind, "repo": "development", "branch": f"task/{n}-x",
                "at": self.iso(minutes), "epoch": 1}
        sha = _sha(f"claim {n} {holder} {self.iso(minutes)} {kind}")
        self.git_commits[sha] = {"sha": sha, "message": snap.lib.render_claim_message(data),
                                 "committer": {"date": self.iso(minutes)}}
        self.refs[f"refs/heads/claim/{n}"] = sha

    def _build(self) -> None:
        dev_prs = range(1400, 1400 + SIM_DEV_PRS)
        claimed = range(1000, 1000 + SIM_CLAIMS)
        for n in range(1, SIM_ISSUES + 1):
            if n in dev_prs:
                self._issue(n, [], pr=True)
            elif n % 3 == 0 and n < 1000:
                self._issue(n, [], state="closed", pr=True)
            elif n in claimed:
                self._issue(n, ["type:task", "status:claimed", "M3", "prio:2", "repo:development"],
                            _task_body(n, ["game/Assets/Scenes/Farm.unity"] if n == 1000 else [f"tools/t{n}.py"]))
            elif 1100 <= n < 1100 + SIM_DEV_PRS:
                self._issue(n, ["type:task", "status:in-review", "M3", "prio:1", "repo:development"],
                            _task_body(n, [f"tools/r{n}.py"]))
            elif 1200 <= n < 1230:
                files = ["game/Assets/Scenes/Farm.unity"] if n == 1200 else (
                    ["game/Assets/Prefabs/Pig.prefab"] if n == 1201 else [f"docs/d{n}.md"])
                self._issue(n, ["type:task", "status:ready", "M3", f"prio:{1 + n % 3}", "repo:development"],
                            _task_body(n, files))
            elif n in (1250, 1251):  # in-review без открытого PR: снимок читает ленту issue
                self._issue(n, ["type:task", "status:in-review", "M3", "repo:development"], _task_body(n, []))
                self.timelines[n] = []
            else:
                self._issue(n, ["type:task"], _task_body(n, []), state="closed")
        for i, n in enumerate(dev_prs):
            files = ["game/Assets/Prefabs/Pig.prefab"] if i == 0 else [f"tools/r{1100 + i}.py", f"tests/t{i}.py"]
            self._open_pr(DEV, n, HOLDERS[i % 3], 1100 + i, files, runs=130 if i == 1 else 3)
        for i in range(SIM_BASE_PRS):
            self._open_pr(BASE, 300 + i, HOLDERS[i % 3], None, [f"research/n{i}.md"])
        for i, n in enumerate(claimed):
            self._claim(n, HOLDERS[i % 3])
            self.comments[n] = []
        self._claim(990, "cl4uneck", kind="released")
        self._claim(991, "Serafym-lab", kind="released")
        self.refs["refs/heads/claim/not-a-number"] = _sha("junk")
        self.comments[1001] = [{"id": i, "user": {"login": "cl4uneck"}, "body": f"заметка {i}",
                                "html_url": f"https://x/c{i}"} for i in range(119)]
        self.comments[1001].append({"id": 999, "user": {"login": "cl4uneck"}, "html_url": "https://x/cp",
                                    "body": snap.lib.render_marker("checkpoint", {"holder": "cl4uneck", "issue": 1001})})
        for n, comments in self.comments.items():
            self.issues[n]["comments"] = len(comments)

    # ------------------------------------------------------------------ изменения между сборами
    def set_labels(self, n: int, labels: list[str]) -> None:
        self.issues[n]["labels"] = [{"name": x} for x in labels]
        self.touch(n)

    def set_check(self, repo: str, n: int, conclusion: str) -> None:
        head = self.pulls[repo][n]["head"]["sha"]
        self.runs[(repo, head)][0] = {"name": "checks / python", "status": "completed", "conclusion": conclusion}

    def add_review(self, repo: str, n: int, user: str, state: str) -> None:
        head = self.pulls[repo][n]["head"]["sha"]
        self.reviews[(repo, n)].append({"user": {"login": user}, "state": state, "commit_id": head,
                                        "body": "", "submitted_at": self.iso()})

    def push(self, repo: str, n: int) -> None:
        pr = self.pulls[repo][n]
        old = pr["head"]["sha"]
        head = _sha(old + "+1")
        pr["head"]["sha"] = head
        pr["updated_at"] = self.iso()
        self.runs[(repo, head)] = [dict(r, status="in_progress", conclusion=None) for r in self.runs[(repo, old)]]
        self.statuses[(repo, head)] = {"state": "pending", "total_count": 1}
        self.pr_commits[(repo, n)].append({"oid": head, "authors": [{"login": "cl4uneck"}],
                                           "committedDate": self.iso()})
        self.activity[(repo, pr["head"]["ref"])].insert(0, {"activity_type": "push", "timestamp": self.iso(),
                                                             "after": head, "ref": "refs/heads/" + pr["head"]["ref"]})

    def land_first_commit(self, repo: str, n: int) -> None:
        """Первый коммит PR попал в базу другим путём (стек PR): голова та же, список короче."""
        self.pr_commits[(repo, n)].pop(0)
        self.pulls[repo][n]["base"]["sha"] = _sha(self.pulls[repo][n]["base"]["sha"] + "+land")

    def merge(self, repo: str, n: int) -> None:
        pr = self.pulls[repo].pop(n)
        base = _sha(pr["base"]["sha"] + "+merge")
        for other in self.pulls[repo].values():
            other["base"]["sha"] = base
        if repo == DEV:
            self.issues[n]["state"] = "closed"
        m = re.search(r"Closes \S+#(\d+)", pr["body"])
        if m:
            closes = int(m.group(1))
            self.issues[closes].update(state="closed", state_reason="completed", closed_at=self.iso())
            self.touch(closes)

    def slice_issue(self) -> int:
        n = max(self.issues) + 1
        self._issue(n, ["type:task", "status:ready", "M3", "prio:1", "repo:development"],
                    _task_body(n, [f"tools/new{n}.py"]))
        self.issues[n]["created_at"] = self.issues[n]["updated_at"] = self.iso()
        return n

    def claim(self, n: int, holder: str) -> None:
        self._claim(n, holder, minutes=0)
        self.set_labels(n, [x["name"] for x in self.issues[n]["labels"] if x["name"] != "status:ready"]
                        + ["status:claimed"])

    # ------------------------------------------------------------------ транспорт `gh`
    def __call__(self, args: list, input_text: str | None = None, timeout: float | None = None):
        args = list(args)
        joined = " ".join(args)
        if any(r.search(joined) for r in self.fail_re):
            return 1, "", "error connecting to api.github.com"
        if args[:2] == ["pr", "view"]:
            self.counts["graphql"] += 1
            repo, n = args[4], int(args[2])
            pr = self.pulls[repo][n]
            data = {"headRefOid": pr["head"]["sha"], "mergeable": self.mergeable[(repo, n)]}
            if "commits" in args[-1]:
                data["commits"] = copy.deepcopy(self.pr_commits[(repo, n)])
            return 0, json.dumps(data), ""
        if args[:2] == ["api", "graphql"]:
            self.counts["graphql"] += 1
            query = next(a[len("query="):] for a in args if a.startswith("query="))
            owner = next(a[len("owner="):] for a in args if a.startswith("owner="))
            name = next(a[len("name="):] for a in args if a.startswith("name="))
            repo = f"{owner}/{name}"
            out = {}
            for alias, n in re.findall(r"(p\d+): pullRequest\(number: (\d+)\)", query):
                pr = self.pulls[repo].get(int(n))
                out[alias] = None if pr is None else {
                    "number": int(n), "headRefOid": pr["head"]["sha"], "baseRefName": pr["base"]["ref"],
                    "baseRefOid": pr["base"]["sha"],
                    "mergeable": self.mergeable[(repo, int(n))],
                    "commits": {"totalCount": len(self.pr_commits[(repo, int(n))])}}
            return 0, json.dumps({"data": {"repository": out}}), ""
        assert args[:4] == ["api", "-i", "-X", "GET"], args
        rest, inm = args[4:], None
        if rest[0] == "-H":
            inm = rest[1].split(": ", 1)[1]
            rest = rest[2:]
        url = urlsplit(rest[0])
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        self.counts["rest"] += 1
        status, body = self.route(url.path, query)
        headers = {"Date": format_datetime(self.clock, usegmt=True)}
        if status == 200 and "page" in query:
            page, per = int(query["page"]), int(query.get("per_page", 30))
            if isinstance(body, list):
                total = len(body)
                body = body[(page - 1) * per: page * per]
                if page * per < total:
                    headers["Link"] = f'<https://api.github.com/{url.path}?page={page + 1}>; rel="next"'
            elif isinstance(body, dict) and "check_runs" in body:
                body = dict(body, check_runs=body["check_runs"][(page - 1) * per: page * per])
        payload = json.dumps(body, sort_keys=True)
        etag = 'W/"' + _sha(url.path + "?" + url.query + payload) + '"'
        if status == 200 and inm == etag:
            self.counts["rest_304"] += 1
            head = "HTTP/2.0 304 Not Modified\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
            return 1, head + "\r\n", "gh: HTTP 304"
        if status == 200:
            headers["ETag"] = etag
        head = f"HTTP/2.0 {status} X\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        return (0 if status < 400 else 1), head + "\r\n" + payload, ""

    def route(self, path: str, q: dict) -> tuple[int, object]:
        m = re.fullmatch(r"repos/([^/]+/[^/]+)/(.*)", path)
        repo, tail = m.group(1), m.group(2)
        if tail == "git/ref/heads/main":
            return 200, {"object": {"sha": "a" * 40}}
        if tail == "commits" and q.get("path") == "tools/session_pr_gate.py":
            return 200, []
        if tail == "issues" and repo == DEV:
            items = [self.issues[n] for n in sorted(self.issues)]
            state = q.get("state", "open")
            if state != "all":
                items = [i for i in items if i["state"] == state]
            if q.get("direction", "desc") != "asc":
                items.reverse()
            return 200, copy.deepcopy(items)
        if tail == "pulls":
            return 200, copy.deepcopy([self.pulls[repo][n] for n in sorted(self.pulls[repo], reverse=True)])
        if (m := re.fullmatch(r"pulls/(\d+)/(reviews|files)", tail)):
            table = self.reviews if m.group(2) == "reviews" else self.files
            return 200, copy.deepcopy(table[(repo, int(m.group(1)))])
        if (m := re.fullmatch(r"commits/([0-9a-f]+)/check-runs", tail)):
            runs = self.runs[(repo, m.group(1))]
            return 200, {"total_count": len(runs), "check_runs": copy.deepcopy(runs)}
        if (m := re.fullmatch(r"commits/([0-9a-f]+)/status", tail)):
            return 200, dict(self.statuses[(repo, m.group(1))])
        if tail == "activity":
            return 200, copy.deepcopy(self.activity.get((repo, q["ref"][len("refs/heads/"):]), []))
        if tail == "git/matching-refs/heads/claim/":
            return 200, [{"ref": r, "object": {"sha": s}} for r, s in sorted(self.refs.items())]
        if (m := re.fullmatch(r"git/commits/([0-9a-f]{40})", tail)):
            return (200, copy.deepcopy(self.git_commits[m.group(1)])) if m.group(1) in self.git_commits else (404, {})
        if (m := re.fullmatch(r"issues/(\d+)/comments", tail)):
            return 200, copy.deepcopy(self.comments.get(int(m.group(1)), []))
        if (m := re.fullmatch(r"issues/(\d+)/timeline", tail)):
            return 200, copy.deepcopy(self.timelines.get(int(m.group(1)), []))
        raise AssertionError(path)


def sim_github(sim: GitHubSim, cache_path: Path | None = None):
    cache = snap.lib.HttpCache(cache_path) if cache_path is not None else None
    return snap.lib.GitHub(DEV, runner=sim, http_cache=cache)


def sim_collect(sim: GitHubSim, cache_path: Path | None = None) -> tuple[dict, dict]:
    gh = sim_github(sim, cache_path)
    args = argparse.Namespace(http_cache=None, no_http_cache=cache_path is None)
    result = queue.collect_live_snapshot(gh, SIM_CFG, args)
    return result, snap.lib.api_budget(gh.stats)


def comparable(snapshot: dict) -> dict:
    out = copy.deepcopy(snapshot)
    out.pop("api", None)
    return out


QUEUE_COMMANDS = (["next", "--handle", "o-e-lytvynskyi", "--max", "6"], ["mine", "--handle", "cl4uneck"],
                  ["review-queue", "--handle", "Serafym-lab"], ["merge-queue", "--handle", "o-e-lytvynskyi"],
                  ["depth"], ["check"], ["index"])


def queue_views(snapshot: dict) -> list:
    with mock.patch.object(queue, "_HUMANS", SIM_HUMANS):
        views = [queue.run(cmd, snapshot=copy.deepcopy(snapshot), cfg=SIM_CFG) for cmd in QUEUE_COMMANDS]
        q = queue.Queue(copy.deepcopy(snapshot), SIM_CFG)
        zones = {n: q.zone_conflict(n, q.active_zone_issues()) for n in sorted(q.issues)
                 if "status:ready" in q.labels(n)}
    return views + [zones]


class RepresentativeBudgetTests(unittest.TestCase):
    """Расход API полного свежего сбора на представительной фикстуре (критерии #1422)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name) / "http-cache.json"
        self.sim = GitHubSim()

    def assert_budget(self, api: dict, budget: dict) -> None:
        for key, limit in budget.items():
            self.assertLessEqual(api[key], limit, (key, api))

    def test_fixture_scale(self):
        full, _ = sim_collect(self.sim)
        self.assertEqual(sum(full["open_pr_counts"].values()), 24)
        self.assertEqual(len(full["claims"]), 36)
        self.assertGreaterEqual(len(self.sim.issues), 1400)
        self.assertEqual([c["issue"] for c in full["claims"]], list(range(1000, 1036)))
        cp = next(c for c in full["claims"] if c["issue"] == 1001)["checkpoint"]
        self.assertEqual(cp["url"], "https://x/cp")  # чекпоинт на второй странице комментариев
        heavy = next(p for p in full["prs"] if p["number"] == 1401)
        self.assertEqual(heavy["checks"]["total"], 130)  # check-runs на двух страницах

    def test_cold_and_warm_budget_and_equivalence(self):
        full, api_plain = sim_collect(self.sim)
        cold, api_cold = sim_collect(self.sim, self.cache)
        warm, api_warm = sim_collect(self.sim, self.cache)
        self.assertEqual(comparable(cold), comparable(full))
        self.assertEqual(comparable(warm), comparable(full))
        self.assertEqual(cold["api"], api_cold)
        self.assert_budget(api_plain, BUDGET_COLD)
        self.assert_budget(api_cold, BUDGET_COLD)
        self.assert_budget(api_warm, BUDGET_WARM)
        self.assertEqual(api_warm["rest_billable"], 0)
        self.assertEqual(api_warm["rest_cache_hits"], SIM_CLAIMS + 2)  # коммиты клеймов по SHA
        self.assertEqual(self.sim.counts["rest"], api_plain["rest"] + api_cold["rest"] + api_warm["rest"])
        self.assertEqual(self.sim.counts["rest_304"], api_warm["rest_not_modified"])
        self.assertEqual(queue_views(warm), queue_views(full))
        self.assertTrue(queue_views(full)[-1][1200])  # зона Unity занята клеймом #1000
        self.assertTrue(queue_views(full)[-1][1201])  # и файлами открытого PR

    def test_changes_visible_in_next_fresh_collection(self):
        stacked = (DEV, 1406)
        self.sim.pr_commits[stacked].insert(0, {"oid": _sha("earlier"), "authors": [{"login": "Serafym-lab"}],
                                                "committedDate": "2026-12-14T00:00:00Z"})
        sim_collect(self.sim, self.cache)
        sim_collect(self.sim, self.cache)
        self.sim.set_labels(1210, ["type:task", "status:blocked", "M3", "repo:development"])  # метки
        self.sim.set_check(DEV, 1402, "failure")                                           # CI
        self.sim.add_review(DEV, 1403, "o-e-lytvynskyi", "CHANGES_REQUESTED")             # ревью
        self.sim.mergeable[(DEV, 1404)] = "CONFLICTING"                                     # mergeability
        self.sim.claim(1211, "Serafym-lab")                                                 # claim
        self.sim._claim(1002, "cl4uneck", minutes=0, kind="released")                       # release (tombstone)
        self.sim.comments[1003].append({"id": 2001, "user": {"login": "o-e-lytvynskyi"},
                                        "html_url": "https://x/cp1003",
                                        "body": snap.lib.render_marker("checkpoint",
                                                                       {"holder": "o-e-lytvynskyi", "issue": 1003})})
        self.sim.merge(DEV, 1405)                                                           # merge
        new = self.sim.slice_issue()                                                        # slicing
        self.sim.push(BASE, 301)                                                            # новая голова
        self.sim.land_first_commit(*stacked)                    # часть коммитов PR попала в базу
        warm, api = sim_collect(self.sim, self.cache)
        full, _ = sim_collect(self.sim)
        self.assertEqual(comparable(warm), comparable(full))
        self.assertEqual(queue_views(warm), queue_views(full))
        issues = {i["number"]: i for i in warm["issues"]}
        prs = {(p["repo"], p["number"]): p for p in warm["prs"]}
        self.assertIn("status:blocked", issues[1210]["labels"])
        self.assertEqual(prs[(DEV, 1402)]["checks"]["state"], "failure")
        self.assertEqual(prs[(DEV, 1403)]["reviews"][-1]["state"], "CHANGES_REQUESTED")
        self.assertEqual(prs[(DEV, 1404)]["mergeable"], "CONFLICTING")
        self.assertIn(1211, [c["issue"] for c in warm["claims"]])
        self.assertNotIn(1002, [c["issue"] for c in warm["claims"]])
        cp1003 = next(c for c in warm["claims"] if c["issue"] == 1003)["checkpoint"]
        self.assertEqual(cp1003["url"], "https://x/cp1003")
        self.assertNotIn((DEV, 1405), prs)
        self.assertEqual(issues[1105]["state"], "closed")
        self.assertIn(new, issues)
        self.assertEqual(prs[(BASE, 301)]["checks"]["state"], "pending")
        self.assertIn("cl4uneck", prs[(BASE, 301)]["commit_authors"])
        self.assertNotIn("Serafym-lab", prs[stacked]["commit_authors"])
        # после изменений платные REST — только изменившиеся ресурсы
        self.assertLess(api["rest_billable"], BUDGET_COLD["rest_billable"] // 4, api)

    def test_network_failure_is_not_fresh_snapshot(self):
        sim_collect(self.sim, self.cache)
        out = Path(self.tmp.name) / "snapshot.json"
        self.sim.fail_re.append(re.compile(r"pulls/1403/reviews"))
        gh = sim_github(self.sim, self.cache)
        code, result = queue.run(["snapshot", "--out", str(out)], gh=gh, cfg=SIM_CFG)
        self.assertEqual(code, 2, result)
        self.assertFalse(out.exists())
        self.sim.fail_re = [re.compile(r"api graphql")]
        code, result = queue.run(["snapshot", "--out", str(out)], gh=sim_github(self.sim, self.cache), cfg=SIM_CFG)
        self.assertEqual(code, 2, result)
        self.sim.fail_re = [re.compile(r"issues/1001/comments")]  # чекпоинт не «пропал», а не прочитан
        code, result = queue.run(["snapshot", "--out", str(out)], gh=sim_github(self.sim, self.cache), cfg=SIM_CFG)
        self.assertEqual(code, 2, result)
        self.assertFalse(out.exists())

    def test_incomplete_pages_fail_closed(self):
        out = Path(self.tmp.name) / "snapshot.json"
        heavy = self.sim.runs[(DEV, self.sim.pulls[DEV][1401]["head"]["sha"])]
        original = self.sim.route

        def short_check_runs(path, q):  # total_count больше, чем отдано страниц
            status, body = original(path, q)
            if path.endswith("/check-runs") and isinstance(body, dict) and body["total_count"] == len(heavy):
                body = dict(body, total_count=len(heavy) + 50)
            return status, body
        self.sim.route = short_check_runs
        code, result = queue.run(["snapshot", "--out", str(out)], gh=sim_github(self.sim), cfg=SIM_CFG)
        self.assertEqual(code, 2, result)
        self.assertIn("check-runs", result["error"])
        self.sim.route = original
        for n in range(SIM_ISSUES + 1, 5100):  # больше 50 страниц: список не обрезается молча
            self.sim._issue(n, [])
        code, result = queue.run(["snapshot", "--out", str(out)], gh=sim_github(self.sim), cfg=SIM_CFG)
        self.assertEqual(code, 2, result)
        self.assertIn("страниц", result["error"])
        self.assertFalse(out.exists())

    def test_stale_or_broken_cache_is_not_served(self):
        sim_collect(self.sim, self.cache)
        data = json.loads(self.cache.read_text(encoding="utf-8"))
        key = next(k for k in data["etags"] if "/pulls/1402/reviews" in k)
        data["etags"][key]["data"] = [{"user": {"login": "forged"}, "state": "APPROVED"}]  # тело устарело
        data["etags"][key]["etag"] = 'W/"old"'
        self.cache.write_text(json.dumps(data), encoding="utf-8")
        warm, _ = sim_collect(self.sim, self.cache)
        full, _ = sim_collect(self.sim)
        self.assertEqual(comparable(warm), comparable(full))
        self.cache.write_text("{broken", encoding="utf-8")  # битый кэш — холодный сбор
        warm, api = sim_collect(self.sim, self.cache)
        self.assertEqual(comparable(warm), comparable(full))
        self.assertEqual(api["rest_not_modified"], 0)

    def test_unsolicited_304_is_an_error(self):
        original = self.sim.__class__.__call__

        def always_304(sim, args, input_text=None, timeout=None):
            if args[:2] == ["api", "-i"] and "/reviews" in args[-1]:
                return 1, "HTTP/2.0 304 Not Modified\r\n\r\n", ""
            return original(sim, args, input_text, timeout)
        gh = snap.lib.GitHub(DEV, runner=lambda a, i=None: always_304(self.sim, a, i),
                             http_cache=snap.lib.HttpCache(self.cache))
        code, result = queue.run(["snapshot"], gh=gh, cfg=SIM_CFG)
        self.assertEqual(code, 2, result)
        self.assertIn("304", result["error"])

    def test_missing_check_runs_key_fails_closed(self):
        out = Path(self.tmp.name) / "snapshot.json"
        original = self.sim.route

        def bad_check_runs(path, q):
            if path.endswith("/check-runs"):
                return 200, {"unexpected": []}
            return original(path, q)

        self.sim.route = bad_check_runs
        code, result = queue.run(["snapshot", "--out", str(out)], gh=sim_github(self.sim), cfg=SIM_CFG)
        self.assertEqual(code, 2, result)
        self.assertIn("check-runs", result["error"])
        self.assertFalse(out.exists())

    def test_poll_fast_ttl_hit_is_not_fresh(self):
        path = Path(self.tmp.name) / "poll.json"
        now = [datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)]
        poll = lambda: snap.run(["poll-fast", "--cache-path", str(path), "--ttl", "30"],  # noqa: E731
                                runner=self.sim, cfg=SIM_CFG, clock=lambda: now[0])
        code, first = poll()
        self.assertEqual((code, first["fresh"], first["stale"]), (0, True, False))
        self.assertIn("api", first)
        now[0] += timedelta(seconds=5)
        code, cached = poll()
        self.assertEqual((code, cached["fresh"], cached["stale"]), (0, False, False))
        self.assertNotIn("api", cached)

    def test_non_ff_base_sha_shift_invalidates_commit_cache_and_blocks_self_approval(self):
        target = (DEV, 1406)
        pr_obj = self.sim.pulls[DEV][1406]
        author = pr_obj["user"]["login"]
        reviewer = self.sim.reviews[target][0]["user"]["login"]
        other = next(h for h in HOLDERS if h not in (author, reviewer))
        self.sim.pr_commits[target] = [
            {"oid": _sha("commit-a"), "authors": [{"login": other}], "committedDate": "2026-12-14T00:00:00Z"},
            {"oid": pr_obj["head"]["sha"], "authors": [{"login": author}], "committedDate": "2026-12-15T00:00:00Z"},
        ]
        cold, _ = sim_collect(self.sim, self.cache)
        pr_cold = next(p for p in cold["prs"] if (p["repo"], p["number"]) == target)
        with mock.patch.object(queue, "_HUMANS", SIM_HUMANS):
            self.assertEqual(rules.approved_by(pr_cold, SIM_HUMANS), [reviewer])

        # Non-FF сдвиг base.sha при неизменном baseRefName, head и commits.totalCount == 2:
        # состав авторов меняется на ревьюера, прежний кэш не должен допускать self-approval.
        pr_obj["base"]["sha"] = _sha("main-rewritten-b2")
        self.sim.pr_commits[target][0] = {
            "oid": _sha("commit-b-by-reviewer"), "authors": [{"login": reviewer}],
            "committedDate": "2026-12-14T01:00:00Z",
        }
        warm, _ = sim_collect(self.sim, self.cache)
        full, _ = sim_collect(self.sim)
        self.assertEqual(comparable(warm), comparable(full))
        self.assertEqual(queue_views(warm), queue_views(full))
        pr_warm = next(p for p in warm["prs"] if (p["repo"], p["number"]) == target)
        self.assertIn(reviewer, pr_warm["commit_authors"])
        with mock.patch.object(queue, "_HUMANS", SIM_HUMANS):
            self.assertEqual(rules.approved_by(pr_warm, SIM_HUMANS), [])
        mq_warm = [x["pr"] for x in queue_views(warm)[3][1]["prs"] if x["repo"] == DEV]
        self.assertNotIn(1406, mq_warm)

    def test_old_cache_entries_are_not_reused(self):
        target = (DEV, 1406)
        pr_obj = self.sim.pulls[DEV][1406]
        reviewer = self.sim.reviews[target][0]["user"]["login"]
        author = pr_obj["user"]["login"]
        self.sim.pr_commits[target] = [
            {"oid": _sha("c-rev"), "authors": [{"login": reviewer}], "committedDate": "2026-12-14T00:00:00Z"},
            {"oid": pr_obj["head"]["sha"], "authors": [{"login": author}], "committedDate": "2026-12-15T00:00:00Z"},
        ]
        stale_commits = [
            {"oid": _sha("stale"), "authors": [{"login": author}], "committedDate": "2026-12-14T00:00:00Z"},
            {"oid": pr_obj["head"]["sha"], "authors": [{"login": author}], "committedDate": "2026-12-15T00:00:00Z"},
        ]
        legacy_key = f"pr-commits {DEV}#1406 {pr_obj['head']['sha']} {pr_obj['base']['ref']}"
        # 1) Кэш старой версии (version=1) полностью игнорируется.
        self.cache.write_text(json.dumps({
            "version": 1, "etags": {}, "immutable": {legacy_key: stale_commits},
        }), encoding="utf-8")
        warm_v1, api_v1 = sim_collect(self.sim, self.cache)
        full, _ = sim_collect(self.sim)
        self.assertEqual(comparable(warm_v1), comparable(full))
        self.assertEqual(api_v1["graphql"], 24)
        # 2) Даже в кэше текущей версии запись старого формата без base_sha не переиспользуется.
        saved = json.loads(self.cache.read_text(encoding="utf-8"))
        current_key = queue._commits_key(DEV, 1406, pr_obj["head"]["sha"], pr_obj["base"]["ref"], pr_obj["base"]["sha"])
        saved["immutable"].pop(current_key, None)
        saved["immutable"][legacy_key] = stale_commits
        self.cache.write_text(json.dumps(saved), encoding="utf-8")
        warm_legacy, api_legacy = sim_collect(self.sim, self.cache)
        self.assertEqual(comparable(warm_legacy), comparable(full))
        self.assertGreater(api_legacy["graphql"], BUDGET_WARM["graphql"])
        pr_warm = next(p for p in warm_legacy["prs"] if (p["repo"], p["number"]) == target)
        self.assertIn(reviewer, pr_warm["commit_authors"])

    def test_base_race_between_rest_and_graphql_fails_closed(self):
        target = (DEV, 1406)
        pr_obj = self.sim.pulls[DEV][1406]
        reviewer = self.sim.reviews[target][0]["user"]["login"]
        author = pr_obj["user"]["login"]
        other = next(h for h in HOLDERS if h not in (author, reviewer))
        b1 = pr_obj["base"]["sha"]
        b2 = _sha("main-race-b2")
        self.sim.pr_commits[target] = [
            {"oid": _sha("c-other"), "authors": [{"login": other}], "committedDate": "2026-12-14T00:00:00Z"},
            {"oid": pr_obj["head"]["sha"], "authors": [{"login": author}], "committedDate": "2026-12-15T00:00:00Z"},
        ]
        sim_collect(self.sim, self.cache)

        # Гонка между REST /pulls (base.sha=b1) и GraphQL collect_mergeable (baseRefOid=b2).
        orig_call = self.sim.__class__.__call__

        def racing_call(sim, args, input_text=None, timeout=None):
            if args[:2] == ["api", "graphql"]:
                pr_obj["base"]["sha"] = b2
                sim.pr_commits[target][0] = {
                    "oid": _sha("c-rev"), "authors": [{"login": reviewer}], "committedDate": "2026-12-14T01:00:00Z",
                }
            return orig_call(sim, args, input_text, timeout)

        out = Path(self.tmp.name) / "race.json"
        gh_race = snap.lib.GitHub(DEV, runner=lambda a, i=None: racing_call(self.sim, a, i),
                                  http_cache=snap.lib.HttpCache(self.cache))
        code, res = queue.run(["snapshot", "--out", str(out)], gh=gh_race, cfg=SIM_CFG)
        self.assertEqual(code, 2, res)
        self.assertIn("база PR сменилась", res["error"])
        self.assertFalse(out.exists())
        # Кэш для b1 не был отравлен коммитами от b2, а в установившемся состоянии b2 сбор совпадает с --no-http-cache.
        warm_b2, _ = sim_collect(self.sim, self.cache)
        full_b2, _ = sim_collect(self.sim)
        self.assertEqual(comparable(warm_b2), comparable(full_b2))
        self.assertEqual(queue_views(warm_b2), queue_views(full_b2))
        pr_b2 = next(p for p in warm_b2["prs"] if (p["repo"], p["number"]) == target)
        self.assertIn(reviewer, pr_b2["commit_authors"])
        # Гонка по baseRefName тоже завершается fail-closed (текущее состояние b2 уже прогрето в кэше).
        def racing_ref_call(sim, args, input_text=None, timeout=None):
            if args[:2] == ["api", "graphql"] and f"name={DEV.split('/')[1]}" in args:
                pr_obj["base"]["ref"] = "release"
            return orig_call(sim, args, input_text, timeout)

        gh_ref_race = snap.lib.GitHub(DEV, runner=lambda a, i=None: racing_ref_call(self.sim, a, i),
                                      http_cache=snap.lib.HttpCache(self.cache))
        code, res = queue.run(["snapshot"], gh=gh_ref_race, cfg=SIM_CFG)
        self.assertEqual(code, 2, res)
        self.assertIn("база PR сменилась", res["error"])

    def test_missing_base_fields_do_not_use_stale_cache(self):
        target = (DEV, 1406)
        pr_obj = self.sim.pulls[DEV][1406]
        reviewer = self.sim.reviews[target][0]["user"]["login"]
        author = pr_obj["user"]["login"]
        other = next(h for h in HOLDERS if h not in (author, reviewer))
        self.sim.pr_commits[target] = [
            {"oid": _sha("c-other"), "authors": [{"login": other}], "committedDate": "2026-12-14T00:00:00Z"},
            {"oid": pr_obj["head"]["sha"], "authors": [{"login": author}], "committedDate": "2026-12-15T00:00:00Z"},
        ]
        sim_collect(self.sim, self.cache)

        # 1) Пропуск baseRefOid в GraphQL запрещает использование кэша и добирает свежие коммиты через gh pr view.
        self.sim.pr_commits[target][0] = {
            "oid": _sha("c-rev"), "authors": [{"login": reviewer}], "committedDate": "2026-12-14T01:00:00Z",
        }
        orig_call = self.sim.__class__.__call__

        def graphql_without_base_oid(sim, args, input_text=None, timeout=None):
            rc, out_s, err_s = orig_call(sim, args, input_text, timeout)
            if args[:2] == ["api", "graphql"] and rc == 0:
                payload = json.loads(out_s)
                for node in payload["data"]["repository"].values():
                    if isinstance(node, dict):
                        node.pop("baseRefOid", None)
                out_s = json.dumps(payload)
            return rc, out_s, err_s

        gh_no_oid = snap.lib.GitHub(DEV, runner=lambda a, i=None: graphql_without_base_oid(self.sim, a, i),
                                    http_cache=snap.lib.HttpCache(self.cache))
        snap_no_oid = queue.collect_live_snapshot(gh_no_oid, SIM_CFG, argparse.Namespace(http_cache=None, no_http_cache=False))
        full, _ = sim_collect(self.sim)
        self.assertEqual(comparable(snap_no_oid), comparable(full))
        self.assertEqual(queue_views(snap_no_oid), queue_views(full))

        # 2) Невалидный baseRefOid при наличии REST base.sha отклоняется fail-closed.
        def graphql_bad_base_oid(sim, args, input_text=None, timeout=None):
            rc, out_s, err_s = orig_call(sim, args, input_text, timeout)
            if args[:2] == ["api", "graphql"] and rc == 0:
                payload = json.loads(out_s)
                for node in payload["data"]["repository"].values():
                    if isinstance(node, dict):
                        node["baseRefOid"] = "not-a-sha"
                out_s = json.dumps(payload)
            return rc, out_s, err_s

        gh_bad_oid = snap.lib.GitHub(DEV, runner=lambda a, i=None: graphql_bad_base_oid(self.sim, a, i),
                                     http_cache=snap.lib.HttpCache(self.cache))
        code, res = queue.run(["snapshot"], gh=gh_bad_oid, cfg=SIM_CFG)
        self.assertEqual(code, 2, res)
        self.assertIn("база PR сменилась", res["error"])

        # 3) Пропуск REST base.sha: не падает, не кэширует коммиты и совпадает с --no-http-cache.
        saved_sha = pr_obj["base"].pop("sha")
        try:
            cache2 = Path(self.tmp.name) / "no_base_sha_cache.json"
            warm_no_sha, _ = sim_collect(self.sim, cache2)
            full_no_sha, _ = sim_collect(self.sim)
            self.assertEqual(comparable(warm_no_sha), comparable(full_no_sha))
            imm = json.loads(cache2.read_text(encoding="utf-8"))["immutable"]
            self.assertFalse(any(f"{DEV}#1406" in k for k in imm))
        finally:
            pr_obj["base"]["sha"] = saved_sha

    def test_warm_graphql_missing_or_invalid_mergeable_fails_closed(self):
        sim_collect(self.sim, self.cache)
        orig_call = self.sim.__class__.__call__
        out = Path(self.tmp.name) / "bad_mergeable.json"

        for bad in ("MISSING", None, "", "INVALID", True):
            def bad_graphql(sim, args, input_text=None, timeout=None, bad=bad):
                rc, out_s, err_s = orig_call(sim, args, input_text, timeout)
                if args[:2] == ["api", "graphql"] and rc == 0:
                    payload = json.loads(out_s)
                    node = payload["data"]["repository"].get("p1406")
                    if isinstance(node, dict):
                        if bad == "MISSING":
                            node.pop("mergeable", None)
                        else:
                            node["mergeable"] = bad
                    out_s = json.dumps(payload)
                return rc, out_s, err_s

            gh = snap.lib.GitHub(DEV, runner=lambda a, i=None, fn=bad_graphql: fn(self.sim, a, i),
                                 http_cache=snap.lib.HttpCache(self.cache))
            code, res = queue.run(["snapshot", "--out", str(out)], gh=gh, cfg=SIM_CFG)
            self.assertEqual(code, 2, (bad, res))
            self.assertIn("mergeable", res["error"])
            self.assertFalse(out.exists())

            gh_mq = snap.lib.GitHub(DEV, runner=lambda a, i=None, fn=bad_graphql: fn(self.sim, a, i),
                                    http_cache=snap.lib.HttpCache(self.cache))
            code_mq, res_mq = queue.run(["merge-queue", "--handle", HOLDERS[0]], gh=gh_mq, cfg=SIM_CFG)
            self.assertEqual(code_mq, 2, (bad, res_mq))

    def test_warm_graphql_and_fallback_accept_unknown_mergeable(self):
        sim_collect(self.sim, self.cache)
        self.sim.mergeable[(DEV, 1406)] = "UNKNOWN"
        warm, api_warm = sim_collect(self.sim, self.cache)
        full, _ = sim_collect(self.sim)
        self.assertEqual(comparable(warm), comparable(full))
        self.assertEqual(queue_views(warm), queue_views(full))
        self.assert_budget(api_warm, BUDGET_WARM)
        pr_warm = next(p for p in warm["prs"] if (p["repo"], p["number"]) == (DEV, 1406))
        pr_full = next(p for p in full["prs"] if (p["repo"], p["number"]) == (DEV, 1406))
        self.assertEqual(pr_warm["mergeable"], "UNKNOWN")
        self.assertEqual(pr_full["mergeable"], "UNKNOWN")

    def test_gh_pr_view_fallback_validates_mergeable(self):
        orig_call = self.sim.__class__.__call__
        out = Path(self.tmp.name) / "bad_pr_view.json"
        cold_cache = Path(self.tmp.name) / "cold_pr_view_cache.json"

        # 1) Холодный сбор: пропуск/невалидный mergeable в gh pr view -> код 2 без снимка и без записи в кэш.
        for bad in ("MISSING", None, "BOGUS"):
            def bad_pr_view(sim, args, input_text=None, timeout=None, bad=bad):
                rc, out_s, err_s = orig_call(sim, args, input_text, timeout)
                if args[:2] == ["pr", "view"] and args[2] == "1406" and rc == 0:
                    data = json.loads(out_s)
                    if bad == "MISSING":
                        data.pop("mergeable", None)
                    else:
                        data["mergeable"] = bad
                    out_s = json.dumps(data)
                return rc, out_s, err_s

            gh = snap.lib.GitHub(DEV, runner=lambda a, i=None, fn=bad_pr_view: fn(self.sim, a, i),
                                 http_cache=snap.lib.HttpCache(cold_cache))
            code, res = queue.run(["snapshot", "--out", str(out)], gh=gh, cfg=SIM_CFG)
            self.assertEqual(code, 2, (bad, res))
            self.assertIn("mergeable", res["error"])
            self.assertFalse(out.exists())
            if cold_cache.exists():
                imm = json.loads(cold_cache.read_text(encoding="utf-8"))["immutable"]
                self.assertFalse(any(f"{DEV}#1406" in k for k in imm))

        # 2) Прогретый кэш + прямой вызов collect_review_details с неполным live (без валидного mergeable):
        # кэш не используется, выполняется полный дозапрос gh pr view.
        sim_collect(self.sim, self.cache)
        pr_obj = self.sim.pulls[DEV][1406]
        row = queue._pr_row(DEV, pr_obj)
        self.sim.mergeable[(DEV, 1406)] = "CONFLICTING"
        for bad_live in (
            {"headRefOid": row["head"], "baseRefName": row["base"], "baseRefOid": row["base_sha"],
             "commits_total": len(self.sim.pr_commits[(DEV, 1406)])},
            {"headRefOid": row["head"], "baseRefName": row["base"], "baseRefOid": row["base_sha"],
             "commits_total": len(self.sim.pr_commits[(DEV, 1406)]), "mergeable": None},
            {"headRefOid": row["head"], "baseRefName": row["base"], "baseRefOid": row["base_sha"],
             "commits_total": len(self.sim.pr_commits[(DEV, 1406)]), "mergeable": "INVALID"},
        ):
            gh = sim_github(self.sim, self.cache)
            got = queue.collect_review_details(gh, dict(row), bad_live)
            self.assertEqual(got, "CONFLICTING")
            self.assertEqual(gh.stats["graphql"], 1)

        # 3) Прогретый кэш + fallback из-за отсутствующего baseRefOid при битом gh pr view -> код 2 без снимка.
        def fallback_bad_pr_view(sim, args, input_text=None, timeout=None):
            rc, out_s, err_s = orig_call(sim, args, input_text, timeout)
            if args[:2] == ["api", "graphql"] and rc == 0:
                payload = json.loads(out_s)
                for node in payload["data"]["repository"].values():
                    if isinstance(node, dict):
                        node.pop("baseRefOid", None)
                out_s = json.dumps(payload)
            elif args[:2] == ["pr", "view"] and args[2] == "1406" and rc == 0:
                data = json.loads(out_s)
                data.pop("mergeable", None)
                out_s = json.dumps(data)
            return rc, out_s, err_s

        gh_fb = snap.lib.GitHub(DEV, runner=lambda a, i=None: fallback_bad_pr_view(self.sim, a, i),
                                http_cache=snap.lib.HttpCache(self.cache))
        code_fb, res_fb = queue.run(["snapshot", "--out", str(out)], gh=gh_fb, cfg=SIM_CFG)
        self.assertEqual(code_fb, 2, res_fb)
        self.assertIn("mergeable", res_fb["error"])
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
