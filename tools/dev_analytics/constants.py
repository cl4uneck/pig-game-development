from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from datetime import datetime, timedelta, timezone, tzinfo
from enum import Enum
try:
    from enum import StrEnum
except ImportError:  # Python < 3.11
    class StrEnum(str, Enum):
        def __str__(self) -> str:
            return str(self.value)
from hashlib import sha256
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PROJECT_ID = "180-days"
DEV_REPO_ID = "cl4uneck/pig-game-development"
BASE_REPO_ID = "cl4uneck/pig-game-base"
MILESTONE_IDS = ("M0", "M1", "M1b", "M2", "M3", "M4", "M5", "M6", "swarm")
MECHANIC_IDS = {f"Р{i}": title for i, title in enumerate((
    "Основа LIVE WEIGHT", "Невозмутимый абсурд", "Рейтинг и ролики смерти",
    "Стилизация", "Камера от первого лица", "Распорядок дня", "Стадии и побег",
    "Угрозы", "Эстафета помёта", "Поколения", "Наследование", "Шорткаты",
    "Сохранения", "Журнал партии", "Модульный ремикс", "Множитель",
    "Память фермы", "Шум и развилки", "Голосование в коопе", "Архитектура коопа",
    "Состав группы", "Спасение и подключение", "Мета-сейв хоста",
    "Одиночная игра", "Сеть Steam", "Арт и звук", "Раскрытие ИИ-контента",
    "Позиционирование и цена", "Название", "Платформы и управление",
    "Локализация", "Этапы выпуска", "Критерий третьего забега",
    "Управление проектом", "Бюджет",
), 1)}


class Availability(StrEnum):
    EXACT = "exact"
    ESTIMATED = "estimated"
    UNAVAILABLE = "unavailable"
    NOT_APPLICABLE = "not_applicable"


class CollectionStatus(StrEnum):
    HISTORICAL = "historical"
    ACTIVE = "active"
    AWAITING_ACTIVATION = "awaiting_activation"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    DEACTIVATED = "deactivated"


class VisibilityScope(StrEnum):
    LOCAL_MACHINE = "local_machine"
    CONTRIBUTOR = "contributor"
    WORKTREE = "worktree"
    REPOSITORY = "repository"
    TEAM = "team"


VISIBILITY_SCOPES = tuple(s.value for s in VisibilityScope)
_COMMON = "event_id schema_version event_type occurred_at received_at source_id contributor"
MANDATORY_FIELDS_BY_EVENT = {
    kind: (_COMMON + " " + fields).split() for kind, fields in {
        "session_start": "session_id machine environment",
        "session_finish": "session_id status",
        "session_publish": "session_id repository_id",
        "task_event": "repository_id task_id status",
        "agent_run": "session_id run_id task_id role model provider status started_at finished_at",
        "swarm_event": "session_id action",
        "git_commit": "repository_id commit_sha",
        "pr_event": "repository_id pr_id action",
        "review_event": "repository_id pr_id state",
        "ci_workflow_run": "repository_id run_id commit_sha status",
        "ci_job": "repository_id run_id job_id status",
        "check_run": "repository_id check_id status",
        "test_result": "test_id status",
        "incident_event": "signature status",
        "quality_snapshot": "repository_id commit_sha",
        "quota_snapshot": "provider remaining",
        "tool_usage": "session_id name status",
        "friction": "session_id category",
        "build_manifest": "build_id game_version commits",
        "playtest_signal": "build_id signal",
    }.items()
}
EVENT_TYPES = tuple(MANDATORY_FIELDS_BY_EVENT)


def parse_utc(value: str | datetime) -> datetime:
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    else:
        dt = value
    if not isinstance(dt, datetime):
        raise ValueError("Expected ISO timestamp")
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def format_utc(value: str | datetime) -> str:
    dt = parse_utc(value)
    precision = "milliseconds" if dt.microsecond else "seconds"
    return dt.isoformat(timespec=precision).replace("+00:00", "Z")


def now_utc() -> str:
    return format_utc(datetime.now(timezone.utc))


def to_local_tz(value, tz_name: str | tzinfo = "Europe/Kyiv", fallback_offset_hours=2):
    try:
        zone = tz_name if isinstance(tz_name, tzinfo) else ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        zone = timezone(timedelta(hours=fallback_offset_hours))
    return parse_utc(value).astimezone(zone)


def make_event_id(source, event_type, repository_id, unique_key, occurred_at):
    key = [source, event_type, repository_id, unique_key, format_utc(occurred_at)]
    return sha256(json.dumps(key, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:32]


def make_scoped_task_key(repository_id, task_or_issue_id):
    if not repository_id or task_or_issue_id in (None, ""):
        raise ValueError("Missing repository or task identifier")
    return f"{repository_id}#{str(task_or_issue_id).removeprefix('#')}"
