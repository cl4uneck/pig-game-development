# Контракт связи с игровой аналитикой M2/M3

| | |
|---|---|
| Статус | Контракт-предложение; вступает в силу вместе с [ADR-018](../../../../pig-game-base/decisions/adr/ADR-018-development-analytics.md) после слияния PR и однократной активации участниками |
| Источники | Контракт в базе знаний: `pig-game-base/architecture/development-analytics-contract.md`; схема телеметрии: `pig-game-base/architecture/m2-telemetry-crash-schema.md`; [ADR-008](../../../../pig-game-base/decisions/adr/ADR-008-test-hooks-and-bots.md), [ADR-011](../../../../pig-game-base/decisions/adr/ADR-011-player-quality-and-diagnostics.md), [ADR-016](../../../../pig-game-base/decisions/adr/ADR-016-agent-swarm.md), [ADR-017](../../../../pig-game-base/decisions/adr/ADR-017-swarm-simplification.md) |
| Реализация | `tools/dev_analytics.py manifest`, `logs/analytics/manifests/<build_id>.json`, события `build_manifest` и `playtest_signal` |
| Навигация | [README.md](README.md) · [architecture.md](architecture.md) · [metric-registry.md](metric-registry.md) · [events-and-schemas.md](events-and-schemas.md) · [operations-and-onboarding.md](operations-and-onboarding.md) |

> Общие документы живут в репозитории базы знаний (`cl4uneck/pig-game-base`). Ссылки на них указываются путём, а не гиперссылкой: из checkout разработки файлов базы рядом может не быть, и сломанная ссылка выглядела бы как ошибка документации.

## 1. Две независимые системы

| | Аналитика разработки | Игровая аналитика M2/M3 |
|---|---|---|
| Что считает | Стоимость и длительность работы: задачи, PR, ревью, проверки, токены, ожидания | Поведение игры: прогоны, подключения, производительность, сбои |
| Первичные источники | `logs/sessions/` из `session-logs` и `main`, Git, GitHub, `Reports/` | `--report`, локальный JSONL-журнал, сетевые события |
| Владелец схемы | [ADR-018](../../../../pig-game-base/decisions/adr/ADR-018-development-analytics.md) и [`logs/analytics/metric-registry.json`](../../logs/analytics/metric-registry.json) | `m2-telemetry-crash-schema.md` и `К-отчёт` (метка `contract-change`) |
| Отказ системы | Разработка идёт, метрики помечаются `unavailable` | Игра идёт, экспорт блокируется без потери геймплея |

Системы не сливаются: общий у них только словарь идентификаторов и манифест сборки. Правка схемы одного контракта не меняет другой. **Игровой код этим документом не меняется.**

## 2. Общие идентификаторы

| Идентификатор | Смысл | Кто задаёт | Где в реализации |
|---|---|---|---|
| `project_id` | Проект 180 DAYS (оба репозитория) | `constants.PROJECT_ID` = `180-days` | Константа пакета, поле манифеста |
| `repository_id` | `cl4uneck/pig-game-development` или `cl4uneck/pig-game-base` | `constants.DEV_REPO_ID` / `BASE_REPO_ID` | Поле конверта события, `task_key` |
| `milestone_id` | Майлстоун роадмапы: `M0`, `M1`, `M1b`, `M2`, `M3`, `M4`, `M5`, `M6`, `swarm` | `constants.MILESTONE_IDS` | Поле события, манифест, фильтры дашборда |
| `task_id` | Внутренний ID задачи роя (`2.12`, `ЗР-08`, `M3-gate`) | Issue-заголовок `[<ID>]` ([ADR-016](../../../../pig-game-base/decisions/adr/ADR-016-agent-swarm.md)) | `task_id`, вычисляемый `task_key` |
| `issue_id` | Номер GitHub Issue | GitHub | Поле события |
| `pull_request_id` | Номер GitHub PR (в событиях — `pr_id`) | GitHub | Поле события `pr_event`, `review_event` |
| `commit_sha` | Полный SHA коммита | Git | Поле события `git_commit`, `ci_workflow_run`, `quality_snapshot` |
| `build_id` | Идентификатор сборки, к которой относится прогон | Манифест сборки (§3) | `build_manifest`, `playtest_signal` |
| `game_version` | Версия сборки или SHA, поле контракта M2/M3 | Сборка | `build_manifest` |
| `release_id` | Публичный релиз по ADR-012 | Live ops | Манифест (`null` до релиза) |
| `schema_version` | Версия схемы события или метрики | Соответствующий контракт | Всегда `1` в обеих системах сейчас |
| `mechanic_id` | Механика по Р1–Р35 | Направление игры | `constants.MECHANIC_IDS` — 35 значений `Р1`…`Р35` |

