"""In-memory подмена `swarm_lib.GitHub` для тестов тулзов роя (без сети)."""

from __future__ import annotations

import hashlib
import re
import threading
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from urllib.parse import parse_qs, unquote, urlparse

CLAIM_START = datetime(2026, 12, 10, 10, 0, 0, tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeGitHub:
    """Тот же интерфейс, что у `GitHub`: `api`, `now`, `cli`, `repo`.

    Семантика: 422 при создании существующего ref; 422 при PATCH ref с force=false,
    если новый коммит не потомок текущего; управляемые часы (`clock`, `advance`).
    """

    def __init__(self, repo: str = "cl4uneck/pig-game-development") -> None:
        self.repo = repo
        self.clock = CLAIM_START
        self.refs: dict[str, str] = {}
        self.commits: dict[str, dict] = {}
        self.issues: dict[int, dict] = {}
        self.comments: dict[int, list[dict]] = {}
        self.calls: list[tuple[str, str]] = []
        self.cli_calls: list[tuple] = []
        self.failures: list[tuple[str, re.Pattern[str], int]] = []
        self.failures_after: list[list] = []  # [метод, regex, статус, осталось раз]: операция выполняется, ответ — ошибка
        self.hooks: list[list] = []  # [метод, regex, fn(gh), осталось раз]: вызывается ПЕРЕД обработкой запроса
        self.deleted_issues: set[int] = set()  # GET issue -> 410 Gone
        self.pulls: list[dict] = []  # GET repos/<repo>/pulls
        self.comment_author = None  # callable(body) -> login; по умолчанию holder из маркера или "fake-user"
        self.page_size: int | None = None  # если задан, api(paginate=True) листает GET issues страницами
        self._lock = threading.RLock()
        self._counter = 0
        self._comment_id = 1000
        main = self._make_commit("init", "tree-main", [])
        self.refs["refs/heads/main"] = main

    # ------------------------------------------------------------ управление
    def advance(self, hours: float = 0, minutes: float = 0) -> None:
        self.clock += timedelta(hours=hours, minutes=minutes)

    def now(self) -> datetime:
        return self.clock

    def add_issue(self, number: int, title: str = "", body: str = "", labels: list[str] | None = None,
                  state: str = "open", assignees: list[str] | None = None, pull_request: bool = False) -> dict:
        issue = {
            "number": number, "title": title or f"[T{number}] task", "body": body, "state": state,
            "state_reason": "completed" if state == "closed" else None,
            "labels": list(labels or []), "assignees": list(assignees or []),
        }
        if pull_request:
            issue["pull_request"] = {}
        self.issues[number] = issue
        self.comments.setdefault(number, [])
        return issue

    def fail(self, method: str, path_regex: str, status: int = 500) -> None:
        """Все запросы, подходящие под метод и regex пути, будут возвращать `status`."""
        self.failures.append((method.upper(), re.compile(path_regex), status))

    def fail_after(self, method: str, path_regex: str, status: int = 502, times: int = 1) -> None:
        """Запрос ВЫПОЛНЯЕТСЯ, но клиент получает `status` (5xx при реально прошедшей записи)."""
        self.failures_after.append([method.upper(), re.compile(path_regex), status, times])

    def hook(self, method: str, path_regex: str, fn, times: int = 1) -> None:
        """Вызвать `fn(gh)` перед очередным запросом, подходящим под метод и regex (для сценариев гонок)."""
        self.hooks.append([method.upper(), re.compile(path_regex), fn, times])

    def cli(self, *args: str, input_text: str | None = None) -> str:
        self.cli_calls.append(args)
        if args[:2] == ("issue", "list"):  # gh issue list --search '"[ID]" in:title' --json ...
            import json as _json
            term = ""
            if "--search" in args:
                m = re.search(r"(\[[^\]]+\])", args[args.index("--search") + 1])
                term = m.group(1) if m else ""
            return _json.dumps([
                {"number": n, "title": i["title"], "state": i["state"].upper(), "body": i["body"],
                 "labels": [{"name": l} for l in i["labels"]]}
                for n, i in sorted(self.issues.items()) if term in i["title"] and "pull_request" not in i])
        return ""

    # ------------------------------------------------------------ внутреннее
    def _make_commit(self, message: str, tree: str, parents: list[str]) -> str:
        self._counter += 1
        sha = hashlib.sha1(f"{self._counter}|{message}|{tree}|{parents}".encode()).hexdigest()
        self.commits[sha] = {
            "sha": sha, "message": message, "tree": {"sha": tree}, "parents": [{"sha": p} for p in parents],
            "committer": {"date": _iso(self.clock), "name": "fake"},
        }
        return sha

    def _is_ancestor(self, ancestor: str, descendant: str) -> bool:
        seen, stack = set(), [descendant]
        while stack:
            sha = stack.pop()
            if sha == ancestor:
                return True
            if sha in seen:
                continue
            seen.add(sha)
            stack.extend(p["sha"] for p in self.commits.get(sha, {}).get("parents", []))
        return False

    def _headers(self) -> dict:
        return {"date": format_datetime(self.clock, usegmt=True)}

    @staticmethod
    def _label_obj(name: str) -> dict:
        return {"name": name}

    def _issue_json(self, issue: dict) -> dict:
        out = dict(issue)
        out["labels"] = [self._label_obj(n) for n in issue["labels"]]
        out["assignees"] = [{"login": a} for a in issue["assignees"]]
        return out

    def _author_of(self, body: str) -> str:
        if self.comment_author:
            return self.comment_author(body)
        m = re.search(r'"holder":"([^"]+)"', body)
        return m.group(1) if m else "fake-user"

    # ------------------------------------------------------------ API
    def api(self, method: str, path: str, fields: dict | None = None, paginate: bool = False):
        if paginate and self.page_size and method.upper() == "GET":
            merged: list = []
            page = 1
            while True:
                status, data, headers = self.api(method, path, {**(fields or {}), "per_page": self.page_size, "page": page})
                if status != 200 or not isinstance(data, list):
                    return status, data, headers
                merged.extend(data)
                if len(data) < self.page_size:
                    return status, merged, headers
                page += 1
        with self._lock:
            method = method.upper()
            parsed = urlparse(path.lstrip("/"))
            route = unquote(parsed.path)
            query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            if method == "GET" and fields:
                query.update({k: str(v) for k, v in fields.items()})
            self.calls.append((method, route))
            for hook in list(self.hooks):
                if hook[0] == method and hook[1].search(route) and hook[3] > 0:
                    hook[3] -= 1
                    hook[2](self)
            for fmethod, regex, status in self.failures:
                if fmethod == method and regex.search(route):
                    return status, {"message": "injected failure"}, self._headers()
            status, data = self._route(method, route, query, fields or {})
            for fa in self.failures_after:
                if fa[0] == method and fa[1].search(route) and fa[3] > 0:
                    fa[3] -= 1
                    return fa[2], {"message": "injected failure after write"}, self._headers()
            return status, data, self._headers()

    def _route(self, method: str, route: str, query: dict, fields: dict):
        if method == "GET" and route == f"repos/{self.repo}/commits" and query.get("path") == "tools/session_pr_gate.py":
            return 200, []  # The fixture represents main before policy deployment.
        prefix = f"repos/{self.repo}/"
        if not route.startswith(prefix):
            return 404, {"message": "Not Found"}
        r = route[len(prefix):]

        # ---- git refs
        if method == "POST" and r == "git/refs":
            ref, sha = fields["ref"], fields["sha"]
            if ref in self.refs:
                return 422, {"message": "Reference already exists"}
            if sha not in self.commits:
                return 422, {"message": "Object does not exist"}
            self.refs[ref] = sha
            return 201, {"ref": ref, "object": {"sha": sha, "type": "commit"}}
        if method == "GET" and r.startswith("git/ref/"):
            ref = "refs/" + r[len("git/ref/"):]
            if ref not in self.refs:
                return 404, {"message": "Not Found"}
            return 200, {"ref": ref, "object": {"sha": self.refs[ref], "type": "commit"}}
        if method == "PATCH" and r.startswith("git/refs/"):
            ref = "refs/" + r[len("git/refs/"):]
            if ref not in self.refs:
                return 422, {"message": "Reference does not exist"}
            sha = fields["sha"]
            if sha not in self.commits:
                return 422, {"message": "Object does not exist"}
            if not fields.get("force", False) and not self._is_ancestor(self.refs[ref], sha):
                return 422, {"message": "Update is not a fast forward"}
            self.refs[ref] = sha
            return 200, {"ref": ref, "object": {"sha": sha, "type": "commit"}}
        if method == "DELETE" and r.startswith("git/refs/"):
            ref = "refs/" + r[len("git/refs/"):]
            if ref not in self.refs:
                return 422, {"message": "Reference does not exist"}
            del self.refs[ref]
            return 204, None
        if method == "GET" and r.startswith("git/matching-refs/"):
            pref = "refs/" + r[len("git/matching-refs/"):]
            return 200, [{"ref": k, "object": {"sha": v, "type": "commit"}}
                         for k, v in sorted(self.refs.items()) if k.startswith(pref)]
        # ---- git commits
        if method == "POST" and r == "git/commits":
            sha = self._make_commit(fields["message"], fields["tree"], list(fields.get("parents", [])))
            return 201, dict(self.commits[sha])
        if method == "GET" and r.startswith("git/commits/"):
            sha = r[len("git/commits/"):]
            if sha not in self.commits:
                return 404, {"message": "Not Found"}
            return 200, dict(self.commits[sha])

        if method == "GET" and r == "pulls":
            return 200, [dict(p) for p in self.pulls]

        # ---- issues
        m410 = re.fullmatch(r"issues/(\d+)", r)
        if m410 and int(m410.group(1)) in self.deleted_issues:
            return 410, {"message": "This issue was deleted"}
        if method == "GET" and r == "issues":
            want_state = query.get("state", "open")
            want_labels = [l for l in query.get("labels", "").split(",") if l]
            items = [self._issue_json(i) for n, i in sorted(self.issues.items())
                     if (want_state == "all" or i["state"] == want_state)
                     and all(l in i["labels"] for l in want_labels)]
            if "page" in query:
                size = int(query.get("per_page", 30))
                start = (int(query["page"]) - 1) * size
                items = items[start:start + size]
            return 200, items
        if method == "POST" and r == "issues":
            number = max(self.issues, default=0) + 1
            issue = self.add_issue(number, title=fields["title"], body=fields.get("body", ""),
                                   labels=fields.get("labels"))
            out = self._issue_json(issue)
            out["html_url"] = f"https://github.com/{self.repo}/issues/{number}"
            return 201, out
        m = re.fullmatch(r"issues/(\d+)", r)
        if m:
            issue = self.issues.get(int(m.group(1)))
            if issue is None:
                return 404, {"message": "Not Found"}
            if method == "GET":
                return 200, self._issue_json(issue)
            if method == "PATCH":
                for key in ("title", "body", "state", "state_reason"):
                    if key in fields:
                        issue[key] = fields[key]
                if "labels" in fields:
                    issue["labels"] = list(fields["labels"])
                if issue["state"] == "closed" and not issue.get("state_reason"):
                    issue["state_reason"] = "completed"
                return 200, self._issue_json(issue)
        m = re.fullmatch(r"issues/(\d+)/(labels|assignees|comments)(?:/(.+))?", r)
        if m:
            num, kind, tail = int(m.group(1)), m.group(2), m.group(3)
            issue = self.issues.get(num)
            if issue is None:
                return 404, {"message": "Not Found"}
            if kind == "labels":
                if method == "POST" and tail is None:
                    for name in fields.get("labels", []):
                        if name not in issue["labels"]:
                            issue["labels"].append(name)
                    return 200, [self._label_obj(n) for n in issue["labels"]]
                if method == "DELETE" and tail:
                    if tail not in issue["labels"]:
                        return 404, {"message": "Label does not exist"}
                    issue["labels"].remove(tail)
                    return 200, [self._label_obj(n) for n in issue["labels"]]
            if kind == "assignees":
                if method == "POST" and tail is None:
                    for name in fields.get("assignees", []):
                        if name not in issue["assignees"]:
                            issue["assignees"].append(name)
                    return 201, self._issue_json(issue)
                if method == "DELETE" and tail is None:
                    for name in fields.get("assignees", []):
                        if name in issue["assignees"]:
                            issue["assignees"].remove(name)
                    return 200, self._issue_json(issue)
            if kind == "comments":
                if method == "POST" and tail is None:
                    self._comment_id += 1
                    comment = {"id": self._comment_id, "body": fields["body"], "created_at": _iso(self.clock),
                               "user": {"login": self._author_of(fields["body"])},
                               "html_url": f"https://github.com/{self.repo}/issues/{num}#issuecomment-{self._comment_id}"}
                    self.comments[num].append(comment)
                    return 201, dict(comment)
                if method == "GET" and tail is None:
                    return 200, [dict(c) for c in self.comments[num]]
        return 404, {"message": f"Not Found (fake): {method} {route}"}
