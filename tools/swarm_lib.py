#!/usr/bin/env python3
"""Общая библиотека тулзов роя агентов (см. раздел 5 спецификации роя).

Только stdlib, Python 3.10+. Весь ввод-вывод GitHub идёт через `gh` (subprocess),
который можно подменить параметром `runner` (для тестов).
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True  # не оставлять __pycache__ в tools/: его отвергает проверка целостности tools/merge
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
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
    "friction",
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


# Буква участника: первая буква имени/хэндла (O, C, S). Старая `L` (от удалённой роли) на входе
# принимается как синоним `O`, пишется только `O`. Переопределяется `letter_aliases` в swarm_config.json.
DEFAULT_LETTER_ALIASES = {"L": "O"}


def normalize_letter(value: Any, cfg: dict | None = None) -> Any:
    """Привести букву участника к актуальной (`L` → `O`); не-строки и пустое возвращает как есть."""
    if not isinstance(value, str) or not value:
        return value
    aliases = (cfg or {}).get("letter_aliases", DEFAULT_LETTER_ALIASES)
    return aliases.get(value, value)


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


# Где искать маркер: `task`/`human` — только в первой строке тела, `seed` — в последней
# непустой, `pr` — в любой строке, целиком состоящей из маркера (берётся последняя; не в цитате
# `>` и не в блоке кода: шаблон PR и скилл ставят его в конец, после него идёт подпись).
MARKER_LINE_RULES = {"task": "first", "pr": "own-line", "human": "first", "seed": "last"}
_FENCE_RE = re.compile(r"^\s{0,3}(```|~~~)")


def _own_line_markers(text: str, name: str) -> list[dict]:
    """Маркеры `swarm:<name>` из строк, целиком состоящих из маркера, вне цитат и блоков кода."""
    pat = re.compile(r"^\s*<!--\s*swarm:" + re.escape(name) + r"\s+(\{.*\})\s*-->\s*$")
    out: list[dict] = []
    fence = None
    for raw in text.replace("\r\n", "\n").split("\n"):
        m = _FENCE_RE.match(raw)
        if m:
            fence = None if fence == m.group(1) else (fence or m.group(1))
            continue
        if fence or raw.startswith(("    ", "\t")) or raw.lstrip().startswith(">"):
            continue
        hit = pat.match(raw)
        if hit:
            try:
                data = json.loads(hit.group(1))
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                out.append(data)
    return out


def _marker_line(text: str, line: str) -> str:
    lines = [l for l in text.replace("\r\n", "\n").split("\n") if l.strip()]
    if not lines:
        return ""
    return lines[0] if line == "first" else lines[-1]


def parse_marker(text: str | None, name: str, which: str = "first", line: str | None = "auto") -> dict | None:
    """Найти маркер `swarm:<name>`; `which` — `first` или `last`. Битый JSON пропускается.

    `line`: `first`/`last` — искать только в первой/последней непустой строке; `own-line` — в любой
    строке, целиком состоящей из маркера, вне цитат и блоков кода (берётся последний); `None` — во
    всём тексте; `auto` (по умолчанию) — по `MARKER_LINE_RULES`, для прочих имён — во всём тексте.
    """
    if not text:
        return None
    if line == "auto":
        line = MARKER_LINE_RULES.get(name)
    if line == "own-line":
        found = _own_line_markers(text, name)  # `which` не учитывается: всегда последний
        return found[-1] if found else None
    if line in ("first", "last"):
        text = _marker_line(text, line)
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

def _iso_ok(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


FRICTION_KINDS = ("rule", "tool", "skill", "template", "doc", "env")


def validate_friction_details(details: Any) -> None:
    """`friction`: обязательны kind/where/what; cost_min, fix, issue — по желанию.

    Событие-привязка (`link: true`) связывает группу трений с задачей:
    обязательны kind, where, issue; `what` необязателен.
    """
    if not isinstance(details, dict):
        raise ValueError("событие 'friction': нужен 'details' с kind, where, what")
    link = details.get("link")
    if link is not None and not isinstance(link, bool):
        raise ValueError("событие 'friction': details.link должно быть булевым")
    if details.get("kind") not in FRICTION_KINDS:
        raise ValueError(f"событие 'friction': details.kind — одно из {', '.join(FRICTION_KINDS)}, "
                         f"получено {details.get('kind')!r}")
    required = ("where",) if link else ("where", "what")
    for key in required:
        val = details.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"событие 'friction': details.{key} должно быть непустой строкой")
    what = details.get("what")
    if what is not None and (not isinstance(what, str) or "\n" in what.strip()):
        raise ValueError("событие 'friction': details.what — одна строка")
    cost = details.get("cost_min")
    if cost is not None and (isinstance(cost, bool) or not isinstance(cost, (int, float))):
        raise ValueError("событие 'friction': details.cost_min должно быть числом")
    if details.get("fix") is not None and not isinstance(details["fix"], str):
        raise ValueError("событие 'friction': details.fix должно быть строкой")
    issue = details.get("issue")
    if issue is not None and (isinstance(issue, bool) or not isinstance(issue, int)):
        raise ValueError("событие 'friction': details.issue должно быть целым")
    if link and issue is None:
        raise ValueError("событие 'friction': у привязки (link: true) обязателен details.issue")


def validate_event(event: Any) -> dict:
    """Те же правила, что у `log_session.validate_event`; бросает ValueError."""
    if not isinstance(event, dict):
        raise ValueError(f"событие роя должно быть объектом, получено {type(event).__name__}")
    etype = event.get("type")
    if etype not in EVENT_TYPES:
        raise ValueError(f"неизвестный тип события {etype!r}; допустимо: {', '.join(EVENT_TYPES)}")
    if not _iso_ok(event.get("at")):
        raise ValueError(f"событие {etype!r}: неверное или пустое 'at': {event.get('at')!r}")
    if "details" in event and not isinstance(event["details"], dict):
        raise ValueError(f"событие {etype!r}: 'details' должно быть объектом")
    for key in ("issue", "pr"):
        val = event.get(key)
        if val is not None and (isinstance(val, bool) or not isinstance(val, int)):
            raise ValueError(f"событие {etype!r}: {key!r} должно быть целым или null")
    if etype == "friction":
        validate_friction_details(event.get("details"))
    return event


@contextmanager
def file_lock(target: str | os.PathLike, timeout: float = 30.0):
    """Межпроцессная блокировка по файлу-замку во временном каталоге (рядом с логом ничего не оставляем).

    POSIX — `fcntl.flock`; Windows — `msvcrt.locking` с повтором. Таймаут не фатален:
    по истечении идём дальше без замка (потеря события хуже, чем гонка редких записей).
    """
    digest = hashlib.sha1(str(Path(target).resolve()).encode("utf-8")).hexdigest()[:16]
    lock_path = Path(tempfile.gettempdir()) / f"pig-swarm-{digest}.lock"
    fh = open(lock_path, "a+b")
    locked = False
    try:
        deadline = time.monotonic() + timeout
        if os.name == "nt":
            import msvcrt  # type: ignore[import-not-found]
            fh.seek(0)
            while True:
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        break
                    time.sleep(0.05)
        else:
            import fcntl
            while True:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        break
                    time.sleep(0.02)
        yield
    finally:
        if locked:
            try:
                if os.name == "nt":
                    import msvcrt  # type: ignore[import-not-found]
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def _atomic_write(log_path: Path, data: dict) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=log_path.name + ".", suffix=".tmp", dir=str(log_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        for attempt in range(10):  # на Windows replace может упасть, пока файл открыт читателем
            try:
                os.replace(tmp_name, log_path)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.05)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def emit_event(event: dict, path: str | os.PathLike | None = None) -> bool:
    """Дописать событие роя в `swarm_events` лога сессии.

    Путь: параметр `path` (флаг `--session-log`), иначе `PIG_SESSION_LOG`. Без пути,
    при отсутствии файла или любой ошибке молча пропускает (False). Запись — под
    блокировкой файла, атомарная (tmp + replace); лог поднимается до schema_version 2.
    """
    target = str(path) if path else os.environ.get(SESSION_LOG_ENV)
    if not target:
        return False
    try:
        log_path = Path(target)
        if not log_path.is_file():
            print(f"swarm: лог сессии не найден: {target}", file=sys.stderr)
            return False
        item = dict(event)
        item.setdefault("at", iso(utc_now()))
        validate_event(item)
        with file_lock(log_path):
            data = json.loads(log_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return False
            data["schema_version"] = max(2, int(data.get("schema_version", 1)))
            events = data.get("swarm_events")
            if not isinstance(events, list):
                events = []
            events.append(item)
            data["swarm_events"] = events
            _atomic_write(log_path, data)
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


def local_git_github_token(timeout: float = 10.0) -> str | None:
    """Read the GitHub HTTPS password without prompting or changing the environment."""
    env = os.environ.copy()
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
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
        "authentication required", "bad credentials", "http 401", "requires authentication",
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
                not os.environ.get("GITHUB_TOKEN") and is_gh_auth_error(stderr + "\n" + stdout)):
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


# --------------------------------------------------------------------------- клеймы (общий разбор)

CLAIM_MESSAGE_PREFIX = "swarm-claim "
KIND_RELEASED = "released"  # надгробие: клейм снят, ref остаётся до `reap`


def render_claim_message(data: dict) -> str:
    return CLAIM_MESSAGE_PREFIX + json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def parse_claim_message(message: str | None) -> dict | None:
    if not message or not message.startswith(CLAIM_MESSAGE_PREFIX):
        return None
    try:
        data = json.loads(message[len(CLAIM_MESSAGE_PREFIX):].strip())
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def is_tombstone(data: dict | None) -> bool:
    return bool(data) and data.get("kind") == KIND_RELEASED


def claim_refs(gh: Any, repo: str, prefix: str = "refs/heads/claim/") -> list[tuple[int, str]]:
    """`[(issue, sha)]` по `git/matching-refs` (без пагинации: эндпоинт её игнорирует)."""
    status, data, _ = gh.api("GET", f"repos/{repo}/git/matching-refs/{prefix.removeprefix('refs/')}")
    if status == 404:
        return []
    if status != 200 or not isinstance(data, list):
        raise GitHubError(f"не прочитаны клеймы: HTTP {status}")
    out = []
    for ref in data:
        m = re.fullmatch(re.escape(prefix) + r"(\d+)", ref.get("ref", ""))
        if m:
            out.append((int(m.group(1)), ref["object"]["sha"]))
    return sorted(out)


def live_claim_issues(gh: Any, repo: str, prefix: str = "refs/heads/claim/") -> set[int]:
    """Номера issues с живым клеймом; надгробия `released` клеймом не считаются."""
    live = set()
    for number, sha in claim_refs(gh, repo, prefix):
        try:
            status, commit, _ = gh.api("GET", f"repos/{repo}/git/commits/{sha}")
        except GitHubError:
            status, commit = 0, None
        data = parse_claim_message((commit or {}).get("message")) if status == 200 else None
        if not is_tombstone(data):  # нечитаемый коммит считаем клеймом (консервативно)
            live.add(number)
    return live