Правила:

1. Идентификатор, однажды выданный, не меняет смысл.
2. Отсутствующий идентификатор не подменяется выдуманным: поле остаётся пустым, метрика помечается `unavailable`.
3. `game_version` не заменяет `commit_sha` и не заменяет `schema_version` — эти три поля живут раздельно (то же разделение держит совместимость сохранений `m4-save-migration-compatibility.md`).
4. `mechanic_id` принимает только значения `Р1`–`Р35` из `constants.MECHANIC_IDS`; свободный текст вместо `mechanic_id` не допускается.

## 3. Манифест сборки

Путь: `logs/analytics/manifests/<build_id>.json` в `cl4uneck/pig-game-development`. Один файл на сборку, версионируется в Git, **неизменяем после публикации** — новая сборка создаёт новый файл.

```json
{
  "schema_version": 1,
  "build_id": "2026-12-13-m2-001",
  "project_id": "180-days",
  "game_version": "0.2.12-dev",
  "release_id": null,
  "repo_commits": {
    "cl4uneck/pig-game-development": "a210dfa000000000000000000000000000000000",
    "cl4uneck/pig-game-base": "a9bc2a0000000000000000000000000000000000"
  },
  "content_version": "2026-12-13.1",
  "milestone_id": "M2",
  "created_at": "2026-12-13T18:42:00Z",
  "source": "ci",
  "linked_prs": [],
  "linked_tasks": [],
  "mechanic_ids": ["Р6", "Р11"],
  "notes": "пороги ЗР-17 ждут замеров M2"
}
```

Обязательные поля: `schema_version`, `build_id`, `project_id`, `game_version`, `repo_commits` (точные SHA обоих репозиториев), `created_at`, `source`. `release_id` заполняется при наличии релиза, иначе `null`. В манифесте нет персональных данных, путей машины и секретов — файл проходит ту же проверку безопасности, что и события.

Экспорт и просмотр:

```bash
python3 tools/dev_analytics.py manifest export
```

```bash
python3 tools/dev_analytics.py manifest list
```

В кеше манифесты лежат в таблице `manifests` (`build_id` — первичный ключ, `game_version`, `release_id`, `created_at`, `payload_json`) и восстанавливаются из файлов при пересборке.

## 4. Классы связи

| Класс | Значение | Как получается |
|---|---|---|
| `confirmed` | Прогон и метрика точно относятся к этой сборке | Совпадает `build_id` манифеста, либо прогон несёт `game_version`, равный SHA из манифеста |
| `inferred` | Связь выведена по времени и майлстоуну, но не подтверждена идентификатором | Прогон без `game_version`, но внутри окна сборки; в отчёте помечается `estimated` |
| `missing` | Связи нет | Нет ни идентификатора, ни окна; значение `unavailable`, догадка не подставляется |

Правило: `inferred` никогда не выдаётся за `confirmed`. Метрика, посчитанная по `inferred`, маркируется `estimated` в терминах [ADR-018](../../../../pig-game-base/decisions/adr/ADR-018-development-analytics.md). Значения `unavailable` и `not_applicable` заполняются как обычно (см. [metric-registry.md, §3.8](metric-registry.md)): ноль вместо них не подставляется.

## 5. Затраты без двойного учёта

