# Реестр метрик и методика активации

| | |
|---|---|
| Источник истины | [`logs/analytics/metric-registry.json`](../../logs/analytics/metric-registry.json) — этот документ с ним согласован и ничего не меняет |
| Схема | `schema_version = 1` для реестра и для каждой строки метрики |
| Объём | 198 строк, 193 уникальных `metric_id`; исторические метрики хранят по две версии схемы сессии (v1 и v2) |
| Код | `tools/dev_analytics/registry.py` (`build_default_registry`, `validate_registry`, `get_metric`, `register_new_version`), `tools/dev_analytics/activation.py` |
| Навигация | [README.md](README.md) · [architecture.md](architecture.md) · [events-and-schemas.md](events-and-schemas.md) · [game-analytics-contract.md](game-analytics-contract.md) · [operations-and-onboarding.md](operations-and-onboarding.md) |

## 1. Поля строки реестра

| Поле | Смысл | Допустимые значения |
|---|---|---|
| `metric_id` | Устойчивый идентификатор `<категория>.<суффикс>` | строка, не меняется никогда |
| `metric_version` | Версия формулы метрики | целое ≥ 1, растёт только вперёд |
| `schema_version` | Версия схемы реестра и события | `1` |
| `category` | Группа метрик | одна из 14 категорий ниже |
| `title_ru` | Русское название | строка |
| `definition` | Определение: название и формула | строка |
| `formula` | Формула расчёта в терминах событий | строка |
| `source` | Основной источник; обязан входить в `required_sources` | `session_logs`, `github_issues`, `github`, `github_actions`, `git`, `quality_snapshot`, `dev_analytics`, `game_playtest_telemetry` |
| `required_sources` | Все обязательные источники; для сквозных метрик — минимум два разных | список |
| `developed_at` | Дата готовности определения (UTC) | ISO-8601 `Z` или `null` |
| `merged_at` | Дата слияния PR с определением (UTC) | `null` до слияния |
| `activated_at` | Дата активации метрики (UTC) | `null` у `awaiting_activation` |
| `activated_commit` | SHA активации | `null` до активации |
| `deactivated_at` | Дата прекращения расчёта (UTC) | `null` |
| `first_event_at` | Первое фактическое событие (UTC) | `null` до первого события |
| `collection_status` | Состояние сбора | `historical`, `active`, `awaiting_activation`, `partial`, `unavailable`, `deactivated` |
| `measurement_unit` | Единица измерения | `count`, `s`, `ratio`, `USD`, `tokens`, `lines`, `tasks/day`, `changes/day`, `attempts/task`, `USD/task`, `tokens/task`, `executors`, `bytes`, `paths`, `ms`, `days`, `UTC` |
| `accuracy` | Достоверность (в тексте заданий называется «точностью») | `exact`, `estimated`, `unavailable`, `not_applicable` |
| `coverage` | Покрытие источника | `null` или доля |
| `cross_system` | Метрика требует двух систем | `true` только для категории `cross` |
| `visibility_scope` | Кому видно | `local_machine`, `contributor`, `worktree`, `repository`, `team` (сейчас везде `team`) |

`validate_registry` отклоняет реестр, если: нет обязательного поля; ключ `(metric_id, metric_version)` повторяется; версия не целое ≥ 1; `collection_status` или `accuracy` вне перечисления; `source` не входит в `required_sources`; у сквозной метрики меньше двух различных источников; дата не в формате UTC; метрика `active`/`historical` без `activated_at`; метрика `awaiting_activation` с уже заполненным `activated_at`.

### 1.1. Сводка по реестру

| Показатель | Значение |
|---|---|
| Категорий | 14 |
| Уникальных `metric_id` | 193 |
| Строк (с версиями схемы) | 198 |
| Точность `exact` | 193 строки |
| Точность `estimated` | 5 строк: `milestone.forecast`, `usage.api_equivalent`, `ci.flaky`, `quality.hotspots`, `tool.automation` |
| `collection_status = historical` | 10 строк (`historical.*`, по две версии) |
| `collection_status = awaiting_activation` | 188 строк |
| `visibility_scope = team` | 198 строк |
| Сквозные (`cross_system = true`) | 11 (`cross.*`) |

