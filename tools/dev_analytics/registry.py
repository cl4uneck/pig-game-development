from __future__ import annotations
import sys
sys.dont_write_bytecode = True

from copy import deepcopy

from . import SCHEMA_VERSION
from .constants import (Availability, CollectionStatus, MANDATORY_FIELDS_BY_EVENT,
                        VISIBILITY_SCOPES, format_utc)
from .storage import read_json, write_json

# Group lines give category and sources. Rows give suffix, Russian title, formula and unit.
_CATALOG = """
historical session_logs
sessions|Сессии|count distinct session_id
tasks|Записи задач|count session.tasks
runs|Запуски агентов|count task.runs
active_time|Затраты времени исполнителей|sum run.active_time_sec|s
skills|Применения навыков|count task.skills_used
tasks github_issues
created|Созданные задачи|distinct task_key created in period
completed|Выполненные задачи|distinct task_key closed as done
active|Активные задачи|distinct task_key in progress at cutoff
blocked|Блокировки|distinct task_key blocked at cutoff
cancelled|Отменённые задачи|distinct cancelled task_key
reopened|Переоткрытые задачи|distinct reopened task_key
abandoned|Брошенные задачи|distinct explicitly abandoned task_key
retries|Повторные попытки|sum max(attempt_count - 1, 0) by task_key
backlog|Динамика очереди|count open tasks by day
distribution|Состав работ|count distinct task_key by type, complexity, direction
age|Возраст открытых задач|cutoff - created_at for open tasks|s
overdue_dependencies|Просроченные зависимости|count tasks with unresolved dependency past due
requirements_changes|Изменения требований|count confirmed scope changes
human_intervention|Задачи с участием человека|distinct task_key requiring human
records|Записи о задачах|count task_event
attempts|Попытки выполнения|distinct (task_key, attempt_id)
time dev_analytics
lead_time|Время до поставки|main_verified_at - created_at for full observations|s
cycle_time|Длительность цикла|done_at - started_at for full observations|s
throughput|Темп выполнения|distinct done task_key / observed days|tasks/day
wip|Работа в процессе|count started unfinished tasks at cutoff
queue|Ожидание назначения|assigned_at - ready_at|s
review|Время ревью|union duration of review intervals|s
blocked|Время блокировок|union duration of blocked intervals|s
rework|Время доработок|union duration of correction intervals|s
ci_wait|Ожидание CI|union duration of CI waits|s
peer_wait|Ожидание участника|union duration of peer waits|s
human_wait|Ожидание решения|union duration of human decision waits|s
main_verification|Подтверждение main|first green main for merged SHA - merged_at|s
active|Активное время|duration of union of work intervals|s
elapsed|Календарное время|max end - min start|s
waiting|Суммарное ожидание|duration of union of wait intervals|s
effort|Трудозатраты|sum duration over all attempts including overlaps|s
milestone github_issues
total|Объём этапа|distinct scoped tasks in milestone
completed|Завершённые задачи этапа|count done tasks in milestone
remaining|Оставшиеся задачи|total - completed
progress|Прогресс по задачам|completed / total|ratio
weighted_progress|Прогресс по оценкам|sum completed estimates / sum estimates|ratio
scope_change|Изменение объёма|current total - baseline total
added|Добавленные задачи|count membership additions after start
removed|Исключённые задачи|count membership removals after start
critical|Критические зависимости|count unresolved edges on longest dependency path
velocity|Скорость закрытия|completed / observed days|tasks/day
blockers|Оставшиеся блокировки|count blocked milestone tasks
burndown|График остатка|remaining by date
burnup|График выполнения|completed and total by date
forecast|Прогноз срока|remaining / sampled daily velocity, p10-p90 if sufficient|days
agent dev_analytics
runs|Число запусков|distinct run_id by actual model and role
success_rate|Успешность запусков|successful runs / finished runs|ratio
first_attempt|Принято сразу|tasks accepted on attempt 1 / resolved tasks|ratio
first_review|Принято на первом ревью|first round approvals / reviewed tasks|ratio
attempts|Попытки на задачу|all attempts / resolved tasks|attempts/task
returns|Возвраты|returned tasks / reviewed tasks|ratio
escalations|Эскалации|escalated attempts / attempts|ratio
technical_errors|Технические ошибки|technical failures / finished runs|ratio
acceptance_time|Время до принятия|accepted_at - first attempt start|s
autonomous|Без вмешательства человека|count accepted tasks with confirmed zero interventions
cost_per_result|Стоимость результата|sum all attempt costs / accepted tasks|USD/task
tokens_per_result|Токены на результат|sum all attempt tokens / accepted tasks|tokens/task
specialization|Успех по специализации|accepted / resolved by model, role, type and complexity|ratio
reasoning|Успех по уровню рассуждения|accepted / resolved by effort, model, type and complexity|ratio
switch_rate|Смена модели или провайдера|changed model or provider / consecutive attempts by task|ratio
reliability|Надёжность провайдера|runs without provider failure / finished by provider|ratio
usage dev_analytics
input|Входные токены|sum reported input|tokens
output|Выходные токены|sum reported output|tokens
cached_input|Токены из кеша|sum cache reads|tokens
cache_write|Запись в кеш|sum cache writes|tokens
reasoning|Токены рассуждения|sum reasoning tokens|tokens
total|Все токены|sum provider totals or disjoint input and output including cache and reasoning once|tokens
requests|Запросы|count distinct request_id
api_equivalent|Эквивалент API|sum disjoint billable quantities * rates at recorded tariff version|USD
actual_cost|Фактические расходы|sum confirmed billed charges|USD
quota_used|Расход квоты|used / limit by provider and window|ratio
quota_remaining|Остаток квоты|remaining / limit by provider and window|ratio
exhaustions|Исчерпание квоты|count transitions to exhausted
rate_limits|Ограничения частоты|count rate limit errors
recovery_wait|Восстановление лимита|restored_at - limited_at|s
provider_switches|Смены провайдера|count consecutive attempts with different provider
wasted_tokens|Токены неудачных попыток|sum total tokens on failed attempts|tokens
wasted_cost|Расходы неудачных попыток|sum billed charges on failed attempts|USD
team dev_analytics
active|Активные исполнители|distinct executors with active intervals
peak|Пиковый параллелизм|max simultaneous runs
mean|Средний параллелизм|sum run durations / observed time|executors
slots|Загрузка слотов|occupied slot seconds / available slot seconds|ratio
idle|Простой при готовой работе|duration of idle intervals with ready tasks by reason|s
delegations|Делегирования|distinct delegated runs
briefs|Подготовка брифов|sum measured briefing durations|s
launch_failures|Неудачные запуски|count failed child starts
reassignments|Переназначения|count task owner changes
duplicates|Дубликаты задач|count confirmed duplicate or repeated tasks
file_conflicts|Конфликты файлов|count file zone overlaps
worktree_conflicts|Конфликты рабочих копий|count recorded worktree conflicts
merge_conflicts|Конфликты слияния|count conflicted merges
worktree_lifetime|Срок жизни рабочей копии|removed_at - created_at|s
unfinished|Незавершённые копии|count worktrees with unfinished tasks
blocking|Взаимные блокировки|union duration of cross-contributor blocks|s
interventions|Ручные вмешательства|count human interventions
interruptions|Остановки сессий|count interrupted sessions
resumes|Возобновления|count session recoveries by outcome
context_loss|Потеря контекста|count explicit context loss events
checkpoints|Контрольные точки|count checkpoint saves and restores by outcome
git git
commits|Коммиты|distinct (repository_id, commit_sha)
files|Изменённые файлы|distinct paths by repository and file kind
additions|Добавленные строки|sum additions by file kind|lines
deletions|Удалённые строки|sum deletions by file kind|lines
modules|Изменения модулей|count commits by module and file kind
reverts|Откаты|count confirmed revert commits
post_merge_fixes|Исправления после слияния|distinct linked corrective commits
churn|Частота правок файла|commits per path / observed days|changes/day
conflicts|Частота конфликтов|conflicted / attempted merges|ratio
pr github
count|Запросы на слияние|distinct (repository_id, pr_id)
size|Размер изменений|additions + deletions by PR and file kind|lines
wait|Ожидание ревью|first review start - review requested|s
duration|Продолжительность ревью|review submitted - review start|s
rounds|Раунды ревью|distinct review rounds per PR
comments|Замечания|distinct comments by category and severity
repeated|Повторные замечания|count recurring confirmed findings
approvals|Одобрения|count approved reviews
returns|Запросы доработок|count changes requested
unmerged|Закрыто без слияния|count closed PR without merged_at
ci github_actions
workflows|Запуски процессов|distinct (repository_id, run_id, attempt)
jobs|Задания|distinct job_id by workflow
checks|Проверки|distinct check_id by outcome and skip reason
duration|Длительность проверки|completed_at - started_at|s
queue|Очередь CI|started_at - queued_at|s
reruns|Перезапуски|count workflow attempts after first
tests|Результаты тестов|count tests by suite and outcome
slow_tests|Медленные тесты|tests exceeding suite p95 duration
flaky|Возможная нестабильность|count tests with differing outcomes on same SHA and environment
errors|Ошибки|distinct errors by signature and cause
incidents|Инциденты|distinct incident_id by signature
repeats|Повторы ошибки|occurrences after first per incident
recovery|Восстановление main|confirmed green main - first failed main|s
build_size|Размер сборки|sum artifact byte sizes per build|bytes
build_time|Время сборки|build finished - started|s
compile_errors|Ошибки компиляции|count compile failures by signature
dependency_errors|Ошибки зависимостей|count dependency failures by signature
environment_errors|Ошибки окружения|count environment failures by signature
tool_errors|Ошибки инструментов|count tool failures by signature
configuration_errors|Ошибки конфигурации|count configuration failures by signature
architecture_errors|Ошибки архитектуры|count architecture failures by signature
meta_guid_errors|Ошибки метаданных|count meta_guid failures by signature
asset_errors|Ошибки ассетов|count asset failures by signature
build_errors|Ошибки сборки|count build failures by signature
quality quality_snapshot
markers|Маркеры долга|count TODO, FIXME, HACK by kind and path
warnings|Предупреждения|count compiler warnings
coverage|Покрытие тестами|covered / instrumented lines|ratio
complexity|Сложность методов и классов|decision points + 1 by method and class|paths
size|Размер методов и классов|source lines per method and class|lines
duplication|Дублирование кода|duplicated / analysed lines|ratio
churn|Изменчивость модулей|distinct changes by module / days|changes/day
defects|Дефекты модулей|confirmed defects per module
repeat_fixes|Повторные исправления|fixes after first per confirmed defect
violations|Нарушения архитектуры|count architecture violations by rule
debt|Распределение долга|open debt items by direction
dependencies|Рост зависимостей|current dependency count - previous snapshot
hotspots|Зоны риска|modules above p90 for both churn and errors
tool dev_analytics
frequency|Использование ресурсов|count calls by name, version, origin and kind
success|Успешное применение|successful / completed calls|ratio
failures|Повторные сбои|count failures after first by signature and tool
unused|Неиспользуемые инструменты|available tools without calls during complete observation
duplicates|Дублирующие инструменты|count confirmed overlapping functions
obsolete|Устаревшие навыки|count deprecated skill versions in use
delays|Задержки инструментов|sum observed call durations by tool|s
blocks|Блокирующие правила|count friction blocks by rule
manual|Повторение ручных операций|count recurring manual operations by friction type
automation|Кандидаты на автоматизацию|repeated manual operations ranked by recorded duration
delta|Изменение успешности|post adoption success rate - comparable baseline|ratio
delivery dev_analytics
connected|Подключение|first connected_at by contributor and source|UTC
delay|Задержка подключения|connected_at - max(rule_effective_at, joined_at)|s
last_sync|Последняя передача|max confirmed_at by contributor and source|UTC
pending|Ожидают отправки|distinct queued event_id without receipt
rejected|Отклонённые события|count rejected_events by reason
open_sessions|Незакрытые сессии|distinct started sessions without finish
completeness|Полнота полей|present mandatory values / applicable mandatory fields|ratio
gaps|Пробелы сбора|expected minus matched records by source, reason and confidence
coverage|Покрытие источников|reporting / expected sources by contributor|ratio
overhead|Накладные расходы|measured collector wall time per operation|ms
cross dev_analytics game_playtest_telemetry
mechanic_cost|Стоимость механики|sum unique attributed attempt costs by mechanic excluding shared costs|USD
mechanic_lead_time|Срок разработки механики|first verified build - first linked task creation|s
performance_regression|Изменения перед регрессией|distinct changes between baseline and regressed builds
balance_delta|Изменение баланса|build win rate - baseline win rate by mechanic|ratio
confirmed_fixes|Подтверждённые исправления|distinct fixes verified in linked playtests
build_stability_delta|Изменение стабильности|crash-free fraction - previous build fraction|ratio
defect_fix_cost|Стоимость исправления|sum unique attributed attempt costs by confirmed defect|USD
module_cost|Стоимость модуля|sum unique costs exclusively attributed to module|USD
milestone_cost|Стоимость этапа|sum unique costs attributed to milestone|USD
rework|Последующие исправления|distinct linked corrective tasks per decision
shared_cost|Общие затраты|sum unique costs with unresolved multiple allocations|USD
"""

