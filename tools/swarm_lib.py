#!/usr/bin/env python3
"""Общая библиотека тулзов роя агентов (см. раздел 5 спецификации роя).

Только stdlib, Python 3.10+. Весь ввод-вывод GitHub идёт через `gh` (subprocess),
который можно подменить параметром `runner` (для тестов).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "swarm_config.json"
SESSION_LOG_ENV = "PIG_SESSION_LOG"

EVENT_TYPES = (
    "claim", "heartbeat", "release", "takeover", "reap", "checkpoint", "pr_open",
    "review", "return", "merge", "slice", "unblock", "needs_human", "proposal", "stop",
)


# --------------------------------------------------------------------------- время

def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def parse_iso(value: str) -> datetime:
    """Разобрать ISO-8601 (в том числе с суффиксом Z) в aware-datetime (UTC)."""
    text = value.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- конфиг

def load_config(path: str | os.PathLike | None = None) -> dict:
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    with cfg_path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


# --------------------------------------------------------------------------- маркеры

_MARKER_CACHE: dict[str, re.Pattern[str]] = {}


def _marker_re(name: str) -> re.Pattern[str]:
    pat = _MARKER_CACHE.get(name)
    if pat is None:
        pat = re.compile(r"<!--\s*swarm:" + re.escape(name) + r"\s+(\{.*?\})\s*-->", re.DOTALL)
        _MARKER_CACHE[name] = pat
    return pat


def render_marker(name: str, payload: dict) -> str:
    """`<!-- swarm:<name> {json} -->`; кириллица остаётся читаемой, `<`/`>` экранируются."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    body = body.replace("<", "\\u003c").replace(">", "\\u003e")
    return f"<!-- swarm:{name} {body} -->"


def parse_marker(text: str | None, name: str, which: str = "first") -> dict | None:
    """Найти маркер `swarm:<name>`; `which` — `first` или `last`. Битый JSON пропускается."""
    if not text:
        return None
    found: list[dict] = []
    for match in _marker_re(name).finditer(text):
        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            found.append(data)
    if not found:
        return None
    return found[-1] if which == "last" else found[0]


def parse_task_meta(body: str | None) -> dict | None:
    return parse_marker(body, "task")


# --------------------------------------------------------------------------- события