Категории и число уникальных метрик: `historical` — 5, `tasks` — 16, `time` — 16, `milestone` — 14, `agent` — 16, `usage` — 17, `team` — 21, `git` — 9, `pr` — 10, `ci` — 24, `quality` — 13, `tool` — 11, `delivery` — 10, `cross` — 11.

## 2. Категории и метрики

В каждой таблице: `metric_id`, русское название, формула, источник, единица, точность. Значения дословно совпадают с реестром. Если у метрики две версии схемы (`v1`/`v2`), строка одна — различается только источник данных сессии.

### 2.1. `historical` — исторические записи логов сессий (источник `session_logs`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `historical.sessions` | Сессии | `count distinct session_id` | `count` | `exact` |
| `historical.tasks` | Записи задач | `count session.tasks` | `count` | `exact` |
| `historical.runs` | Запуски агентов | `count task.runs` | `count` | `exact` |
| `historical.active_time` | Затраты времени исполнителей | `sum run.active_time_sec` | `s` | `exact` |
| `historical.skills` | Применения навыков | `count task.skills_used` | `count` | `exact` |

Состояние `historical`: читаются как есть, задним числом не пересчитываются, `activated_at = 2026-12-09T00:00:00Z`, бэкфилла нет.

### 2.2. `tasks` — задачи (источник `github_issues`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `tasks.created` | Созданные задачи | `distinct task_key created in period` | `count` | `exact` |
| `tasks.completed` | Выполненные задачи | `distinct task_key closed as done` | `count` | `exact` |
| `tasks.active` | Активные задачи | `distinct task_key in progress at cutoff` | `count` | `exact` |
| `tasks.blocked` | Блокировки | `distinct task_key blocked at cutoff` | `count` | `exact` |
| `tasks.cancelled` | Отменённые задачи | `distinct cancelled task_key` | `count` | `exact` |
| `tasks.reopened` | Переоткрытые задачи | `distinct reopened task_key` | `count` | `exact` |
| `tasks.abandoned` | Брошенные задачи | `distinct explicitly abandoned task_key` | `count` | `exact` |
| `tasks.retries` | Повторные попытки | `sum max(attempt_count - 1, 0) by task_key` | `count` | `exact` |
| `tasks.backlog` | Динамика очереди | `count open tasks by day` | `count` | `exact` |
| `tasks.distribution` | Состав работ | `count distinct task_key by type, complexity, direction` | `count` | `exact` |
| `tasks.age` | Возраст открытых задач | `cutoff - created_at for open tasks` | `s` | `exact` |
| `tasks.overdue_dependencies` | Просроченные зависимости | `count tasks with unresolved dependency past due` | `count` | `exact` |
| `tasks.requirements_changes` | Изменения требований | `count confirmed scope changes` | `count` | `exact` |
| `tasks.human_intervention` | Задачи с участием человека | `distinct task_key requiring human` | `count` | `exact` |
| `tasks.records` | Записи о задачах | `count task_event` | `count` | `exact` |
| `tasks.attempts` | Попытки выполнения | `distinct (task_key, attempt_id)` | `count` | `exact` |

### 2.3. `time` — длительности и ожидания (источник `dev_analytics`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `time.lead_time` | Время до поставки | `main_verified_at - created_at for full observations` | `s` | `exact` |
| `time.cycle_time` | Длительность цикла | `done_at - started_at for full observations` | `s` | `exact` |
| `time.throughput` | Темп выполнения | `distinct done task_key / observed days` | `tasks/day` | `exact` |
| `time.wip` | Работа в процессе | `count started unfinished tasks at cutoff` | `count` | `exact` |
| `time.queue` | Ожидание назначения | `assigned_at - ready_at` | `s` | `exact` |
| `time.review` | Время ревью | `union duration of review intervals` | `s` | `exact` |
| `time.blocked` | Время блокировок | `union duration of blocked intervals` | `s` | `exact` |
| `time.rework` | Время доработок | `union duration of correction intervals` | `s` | `exact` |
| `time.ci_wait` | Ожидание CI | `union duration of CI waits` | `s` | `exact` |
| `time.peer_wait` | Ожидание участника | `union duration of peer waits` | `s` | `exact` |
| `time.human_wait` | Ожидание решения | `union duration of human decision waits` | `s` | `exact` |
| `time.main_verification` | Подтверждение main | `first green main for merged SHA - merged_at` | `s` | `exact` |
| `time.active` | Активное время | `duration of union of work intervals` | `s` | `exact` |
| `time.elapsed` | Календарное время | `max end - min start` | `s` | `exact` |
| `time.waiting` | Суммарное ожидание | `duration of union of wait intervals` | `s` | `exact` |
| `time.effort` | Трудозатраты | `sum duration over all attempts including overlaps` | `s` | `exact` |

