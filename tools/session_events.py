"""Append validated schema v2 events to a local session log."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True
import hashlib
import json
import os
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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

    Путь: параметр `path` (флаг `--session-log`), иначе `PIG_SESSION_LOG`. Без пути пропускает событие.
    При ошибке записи сообщает о потере события в stderr и возвращает False. Запись — под
    блокировкой файла, атомарная (tmp + replace); лог поднимается до schema_version 2.
    """
    target = str(path) if path else os.environ.get(SESSION_LOG_ENV)
    if not target:
        try:
            from dev_analytics.hooks import load_active_session_pointer, ensure_active_session
            root = Path(__file__).resolve().parent.parent
            pointer = load_active_session_pointer(root)
            if not pointer and os.environ.get("DEV_ANALYTICS_AUTO_SESSION") == "1":
                pointer = ensure_active_session(root, contributor=event.get("actor"))
            target = pointer.get("session_path") if pointer else None
        except Exception:
            pass
    if not target:
        return False
    try:
        log_path = Path(target)
        if not log_path.is_file():
            print(f"session: лог сессии не найден: {target}", file=sys.stderr)
            return False
        item = dict(event)
        item.setdefault("at", iso(utc_now()))
        validate_event(item)
        with file_lock(log_path):
            data = json.loads(log_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("expected session object")
            data["schema_version"] = max(2, int(data.get("schema_version", 1)))
            events = data.setdefault("swarm_events", [])
            if not isinstance(events, list):
                raise ValueError("invalid swarm_events")
            events.append(item)
            data["swarm_events"] = events
            _atomic_write(log_path, data)
        try:
            root = Path(__file__).resolve().parent.parent
            if os.environ.get("DEV_ANALYTICS_LOCAL_DIR") or (log_path.resolve().is_relative_to(root) and (root / ".git").exists()):
                from dev_analytics.hooks import emit_hook_event, load_active_session_pointer
                pointer = load_active_session_pointer(root) or {}
                fields = {**(item.get("details") or {}), "action": item["type"]}
                if item["type"] == "friction":
                    fields["category"] = fields["kind"]
                emit_hook_event(root, "friction" if item["type"] == "friction" else "swarm_event", fields,
                                source_id="session_logs", occurred_at=item["at"],
                                unique_key=f"{data['session_id']}:swarm:{len(events)-1}",
                                contributor=data.get("contributor"), machine=data.get("machine"), session_id=data.get("session_id"), parent_run_id=pointer.get("parent_run_id"), task_id=item.get("task_id"), issue_id=item.get("issue"), pr_id=item.get("pr"))
        except Exception:
            pass
        return True
    except Exception as exc:  # лог событий не должен ронять тулзу
        print(f"session: emit_event пропущен: событие не записано в {target}: {exc}", file=sys.stderr)
        return False


def make_event(type_: str, repo: str, issue: int | None, task_id: str | None, actor: str,
               machine: str | None, details: dict | None = None, pr: int | None = None,
               at: str | None = None) -> dict:
    return {
        "type": type_, "at": at or iso(utc_now()), "repo": repo, "issue": issue, "pr": pr,
        "task_id": task_id, "actor": actor, "machine": machine, "details": details or {},
    }