def emit_event(event: dict) -> bool:
    """Дописать событие роя в `swarm_events` лога сессии (`PIG_SESSION_LOG`).

    Без переменной окружения, при отсутствии файла или любой ошибке молча
    пропускает (возвращает False). Запись атомарная: tmp + rename.
    """
    path = os.environ.get(SESSION_LOG_ENV)
    if not path:
        return False
    try:
        log_path = Path(path)
        if not log_path.is_file():
            print(f"swarm: PIG_SESSION_LOG не найден: {path}", file=sys.stderr)
            return False
        data = json.loads(log_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return False
        item = dict(event)
        item.setdefault("at", iso(utc_now()))
        events = data.get("swarm_events")
        if not isinstance(events, list):
            events = []
        events.append(item)
        data["swarm_events"] = events
        fd, tmp_name = tempfile.mkstemp(prefix=log_path.name + ".", suffix=".tmp", dir=str(log_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            os.replace(tmp_name, log_path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return True
    except Exception as exc:  # лог событий не должен ронять тулзу
        print(f"swarm: emit_event пропущен: {exc}", file=sys.stderr)
        return False


def make_event(type_: str, repo: str, issue: int | None, task_id: str | None, actor: str,
               machine: str | None, details: dict | None = None, pr: int | None = None,
               at: str | None = None) -> dict:
    return {
        "type": type_, "at": at or iso(utc_now()), "repo": repo, "issue": issue, "pr": pr,
        "task_id": task_id, "actor": actor, "machine": machine, "details": details or {},
    }


# --------------------------------------------------------------------------- GitHub

class GitHubError(RuntimeError):
    """Сбой вызова gh (нет gh, сеть, неразобранный ответ)."""


Runner = Callable[[list, "str | None"], "tuple[int, str, str]"]


def _default_runner(args: list, input_text: str | None) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(["gh", *args], input=input_text, capture_output=True,
                              text=True, encoding="utf-8")
    except FileNotFoundError as exc:
        raise GitHubError("gh не найден в PATH") from exc
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def parse_http_response(raw: str) -> tuple[int, Any, dict]:
    """Разобрать вывод `gh api -i`: статус-строка, заголовки, тело."""
    text = raw.lstrip("\r\n")
    while True:
        if not text.startswith("HTTP/"):
            raise GitHubError("ответ gh не содержит HTTP-заголовков: " + text[:200])
        m = re.search(r"\r?\n\r?\n", text)
        head, body = (text[:m.start()], text[m.end():]) if m else (text, "")
        if body.startswith("HTTP/"):  # промежуточный ответ (100 Continue, редирект)
            text = body
            continue
        break
    lines = head.splitlines()
    parts = lines[0].split()
    try:
        status = int(parts[1])
    except (IndexError, ValueError) as exc:
        raise GitHubError("не разобрана статус-строка: " + lines[0]) from exc
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            key, _, value = line.partition(":")
            headers[key.strip().lower()] = value.strip()
    body = body.strip()
    data: Any = None
    if body:
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            data = {"raw": body}
    return status, data, headers


class GitHub:
    """Тонкая обёртка над `gh`. `runner(args, input_text) -> (rc, stdout, stderr)`."""

    def __init__(self, repo: str | None = None, runner: Runner | None = None) -> None:
        self.repo = repo
        self._runner: Runner = runner or _default_runner
        self.last_date: datetime | None = None

    # -- время сервера
    def now(self) -> datetime:
        """Время по заголовку `Date` последнего ответа GitHub, иначе локальное UTC."""
        return self.last_date or utc_now()

    def _remember_date(self, headers: dict) -> None:
        value = headers.get("date")
        if value:
            try:
                self.last_date = parsedate_to_datetime(value).astimezone(timezone.utc)
            except (TypeError, ValueError):
                pass

    # -- REST
    def _api_once(self, method: str, path: str, fields: dict | None) -> tuple[int, Any, dict]:
        method = method.upper()
        path = path.lstrip("/")
        args = ["api", "-i", "-X", method]
        stdin: str | None = None
        if fields:
            if method == "GET":
                path += ("&" if "?" in path else "?") + urlencode(fields)
            else:
                stdin = json.dumps(fields, ensure_ascii=False)
                args += ["--input", "-"]
        args.append(path)
        rc, out, err = self._runner(args, stdin)
        if "HTTP/" not in out[:10]:
            raise GitHubError(f"gh api {method} {path}: rc={rc}: {(err or out).strip()[:300]}")
        status, data, headers = parse_http_response(out)
        self._remember_date(headers)
        return status, data, headers

    def api(self, method: str, path: str, fields: dict | None = None,
            paginate: bool = False) -> tuple[int, Any, dict]:
        """Вернуть `(status, json, headers)`; HTTP-ошибки не бросают исключение."""
        if not paginate:
            return self._api_once(method, path, fields)
        merged: list = []
        page = 1
        while True:
            query = dict(fields or {})
            query.update({"per_page": 100, "page": page})
            status, data, headers = self._api_once("GET", path, query)
            if status != 200:
                return status, data, headers
            if not isinstance(data, list):
                return status, data, headers
            merged.extend(data)
            if len(data) < 100 or page >= 50:
                return status, merged, headers
            page += 1

    # -- CLI (`gh issue`, `gh pr`, ...)
    def cli(self, *args: str, input_text: str | None = None) -> str:
        rc, out, err = self._runner(list(args), input_text)
        if rc != 0:
            raise GitHubError(f"gh {' '.join(args)}: rc={rc}: {(err or out).strip()[:300]}")
        return out


# --------------------------------------------------------------------------- помощники для данных GitHub

def label_names(issue: dict) -> list[str]:
    return [(l["name"] if isinstance(l, dict) else str(l)) for l in issue.get("labels") or []]


def assignee_logins(issue: dict) -> list[str]:
    return [(a["login"] if isinstance(a, dict) else str(a)) for a in issue.get("assignees") or []]