Метрики «для полных наблюдений» (`lead_time`, `cycle_time`) считаются только по наблюдениям класса `full`; неполные задачи помечаются `incomplete_pre_activation` и в медиану не попадают.

### 2.4. `milestone` — майлстоуны (источник `github_issues`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `milestone.total` | Объём этапа | `distinct scoped tasks in milestone` | `count` | `exact` |
| `milestone.completed` | Завершённые задачи этапа | `count done tasks in milestone` | `count` | `exact` |
| `milestone.remaining` | Оставшиеся задачи | `total - completed` | `count` | `exact` |
| `milestone.progress` | Прогресс по задачам | `completed / total` | `ratio` | `exact` |
| `milestone.weighted_progress` | Прогресс по оценкам | `sum completed estimates / sum estimates` | `ratio` | `exact` |
| `milestone.scope_change` | Изменение объёма | `current total - baseline total` | `count` | `exact` |
| `milestone.added` | Добавленные задачи | `count membership additions after start` | `count` | `exact` |
| `milestone.removed` | Исключённые задачи | `count membership removals after start` | `count` | `exact` |
| `milestone.critical` | Критические зависимости | `count unresolved edges on longest dependency path` | `count` | `exact` |
| `milestone.velocity` | Скорость закрытия | `completed / observed days` | `tasks/day` | `exact` |
| `milestone.blockers` | Оставшиеся блокировки | `count blocked milestone tasks` | `count` | `exact` |
| `milestone.burndown` | График остатка | `remaining by date` | `count` | `exact` |
| `milestone.burnup` | График выполнения | `completed and total by date` | `count` | `exact` |
| `milestone.forecast` | Прогноз срока | `remaining / sampled daily velocity, p10-p90 if sufficient` | `days` | `estimated` |

### 2.5. `agent` — запуски агентов (источник `dev_analytics`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `agent.runs` | Число запусков | `distinct run_id by actual model and role` | `count` | `exact` |
| `agent.success_rate` | Успешность запусков | `successful runs / finished runs` | `ratio` | `exact` |
| `agent.first_attempt` | Принято сразу | `tasks accepted on attempt 1 / resolved tasks` | `ratio` | `exact` |
| `agent.first_review` | Принято на первом ревью | `first round approvals / reviewed tasks` | `ratio` | `exact` |
| `agent.attempts` | Попытки на задачу | `all attempts / resolved tasks` | `attempts/task` | `exact` |
| `agent.returns` | Возвраты | `returned tasks / reviewed tasks` | `ratio` | `exact` |
| `agent.escalations` | Эскалации | `escalated attempts / attempts` | `ratio` | `exact` |
| `agent.technical_errors` | Технические ошибки | `technical failures / finished runs` | `ratio` | `exact` |
| `agent.acceptance_time` | Время до принятия | `accepted_at - first attempt start` | `s` | `exact` |
| `agent.autonomous` | Без вмешательства человека | `count accepted tasks with confirmed zero interventions` | `count` | `exact` |
| `agent.cost_per_result` | Стоимость результата | `sum all attempt costs / accepted tasks` | `USD/task` | `exact` |
| `agent.tokens_per_result` | Токены на результат | `sum all attempt tokens / accepted tasks` | `tokens/task` | `exact` |
| `agent.specialization` | Успех по специализации | `accepted / resolved by model, role, type and complexity` | `ratio` | `exact` |
| `agent.reasoning` | Успех по уровню рассуждения | `accepted / resolved by effort, model, type and complexity` | `ratio` | `exact` |
| `agent.switch_rate` | Смена модели или провайдера | `changed model or provider / consecutive attempts by task` | `ratio` | `exact` |
| `agent.reliability` | Надёжность провайдера | `runs without provider failure / finished by provider` | `ratio` | `exact` |