_REQUIRED = set("""metric_id metric_version schema_version category title_ru definition formula
source required_sources developed_at merged_at activated_at activated_commit deactivated_at
collection_status measurement_unit accuracy coverage cross_system visibility_scope""".split())


def build_default_registry():
    metrics = []
    for line in _CATALOG.strip().splitlines():
        if "|" not in line:
            category, *sources = line.split()
            continue
        suffix, title, formula, *units = line.split("|")
        historical = category == "historical"
        metric_id = f"{category}.{suffix}"
        for version in ((1, 2) if historical else (1,)):
            estimated = metric_id in {"milestone.forecast", "usage.api_equivalent",
                                      "quality.hotspots", "ci.flaky", "tool.automation"}
            metrics.append(dict(
                metric_id=metric_id, metric_version=version, schema_version=SCHEMA_VERSION,
                category=category, title_ru=title,
                definition=f"{title} ({formula})" + (f", session schema v{version}" if historical else ""),
                formula=formula, source=sources[0], required_sources=list(sources),
                developed_at=None if historical else "2026-12-13T00:00:00Z",
                merged_at=None, activated_at="2026-12-09T00:00:00Z" if historical else None,
                activated_commit=None, deactivated_at=None, first_event_at=None,
                collection_status="historical" if historical else "awaiting_activation",
                measurement_unit=units[0] if units else "count",
                accuracy="estimated" if estimated else "exact", coverage=None,
                cross_system=category == "cross", visibility_scope="team",
            ))
    return dict(schema_version=SCHEMA_VERSION, metrics=metrics,
                mandatory_fields_by_event=deepcopy(MANDATORY_FIELDS_BY_EVENT))


