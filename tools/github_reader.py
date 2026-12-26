"""Shared GitHub access for identity discovery and passive analytics."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

if __package__:
    from .session_events import utc_now, iso
else:
    from session_events import utc_now, iso

class GitHubError(RuntimeError):
    """Сбой вызова gh (нет gh, сеть, неразобранный ответ)."""


Runner = Callable[[list, "str | None"], "tuple[int, str, str]"]


def local_git_github_token(timeout: float = 10.0) -> str | None:
    """Read the GitHub HTTPS password without prompting or changing the environment."""
    env = os.environ.copy()
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_ASKPASS="", SSH_ASKPASS="")
    try:
        proc = subprocess.run(["git", "credential", "fill"],
                              input="protocol=https\nhost=github.com\n\n",
                              env=env, capture_output=True, text=True,
                              encoding="utf-8", timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode:
        return None
    for line in (proc.stdout or "").splitlines():
        if line.startswith("password=") and line[len("password="):]:
            return line[len("password="):]
    return None


def is_gh_auth_error(text: str) -> bool:
    text = text.lower()
    return any(marker in text for marker in (
        "gh auth login", "not logged into any github hosts", "to get started with github cli",
    ))


def run_gh(args: list[str], input_text: str | None = None,
           timeout: float | None = None) -> tuple[int, str, str]:
    """Run gh and retry once with local Git credentials if authentication is missing."""
    kwargs = dict(input=input_text, capture_output=True, text=True, encoding="utf-8")
    if timeout is not None:
        kwargs["timeout"] = timeout
    try:
        proc = subprocess.run(["gh", *args], **kwargs)
        stdout, stderr = proc.stdout or "", proc.stderr or ""
        if (proc.returncode and not os.environ.get("GH_TOKEN") and
                not os.environ.get("GITHUB_TOKEN") and
                (proc.returncode == 4 or is_gh_auth_error(stderr + "\n" + stdout))):
            token = local_git_github_token()
            if token:
                env = os.environ.copy()
                env["GH_TOKEN"] = token
                proc = subprocess.run(["gh", *args], env=env, **kwargs)
                stdout = (proc.stdout or "").replace(token, "[REDACTED]")
                stderr = (proc.stderr or "").replace(token, "[REDACTED]")
        return proc.returncode, stdout, stderr
    except FileNotFoundError as exc:
        raise GitHubError("gh не найден в PATH") from exc


def _default_runner(args: list, input_text: str | None) -> tuple[int, str, str]:
    return run_gh(args, input_text)


def _parse_http_response(raw: str) -> tuple[int, Any, dict, bool]:
    """Разобрать вывод `gh api -i`: статус-строка, заголовки, тело, признак валидного JSON."""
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
    json_ok = True
    if body:
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            data = {"raw": body}
            json_ok = False
    return status, data, headers, json_ok


def parse_http_response(raw: str) -> tuple[int, Any, dict]:
    """Разобрать вывод `gh api -i`: статус-строка, заголовки, тело."""
    status, data, headers, _ = _parse_http_response(raw)
    return status, data, headers


HTTP_CACHE_ENV = "PIG_GITHUB_HTTP_CACHE"  # путь к файлу кэша; `off` выключает кэш
HTTP_CACHE_VERSION = 2
MAX_PAGES = 50
# Неизменяемые ответы: объект Git адресуется своим SHA, повторный запрос не нужен.
IMMUTABLE_GET_RE = re.compile(r"repos/[^/?]+/[^/?]+/git/commits/[0-9a-f]{40}")


def default_http_cache_path() -> Path:
    if os.name == "nt":
        root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        root = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(root) / "pig-game" / "github-http-cache.json"


class HttpCache:
    """Кэш условных GET-запросов GitHub REST (ETag → `If-None-Match`) и неизменяемых объектов.

    Свежесть подтверждает сервер: тело из кэша отдаётся только на ответ `304 Not Modified`
    к тому же URL. Ответ 304 не расходует основной лимит REST. Неизменяемые записи
    (коммит Git по SHA, список коммитов PR по паре голова SHA / ветка и SHA базы) не устаревают.
    Сетевой сбой, неполный ответ или 304 без сохранённого тела кэшем не подменяются.
    """

    def __init__(self, path: str | os.PathLike | None = None) -> None:
        self.path = Path(path) if path else None
        self.etags: dict[str, dict] = {}
        self.immutable: dict[str, Any] = {}
        self.used: set[str] = set()
        self.dirty = False
        if self.path is not None:
            self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if (not isinstance(data, dict) or type(data.get("version")) is not int
                or data.get("version") != HTTP_CACHE_VERSION
                or not isinstance(data.get("etags"), dict) or not isinstance(data.get("immutable"), dict)):
            return
        self.etags = {k: v for k, v in data["etags"].items()
                      if isinstance(v, dict) and isinstance(v.get("etag"), str) and "data" in v}
        self.immutable = dict(data["immutable"])

    def conditional(self, key: str) -> dict | None:
        entry = self.etags.get(key)
        return entry if entry and entry.get("etag") else None

    def store(self, key: str, etag: str | None, data: Any, headers: dict) -> None:
        self.used.add(key)
        if not etag:
            if self.etags.pop(key, None) is not None:
                self.dirty = True
            return
        self.etags[key] = {"etag": etag, "data": data, "link": headers.get("link", "")}
        self.dirty = True

    def touch(self, key: str) -> None:
        self.used.add(key)

    def get_immutable(self, key: str) -> Any:
        if key in self.immutable:
            self.used.add(key)
        return self.immutable.get(key)

    def put_immutable(self, key: str, value: Any) -> None:
        self.used.add(key)
        self.immutable[key] = value
        self.dirty = True

    def save(self, prune: bool = False) -> None:
        """Записать кэш атомарно. `prune` оставляет только записи, нужные в этом сборе."""
        if self.path is None:
            return
        if prune:
            etags = {k: v for k, v in self.etags.items() if k in self.used}
            immutable = {k: v for k, v in self.immutable.items() if k in self.used}
            self.dirty = self.dirty or len(etags) != len(self.etags) or len(immutable) != len(self.immutable)
            self.etags, self.immutable = etags, immutable
        if not self.dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": HTTP_CACHE_VERSION, "etags": self.etags, "immutable": self.immutable},
                          fh, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        self.dirty = False


def http_cache_from_env(path: str | os.PathLike | None = None, enabled: bool = True) -> HttpCache | None:
    """Кэш для живого сбора: явный путь, иначе `PIG_GITHUB_HTTP_CACHE`, иначе путь по умолчанию."""
    value = str(path) if path else os.environ.get(HTTP_CACHE_ENV, "")
    if not enabled or value.strip().lower() in ("off", "0", "no", "false"):
        return None
    return HttpCache(value or default_http_cache_path())


def new_api_stats() -> dict[str, int]:
    """Счётчики обращений: `rest` — отправленные REST-запросы, из них `rest_not_modified` — ответы 304
    (основной лимит не расходуют); `rest_cache_hits` — неизменяемые ответы из кэша без запроса;
    `graphql` — запросы GraphQL (`gh pr view`, `gh api graphql`); `cli` — прочие команды `gh`."""
    return {"rest": 0, "rest_not_modified": 0, "rest_cache_hits": 0, "graphql": 0, "cli": 0}


def api_budget(stats: dict) -> dict[str, int]:
    """Сводка для отчёта: сколько REST-запросов расходуют лимит."""
    out = dict(stats)
    out["rest_billable"] = stats.get("rest", 0) - stats.get("rest_not_modified", 0)
    return out


class GitHub:
    """Тонкая обёртка над `gh`. `runner(args, input_text) -> (rc, stdout, stderr)`.

    `http_cache` (необязательно) включает условные GET-запросы и неизменяемые ответы; `stats` считает
    обращения REST и GraphQL."""

    def __init__(self, repo: str | None = None, runner: Runner | None = None,
                 http_cache: HttpCache | None = None) -> None:
        self.repo = repo
        self._runner: Runner = runner or _default_runner
        self.last_date: datetime | None = None
        self.http_cache = http_cache
        self.stats = new_api_stats()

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
        cache = self.http_cache if method == "GET" else None
        if cache is not None and IMMUTABLE_GET_RE.fullmatch(path):
            hit = cache.get_immutable("GET " + path)
            if hit is not None:
                self.stats["rest_cache_hits"] += 1
                return 200, json.loads(json.dumps(hit)), {}
        cached = cache.conditional("GET " + path) if cache is not None else None
        if cached is not None:
            args += ["-H", "If-None-Match: " + cached["etag"]]
        args.append(path)
        self.stats["rest"] += 1
        rc, out, err = self._runner(args, stdin)
        if "HTTP/" not in out[:10]:
            raise GitHubError(f"gh api {method} {path}: rc={rc}: {(err or out).strip()[:300]}")
        status, data, headers, json_ok = _parse_http_response(out)
        self._remember_date(headers)
        if status < 300 and rc != 0:
            raise GitHubError(f"gh api {method} {path}: rc={rc} при HTTP {status}: {(err or out).strip()[:300]}")
        if status == 200 and not json_ok:
            raise GitHubError(f"gh api {method} {path}: неполный или не-JSON ответ HTTP 200")
        if status == 304:
            self.stats["rest_not_modified"] += 1
            if cached is None:  # 304 без нашего If-None-Match: тела нет, данные не подменяем
                raise GitHubError(f"gh api {method} {path}: HTTP 304 без сохранённого ответа")
            cache.touch("GET " + path)
            merged = {"link": cached.get("link", "")}
            merged.update({k: v for k, v in headers.items() if k != "link" or v})
            return 200, json.loads(json.dumps(cached["data"])), merged
        if cache is not None and status == 200:
            if IMMUTABLE_GET_RE.fullmatch(path):
                cache.put_immutable("GET " + path, data)
            else:
                cache.store("GET " + path, headers.get("etag"), data, headers)
        return status, data, headers

    def api(self, method: str, path: str, fields: dict | None = None,
            paginate: bool = False) -> tuple[int, Any, dict]:
        """Вернуть `(status, json, headers)`; HTTP-ошибки не бросают исключение.

        С `paginate` страницы идут, пока страница полная или в `Link` есть `rel="next"`.
        Больше `MAX_PAGES` страниц — `GitHubError`: обрезанный список не выдаётся за полный."""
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
            # Полная страница без `next` тоже листается дальше: заголовок `Link` из ответа 304
            # мог устареть, если новые записи начали следующую страницу.
            if len(data) < 100 and 'rel="next"' not in (headers.get("link") or ""):
                return status, merged, headers
            if page >= MAX_PAGES:
                raise GitHubError(f"GET {path}: больше {MAX_PAGES} страниц, ответ неполный")
            page += 1

    def cli(self, *args: str, input_text: str | None = None) -> str:
        graphql = args[:2] in (("pr", "view"), ("pr", "list"), ("issue", "view"), ("issue", "list"),
                               ("api", "graphql"))
        self.stats["graphql" if graphql else "cli"] += 1
        rc, out, err = self._runner(list(args), input_text)
        if rc != 0:
            raise GitHubError(f"gh {' '.join(args)}: rc={rc}: {(err or out).strip()[:300]}")
        return out