### 2.6. `usage` — токены, стоимость и квоты (источник `dev_analytics`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `usage.input` | Входные токены | `sum reported input` | `tokens` | `exact` |
| `usage.output` | Выходные токены | `sum reported output` | `tokens` | `exact` |
| `usage.cached_input` | Токены из кеша | `sum cache reads` | `tokens` | `exact` |
| `usage.cache_write` | Запись в кеш | `sum cache writes` | `tokens` | `exact` |
| `usage.reasoning` | Токены рассуждения | `sum reasoning tokens` | `tokens` | `exact` |
| `usage.total` | Все токены | `sum provider totals or disjoint input and output including cache and reasoning once` | `tokens` | `exact` |
| `usage.requests` | Запросы | `count distinct request_id` | `count` | `exact` |
| `usage.api_equivalent` | Эквивалент API | `sum disjoint billable quantities * rates at recorded tariff version` | `USD` | `estimated` |
| `usage.actual_cost` | Фактические расходы | `sum confirmed billed charges` | `USD` | `exact` |
| `usage.quota_used` | Расход квоты | `used / limit by provider and window` | `ratio` | `exact` |
| `usage.quota_remaining` | Остаток квоты | `remaining / limit by provider and window` | `ratio` | `exact` |
| `usage.exhaustions` | Исчерпание квоты | `count transitions to exhausted` | `count` | `exact` |
| `usage.rate_limits` | Ограничения частоты | `count rate limit errors` | `count` | `exact` |
| `usage.recovery_wait` | Восстановление лимита | `restored_at - limited_at` | `s` | `exact` |
| `usage.provider_switches` | Смены провайдера | `count consecutive attempts with different provider` | `count` | `exact` |
| `usage.wasted_tokens` | Токены неудачных попыток | `sum total tokens on failed attempts` | `tokens` | `exact` |
| `usage.wasted_cost` | Расходы неудачных попыток | `sum billed charges on failed attempts` | `USD` | `exact` |

Тарифы для `usage.api_equivalent` берутся из [`tools/pricing.json`](../../tools/pricing.json) и фиксируются по версии тарифа на момент расчёта. `usage.total` никогда не складывает кеш и рассуждения дважды.

### 2.7. `team` — командная работа (источник `dev_analytics`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `team.active` | Активные исполнители | `distinct executors with active intervals` | `count` | `exact` |
| `team.peak` | Пиковый параллелизм | `max simultaneous runs` | `count` | `exact` |
| `team.mean` | Средний параллелизм | `sum run durations / observed time` | `executors` | `exact` |
| `team.slots` | Загрузка слотов | `occupied slot seconds / available slot seconds` | `ratio` | `exact` |
| `team.idle` | Простой при готовой работе | `duration of idle intervals with ready tasks by reason` | `s` | `exact` |
| `team.delegations` | Делегирования | `distinct delegated runs` | `count` | `exact` |
| `team.briefs` | Подготовка брифов | `sum measured briefing durations` | `s` | `exact` |
| `team.launch_failures` | Неудачные запуски | `count failed child starts` | `count` | `exact` |
| `team.reassignments` | Переназначения | `count task owner changes` | `count` | `exact` |
| `team.duplicates` | Дубликаты задач | `count confirmed duplicate or repeated tasks` | `count` | `exact` |
| `team.file_conflicts` | Конфликты файлов | `count file zone overlaps` | `count` | `exact` |
| `team.worktree_conflicts` | Конфликты рабочих копий | `count recorded worktree conflicts` | `count` | `exact` |
| `team.merge_conflicts` | Конфликты слияния | `count conflicted merges` | `count` | `exact` |
| `team.worktree_lifetime` | Срок жизни рабочей копии | `removed_at - created_at` | `s` | `exact` |
| `team.unfinished` | Незавершённые копии | `count worktrees with unfinished tasks` | `count` | `exact` |
| `team.blocking` | Взаимные блокировки | `union duration of cross-contributor blocks` | `s` | `exact` |
| `team.interventions` | Ручные вмешательства | `count human interventions` | `count` | `exact` |
| `team.interruptions` | Остановки сессий | `count interrupted sessions` | `count` | `exact` |
| `team.resumes` | Возобновления | `count session recoveries by outcome` | `count` | `exact` |
| `team.context_loss` | Потеря контекста | `count explicit context loss events` | `count` | `exact` |
| `team.checkpoints` | Контрольные точки | `count checkpoint saves and restores by outcome` | `count` | `exact` |