def validate_registry(data):
    if data.get("schema_version") != SCHEMA_VERSION or not isinstance(data.get("metrics"), list):
        raise ValueError("Invalid metric registry")
    seen = set()
    for row in data["metrics"]:
        if missing := _REQUIRED.difference(row):
            raise ValueError(f"Missing fields: {sorted(missing)}")
        key = row["metric_id"], row["metric_version"]
        if not key[0] or type(key[1]) is not int or key[1] < 1 or key in seen:
            raise ValueError(f"Invalid or duplicate metric: {key}")
        seen.add(key)
        CollectionStatus(row["collection_status"])
        Availability(row["accuracy"])
        sources = row["required_sources"]
        if (row["schema_version"] != SCHEMA_VERSION or row["visibility_scope"] not in VISIBILITY_SCOPES
                or not isinstance(sources, list) or row["source"] not in sources
                or (row["cross_system"] and len(set(sources)) < 2)):
            raise ValueError(f"Invalid metric metadata: {key}")
        for field in ("developed_at", "merged_at", "activated_at", "deactivated_at", "first_event_at"):
            if row.get(field) and format_utc(row[field]) != row[field]:
                raise ValueError(f"Expected UTC for {field}")
        if row["collection_status"] in {"active", "historical"} and not row["activated_at"]:
            raise ValueError("Active metric requires a start")
        if row["collection_status"] == "awaiting_activation" and row["activated_at"]:
            raise ValueError("Pending metric already has a start")
    return True


def load_registry(path):
    data = read_json(path, None)
    if data is None:
        raise FileNotFoundError(path)
    validate_registry(data)
    return data


def save_registry(path, data):
    validate_registry(data)
    write_json(path, data)


def get_metric(registry, metric_id, version=None):
    matches = (m for m in registry["metrics"] if m["metric_id"] == metric_id
               and (version is None or m["metric_version"] == version))
    return max(matches, key=lambda m: m["metric_version"], default=None)


def register_new_version(registry, metric_id, new_version, definition_patch, now_utc):
    old = get_metric(registry, metric_id)
    if not old or new_version <= old["metric_version"]:
        raise ValueError("Expected existing metric and increasing version")
    row = deepcopy(old)
    row.update(deepcopy(definition_patch))
    row.update(metric_id=metric_id, metric_version=new_version, developed_at=format_utc(now_utc),
               merged_at=None, activated_at=None, activated_commit=None, first_event_at=None,
               deactivated_at=None, collection_status="awaiting_activation", coverage=None)
    validate_registry({**registry, "metrics": registry["metrics"] + [row]})
    registry["metrics"].append(row)
    return row