1. В аналитике разработки хранится стоимость производства: токены и длительность сессий, ожидание ревью и проверок, время сборки.
2. В игровой аналитике — поведение и метрики прогона; поля стоимости в телеметрии игры нет.
3. Сквозная метрика («стоимость прогона до решения») собирается соединением по `build_id` в аналитике разработки, а не дублированием суммы в событиях игры.
4. При разделении общей стоимости на несколько механик (§6) сумма долей равна исходной сумме: остаток не теряется и не удваивается.
5. Уникальность затрат определяется тройкой `(repository_id, task_id, run_id)`: если коммит попал в несколько сборок, попытка всё равно учитывается один раз.

## 6. Общие затраты при нескольких механиках

1. Если задача явно относится к одной механике, вся стоимость относится к ней (`exact` или `estimated` по точности исходных затрат).
2. Если задача затрагивает несколько механик, **общие затраты выделяются в отдельную категорию `shared_multi_mechanic_cost`** с указанием списка затронутых механик, пока команда не утвердит обоснованное правило распределения. Дублировать сумму в каждую механику запрещено.
3. Если механика не указана, связь остаётся неопределённой (`missing`), затраты учитываются на уровне майлстоуна и в отдельном сегменте `unattributed_mechanic_cost`.
4. Инвариант проверки: `прямые затраты по механикам + shared_multi_mechanic_cost + unattributed_mechanic_cost == общие уникальные затраты` (по уникальным `(repository_id, task_id, run_id)`, без повторного учёта при попадании коммита в несколько сборок).

В реестре это отражено метриками `cross.mechanic_cost` (без общих затрат), `cross.shared_cost` (неразрешённые распределения) и `cross.milestone_cost` (затраты уровня этапа). Проверка инварианта — при чтении дашборда и отчётов: расхождение показывается как дефект данных, а не сглаживается.

## 7. Правило позднейшей активации для сквозных метрик

Сквозная метрика требует двух систем, поэтому её начало отсчёта — **самая поздняя** из дат активации участвующих систем (`activation.effective_metric_start` возвращает `max` для метрик с несколькими `required_sources` или `cross_system = true`). До неё метрика — `unavailable` с причиной `missing_sources`, а не ноль.

Следствия:

- Пока телеметрия M2/M3 не появилась, все 11 метрик `cross.*` остаются `unavailable`.
- Активация одной системы не «оживляет» сквозную метрику: нужны обе.
- Дата активации источника пишется в [`logs/analytics/sources.json`](../../logs/analytics/sources.json) по паре «участник + машина»; для `game_playtest_telemetry` она появится при первом подключении приёмника прогонов.

## 8. Тестовые данные и фикстуры

- Проверка контракта ведётся **только на фикстурах**: синтетические события помечаются `is_synthetic = true`, тестовые прогоны — `environment = test` или `is_synthetic = true`. Такие события не попадают ни в шард команды, ни в производственные метрики.
- Фикстуры сборки и прогонов живут в тестах разработки; манифест с фиктивным `build_id` в `logs/analytics/manifests/` не публикуется.
- **Игровой код не затрагивается:** этот документ не создаёт экспортёра, PII-сканера, JSON-схем в Unity и не меняет `К-отчёт` (изменение — отдельный PR с меткой `contract-change`). Ветка аналитики правит только `tools/dev_analytics*`, `logs/analytics/**` и документацию.
- Игровая телеметрия M2/M3 остаётся на своей стороне контракта: её поля (`seed`, `contentVersion`, `gameVersion`, `ticks`, `outcome`, `perf`, `errors`, сетевые метрики) в аналитику разработки не копируются — только идентификаторы из §2.

## 9. Открытые вопросы

1. Обоснованное правило распределения `shared_multi_mechanic_cost` между механиками — пересмотр после плейтеста M3.
2. Кто и когда пишет манифест сборки: CI или человек; до первого CI манифест создаётся вручную (`source: manual`).
3. Предел объёма шарда `logs/analytics/events/<contributor>/<YYYY-MM>.jsonl` и порядок его закрытия.
4. Судьба локальной очереди `outbox.jsonl` при длительном отсутствии сети: срок хранения и предел размера.

Эти вопросы унаследованы из контракта базы знаний и ведутся там: `pig-game-base/architecture/development-analytics-contract.md`, раздел 7.