### 2.8. `git` — история репозиториев (источник `git`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `git.commits` | Коммиты | `distinct (repository_id, commit_sha)` | `count` | `exact` |
| `git.files` | Изменённые файлы | `distinct paths by repository and file kind` | `count` | `exact` |
| `git.additions` | Добавленные строки | `sum additions by file kind` | `lines` | `exact` |
| `git.deletions` | Удалённые строки | `sum deletions by file kind` | `lines` | `exact` |
| `git.modules` | Изменения модулей | `count commits by module and file kind` | `count` | `exact` |
| `git.reverts` | Откаты | `count confirmed revert commits` | `count` | `exact` |
| `git.post_merge_fixes` | Исправления после слияния | `distinct linked corrective commits` | `count` | `exact` |
| `git.churn` | Частота правок файла | `commits per path / observed days` | `changes/day` | `exact` |
| `git.conflicts` | Частота конфликтов | `conflicted / attempted merges` | `ratio` | `exact` |

### 2.9. `pr` — запросы на слияние (источник `github`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `pr.count` | Запросы на слияние | `distinct (repository_id, pr_id)` | `count` | `exact` |
| `pr.size` | Размер изменений | `additions + deletions by PR and file kind` | `lines` | `exact` |
| `pr.wait` | Ожидание ревью | `first review start - review requested` | `s` | `exact` |
| `pr.duration` | Продолжительность ревью | `review submitted - review start` | `s` | `exact` |
| `pr.rounds` | Раунды ревью | `distinct review rounds per PR` | `count` | `exact` |
| `pr.comments` | Замечания | `distinct comments by category and severity` | `count` | `exact` |
| `pr.repeated` | Повторные замечания | `count recurring confirmed findings` | `count` | `exact` |
| `pr.approvals` | Одобрения | `count approved reviews` | `count` | `exact` |
| `pr.returns` | Запросы доработок | `count changes requested` | `count` | `exact` |
| `pr.unmerged` | Закрыто без слияния | `count closed PR without merged_at` | `count` | `exact` |

### 2.10. `ci` — проверки и сборки (источник `github_actions`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `ci.workflows` | Запуски процессов | `distinct (repository_id, run_id, attempt)` | `count` | `exact` |
| `ci.jobs` | Задания | `distinct job_id by workflow` | `count` | `exact` |
| `ci.checks` | Проверки | `distinct check_id by outcome and skip reason` | `count` | `exact` |
| `ci.duration` | Длительность проверки | `completed_at - started_at` | `s` | `exact` |
| `ci.queue` | Очередь CI | `started_at - queued_at` | `s` | `exact` |
| `ci.reruns` | Перезапуски | `count workflow attempts after first` | `count` | `exact` |
| `ci.tests` | Результаты тестов | `count tests by suite and outcome` | `count` | `exact` |
| `ci.slow_tests` | Медленные тесты | `tests exceeding suite p95 duration` | `count` | `exact` |
| `ci.flaky` | Возможная нестабильность | `count tests with differing outcomes on same SHA and environment` | `count` | `estimated` |
| `ci.errors` | Ошибки | `distinct errors by signature and cause` | `count` | `exact` |
| `ci.incidents` | Инциденты | `distinct incident_id by signature` | `count` | `exact` |
| `ci.repeats` | Повторы ошибки | `occurrences after first per incident` | `count` | `exact` |
| `ci.recovery` | Восстановление main | `confirmed green main - first failed main` | `s` | `exact` |
| `ci.build_size` | Размер сборки | `sum artifact byte sizes per build` | `bytes` | `exact` |
| `ci.build_time` | Время сборки | `build finished - started` | `s` | `exact` |
| `ci.compile_errors` | Ошибки компиляции | `count compile failures by signature` | `count` | `exact` |
| `ci.dependency_errors` | Ошибки зависимостей | `count dependency failures by signature` | `count` | `exact` |
| `ci.environment_errors` | Ошибки окружения | `count environment failures by signature` | `count` | `exact` |
| `ci.tool_errors` | Ошибки инструментов | `count tool failures by signature` | `count` | `exact` |
| `ci.configuration_errors` | Ошибки конфигурации | `count configuration failures by signature` | `count` | `exact` |
| `ci.architecture_errors` | Ошибки архитектуры | `count architecture failures by signature` | `count` | `exact` |
| `ci.meta_guid_errors` | Ошибки метаданных | `count meta_guid failures by signature` | `count` | `exact` |
| `ci.asset_errors` | Ошибки ассетов | `count asset failures by signature` | `count` | `exact` |
| `ci.build_errors` | Ошибки сборки | `count build failures by signature` | `count` | `exact` |

### 2.11. `quality` — качество кода (источник `quality_snapshot`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `quality.markers` | Маркеры долга | `count TODO, FIXME, HACK by kind and path` | `count` | `exact` |
| `quality.warnings` | Предупреждения | `count compiler warnings` | `count` | `exact` |
| `quality.coverage` | Покрытие тестами | `covered / instrumented lines` | `ratio` | `exact` |
| `quality.complexity` | Сложность методов и классов | `decision points + 1 by method and class` | `paths` | `exact` |
| `quality.size` | Размер методов и классов | `source lines per method and class` | `lines` | `exact` |
| `quality.duplication` | Дублирование кода | `duplicated / analysed lines` | `ratio` | `exact` |
| `quality.churn` | Изменчивость модулей | `distinct changes by module / days` | `changes/day` | `exact` |
| `quality.defects` | Дефекты модулей | `confirmed defects per module` | `count` | `exact` |
| `quality.repeat_fixes` | Повторные исправления | `fixes after first per confirmed defect` | `count` | `exact` |
| `quality.violations` | Нарушения архитектуры | `count architecture violations by rule` | `count` | `exact` |
| `quality.debt` | Распределение долга | `open debt items by direction` | `count` | `exact` |
| `quality.dependencies` | Рост зависимостей | `current dependency count - previous snapshot` | `count` | `exact` |
| `quality.hotspots` | Зоны риска | `modules above p90 for both churn and errors` | `count` | `estimated` |

### 2.12. `tool` — инструменты и трения (источник `dev_analytics`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `tool.frequency` | Использование ресурсов | `count calls by name, version, origin and kind` | `count` | `exact` |
| `tool.success` | Успешное применение | `successful / completed calls` | `ratio` | `exact` |
| `tool.failures` | Повторные сбои | `count failures after first by signature and tool` | `count` | `exact` |
| `tool.unused` | Неиспользуемые инструменты | `available tools without calls during complete observation` | `count` | `exact` |
| `tool.duplicates` | Дублирующие инструменты | `count confirmed overlapping functions` | `count` | `exact` |
| `tool.obsolete` | Устаревшие навыки | `count deprecated skill versions in use` | `count` | `exact` |
| `tool.delays` | Задержки инструментов | `sum observed call durations by tool` | `s` | `exact` |
| `tool.blocks` | Блокирующие правила | `count friction blocks by rule` | `count` | `exact` |
| `tool.manual` | Повторение ручных операций | `count recurring manual operations by friction type` | `count` | `exact` |
| `tool.automation` | Кандидаты на автоматизацию | `repeated manual operations ranked by recorded duration` | `count` | `estimated` |
| `tool.delta` | Изменение успешности | `post adoption success rate - comparable baseline` | `ratio` | `exact` |

### 2.13. `delivery` — доставка данных (источник `dev_analytics`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `delivery.connected` | Подключение | `first connected_at by contributor and source` | `UTC` | `exact` |
| `delivery.delay` | Задержка подключения | `connected_at - max(rule_effective_at, joined_at)` | `s` | `exact` |
| `delivery.last_sync` | Последняя передача | `max confirmed_at by contributor and source` | `UTC` | `exact` |
| `delivery.pending` | Ожидают отправки | `distinct queued event_id without receipt` | `count` | `exact` |
| `delivery.rejected` | Отклонённые события | `count rejected_events by reason` | `count` | `exact` |
| `delivery.open_sessions` | Незакрытые сессии | `distinct started sessions without finish` | `count` | `exact` |
| `delivery.completeness` | Полнота полей | `present mandatory values / applicable mandatory fields` | `ratio` | `exact` |
| `delivery.gaps` | Пробелы сбора | `expected minus matched records by source, reason and confidence` | `count` | `exact` |
| `delivery.coverage` | Покрытие источников | `reporting / expected sources by contributor` | `ratio` | `exact` |
| `delivery.overhead` | Накладные расходы | `measured collector wall time per operation` | `ms` | `exact` |

### 2.14. `cross` — связь с игровой аналитикой (источники `dev_analytics` + `game_playtest_telemetry`)

| metric_id | Название | Формула | Единица | Точность |
|---|---|---|---|---|
| `cross.mechanic_cost` | Стоимость механики | `sum unique attributed attempt costs by mechanic excluding shared costs` | `USD` | `exact` |
| `cross.mechanic_lead_time` | Срок разработки механики | `first verified build - first linked task creation` | `s` | `exact` |
| `cross.performance_regression` | Изменения перед регрессией | `distinct changes between baseline and regressed builds` | `count` | `exact` |
| `cross.balance_delta` | Изменение баланса | `build win rate - baseline win rate by mechanic` | `ratio` | `exact` |
| `cross.confirmed_fixes` | Подтверждённые исправления | `distinct fixes verified in linked playtests` | `count` | `exact` |
| `cross.build_stability_delta` | Изменение стабильности | `crash-free fraction - previous build fraction` | `ratio` | `exact` |
| `cross.defect_fix_cost` | Стоимость исправления | `sum unique attributed attempt costs by confirmed defect` | `USD` | `exact` |
| `cross.module_cost` | Стоимость модуля | `sum unique costs exclusively attributed to module` | `USD` | `exact` |
| `cross.milestone_cost` | Стоимость этапа | `sum unique costs attributed to milestone` | `USD` | `exact` |
| `cross.rework` | Последующие исправления | `distinct linked corrective tasks per decision` | `count` | `exact` |
| `cross.shared_cost` | Общие затраты | `sum unique costs with unresolved multiple allocations` | `USD` | `exact` |

Все сквозные метрики пока `unavailable`: второго источника (телеметрия M2/M3) ещё нет. Правила связи — [game-analytics-contract.md](game-analytics-contract.md).

## 3. Методика активации и версионирования

### 3.1. Четыре раздельные даты

| Дата | Что фиксирует | Кто пишет |
|---|---|---|
| `developed_at` | Определение метрики готово (появилась строка реестра) | PR с реестром |
| `merged_at` | PR с определением слит в `main` | PR (проставляется при слиянии) |
| `activated_at` | Фактическая активация у участника/машины | `activation.activate_metric` / `activate_source` |
| `first_event_at` | Первое производственное событие, попавшее в расчёт | Сборщик при первом событии |

Ни одна дата не подменяет другую. В отчётах рядом со значением указывается, по какой дате считалось начало отсчёта. Для метрик с несколькими обязательными источниками действует **правило позднейшей активации**: начало отсчёта — `max` из даты активации метрики и дат активации всех `required_sources` (`activation.effective_metric_start`); если хотя бы один источник не активирован, метрика остаётся `unavailable` с причиной `missing_sources`.

### 3.2. Бэкфилла нет

До даты активации метрика не считается задним числом. Для событий старше начала отсчёта `is_event_eligible` возвращает `pre_activation`. Исторические записи (логи сессий, ретро, исследования) не переписываются — читаются отдельно как категория `historical.*` с собственной датой `2026-12-09T00:00:00Z`.

### 3.3. Время в UTC, отображение локальное

`occurred_at`, `received_at` и все поля `*_at` хранятся в UTC (`format_utc`, формат `...Z`, миллисекунды только при их наличии). Локальное время — исключительно отображение (`to_local_tz`, таймзона по умолчанию `Europe/Kyiv`, при отсутствии данных часового пояса запасное смещение +2). Отчёты и дашборд печатают локальное время рядом с пометкой пояса.

### 3.4. Запоздавшие события

Событие, доставленное позже своего `occurred_at`, всё равно считается по своему `occurred_at` — метрика за прошлый период может вырасти. Поэтому отчёт всегда содержит отметку «по состоянию на» (время сборки) и `delivery.last_sync`. Запоздавшие события не переписывают ранее опубликованные отчёты: они только уменьшают будущий пробел.

### 3.5. Неполные задачи из периода до активации

`activation.classify_task_observation` присваивает наблюдению задачи один из классов:

| Класс | Условие | Участие в метриках |
|---|---|---|
| `full` | Задача создана после начала отсчёта и (если закрыта) закрыта после него | Все метрики |
| `incomplete_pre_activation` | Задача создана до начала отсчёта, но закрыта после | Только метрики потока; интервальные метрики её пропускают |
| `pre_activation_excluded` | Задача закрыта до начала отсчёта либо начала отсчёта нет | Не участвует |

Исключение задач в метриках `time.lead_time` и `time.cycle_time` обязательно: иначе медиана смещается вниз, а «отсутствие данных» маскируется под быстрый результат.

### 3.6. Новая метрика

1. Добавить определение в реестр PR-ом (категория, `metric_id`, `title_ru`, `definition`, `formula`, `source`, `required_sources`, `measurement_unit`, `accuracy`, `visibility_scope`).
2. Строка создаётся с `collection_status = awaiting_activation`, `merged_at = null`, `activated_at = null`.
3. После слияния метрика активируется обычным путём (см. [operations-and-onboarding.md](operations-and-onboarding.md)) — иначе останется `unavailable`.

### 3.7. Новая версия метрики

Изменение формулы, знаменателя или источника затрагивает смысл значения — значит, нужна новая версия:

1. Вызвать `registry.register_new_version(registry, metric_id, new_version, definition_patch, now_utc)`. Функция требует существующую метрику и строго возрастающий номер версии, копирует текущее определение, применяет патч и обнуляет служебные поля: `developed_at` = сейчас, `merged_at` = `null`, `activated_at` = `null`, `activated_commit` = `null`, `first_event_at` = `null`, `deactivated_at` = `null`, `collection_status = awaiting_activation`, `coverage = null`.
2. Старая версия не пересчитывается молча. Если её расчёт прекращён, ей ставится `deactivated_at`; события после этой даты получают причину `deactivated`.
3. Ряды разных версий не склеиваются в одном графике: дашборд и отчёты показывают версию рядом со значением.

Активация версии выполняется той же командой, что и первичная:

```bash
python3 tools/dev_analytics.py activate
```

Реестр вручную при этом не правится: `activation.activate_metric` обновляет `activation-state.json` и не переписывает формулы; правка строки реестра — только отдельным PR.

### 3.8. Деактивация и «нет данных»

- `deactivated_at` прекращает расчёт с указанного момента; прошлые значения сохраняют статус `deactivated`.
- `unavailable` — нормальное значение. Причины: `awaiting_activation`, `missing_sources`, `source_not_enrolled`, `source_not_active`, `source_deactivated`, `pre_activation`, `non_production`, `missing_event_time`, `invalid_event_time`.
- `not_applicable` — метрика неприменима к конкретной задаче или прогону (например, `ci.*` к задаче без проверок).
- Подстановка `0` вместо `unavailable` и `not_applicable` считается дефектом сбора и фиксируется в `delivery.rejected`.

### 3.9. Версионирование схемы

`schema_version = 1` версионирует реестр и конверт события одновременно. Смена схемы требует новой версии в реестре и обновления `tools/dev_analytics/__init__.py`; события старой версии не переписываются, а отклоняются с причиной в `rejected_events`, если версия не совпадает. Это защищает от смешивания форматов в одном расчёте.
