# События, схемы и сборщики

| | |
|---|---|
| Схема | `schema_version = 1` (одна версия для конверта события и для реестра метрик) |
| Источник истины | `constants.MANDATORY_FIELDS_BY_EVENT` в [`tools/dev_analytics/constants.py`](../../tools/dev_analytics/constants.py); та же карта продублирована в реестре как `mandatory_fields_by_event` |
| Код | `storage._normalize`, `storage.OutboxQueue`, `storage._deliver`, `security.py`, `activation.is_event_eligible` |
| Навигация | [README.md](README.md) · [architecture.md](architecture.md) · [metric-registry.md](metric-registry.md) · [game-analytics-contract.md](game-analytics-contract.md) · [operations-and-onboarding.md](operations-and-onboarding.md) |

## 1. Конверт события

Событие — плоский JSON-объект: общие поля верхнего уровня плюс `payload` (словарь) для специфичных данных. Пример:

```json
{
  "schema_version": 1,
  "event_id": "3f1c0a9d8e7b6a5c4d3e2f1a0b9c8d7e",
  "event_type": "agent_run",
  "occurred_at": "2026-12-13T18:42:00Z",
  "received_at": "2026-12-13T18:42:03Z",
  "source_id": "dev_analytics",
  "contributor": "cl4uneck",
  "machine": "c-win",
  "environment": "production",
  "visibility_scope": "team",
  "is_synthetic": false,
  "repository_id": "cl4uneck/pig-game-development",
  "session_id": "2026-12-13_cl4uneck_swarm_2af1ff",
  "run_id": "run-001",
  "task_id": "2.12",
  "role": "implementation",
  "model": "claude-sonnet-5-5",
  "provider": "anthropic",
  "status": "success",
  "started_at": "2026-12-13T18:30:00Z",
  "finished_at": "2026-12-13T18:41:00Z",
  "payload": {"tokens": {"input": 12000, "output": 3400}, "attempt": 1}
}
```

Служебные поля, которые выставляет `_normalize`, а не сборщик:

| Поле | Правило |
|---|---|
| `schema_version` | по умолчанию `1`; иное значение → событие отклоняется |
| `environment` | по умолчанию `production`; если `environment` было словарём — отбрасывается редактированием, и событие отклоняется как недопустимое |
| `visibility_scope` | по умолчанию `team`; только значения из `VISIBILITY_SCOPES` |
| `is_synthetic` | по умолчанию `false` |
| `repository_id` | по умолчанию `cl4uneck/pig-game-development` |
| `source_id` | по умолчанию равен полю `source` (`dev_analytics`), если оно задано |
| `occurred_at`, `received_at` | приводятся к UTC; `received_at` по умолчанию — текущий момент |
| все поля `*_at` | приводятся к UTC и на верхнем уровне, и внутри `payload` |
| `task_key` | `repository_id#task_id` (или `#issue_id`), поле вычисляемое |
| `event_id` | вычисляется, если не передан (см. §4) |
| `payload_json` | в кеше; в шарде остаётся разложенный `payload` |

## 2. Типы событий и обязательные поля

Общий набор для всех 20 типов: `event_id`, `schema_version`, `event_type`, `occurred_at`, `received_at`, `source_id`, `contributor`.

| `event_type` | Всего полей | Обязательные сверх общего набора |
|---|---|---|
| `session_start` | 10 | `session_id`, `machine`, `environment` |
| `session_finish` | 9 | `session_id`, `status` |
| `session_publish` | 9 | `session_id`, `repository_id` |
| `task_event` | 10 | `repository_id`, `task_id`, `status` |
| `agent_run` | 16 | `session_id`, `run_id`, `task_id`, `role`, `model`, `provider`, `status`, `started_at`, `finished_at` |
| `swarm_event` | 9 | `session_id`, `action` |
| `git_commit` | 9 | `repository_id`, `commit_sha` |
| `pr_event` | 10 | `repository_id`, `pr_id`, `action` |
| `review_event` | 10 | `repository_id`, `pr_id`, `state` |
| `ci_workflow_run` | 11 | `repository_id`, `run_id`, `commit_sha`, `status` |
| `ci_job` | 11 | `repository_id`, `run_id`, `job_id`, `status` |
| `check_run` | 10 | `repository_id`, `check_id`, `status` |
| `test_result` | 9 | `test_id`, `status` |
| `incident_event` | 9 | `signature`, `status` |
| `quality_snapshot` | 9 | `repository_id`, `commit_sha` |
| `quota_snapshot` | 9 | `provider`, `remaining` |
| `tool_usage` | 10 | `session_id`, `name`, `status` |
| `friction` | 9 | `session_id`, `category` |
| `build_manifest` | 10 | `build_id`, `game_version`, `commits` |
| `playtest_signal` | 9 | `build_id`, `signal` |

Прочие поля (например `milestone_id`, `issue_id`, `pr_id`, `commit_sha`, `build_id`, `parent_run_id`, `visibility_scope`, `is_synthetic`) допустимы, но не обязательны — кроме случаев, когда они нужны формуле конкретной метрики.

### 2.1. Форматы полей

- Отметки времени — ISO-8601 с `Z`; допустим любой ISO-ввод, при сохранении нормализуется в UTC.
- `remaining` (квота) — доля от 0 до 1 или число в единицах провайдера; интерпретация включает `provider` и окно в `payload`.
- `status` — строка из фиксированного словаря события (`success`, `failure`, `cancelled`, `skipped`, `in_progress`, `changes_requested`, `approved` и т. п.); незнакомое значение сохраняется как есть и попадает в `delivery.completeness` как непокрытое.
- `commits` (`build_manifest`) — объект `{"<repository_id>": "<commit_sha>"}`; точные SHA обоих репозиториев.
- `signature` — стабильный отпечаток ошибки (класс + нормализованное сообщение), одинаковый для повторных появлений.
- `payload` — только безопасные поля; всё, что похоже на секрет или приватный текст, отбрасывается (см. §3).

## 3. Редактирование и валидация

Порядок в `_normalize` строгий:

1. `security.redact_value` — удаление запрещённых полей и замена совпадений на `[REDACTED]` (список полей и правил — [architecture.md, §5](architecture.md)).
2. Проверка конверта: тип события, `schema_version`, `visibility_scope`, `source_id`, словарный `payload`.
3. Нормализация времени и `task_key`, вычисление `event_id`.
4. `security.validate_safe_export` — финальная проверка fail-closed. Если найдено хотя бы одно правило, событие отклоняется целиком.

Отклонённое событие не попадает ни в очередь, ни в шард. В кеше остаётся запись `rejected_events`: `source_id`, `contributor`, `occurred_at`, `reason` (класс ошибки) и `raw_hash` (SHA исходной записи). Исходное содержимое не сохраняется — иначе ошибка схемы стала бы утечкой. Диагностика: `python3 tools/dev_analytics.py validate`.

## 4. Дедупликация

`event_id = sha256(JSON([source, event_type, repository_id, unique_key, occurred_at]))[:32]`, где `unique_key` — явное поле `unique_key` события либо весь объект события без `received_at`. Свойства:

- один факт → один `event_id` на любой машине и при любой повторной отправке;
- повторная доставка распознаётся на двух уровнях: `INSERT OR IGNORE` в кеше (`duplicated`) и проверка известных `event_id` при записи шарда (`duplicated`);
- `event_id` не может содержать `[REDACTED]` — это признак порчи ключа, событие отклоняется;
- `sync` возвращает `inserted`, `duplicated`, `confirmed`, `pending` — расхождение `inserted + duplicated ≠ подтверждено` означает потерю квитанции, а не потерю данных.

## 5. Недоступность данных вместо нуля

Правило действует на трёх уровнях:

| Уровень | Как выражается |
|---|---|
| Метрика | `collection_status` (`awaiting_activation`, `unavailable`, `partial`) и причина от `activation.is_event_eligible` |
| Событие | Не создаётся, если значение неизвестно; в `payload` допускается явный маркер `null` с полем `reason` |
| Отчёт | Значение `unavailable` с причиной; подстановка `0` запрещена |

Причины: `awaiting_activation`, `missing_sources`, `source_not_enrolled`, `source_not_activated`, `source_not_active`, `source_deactivated`, `pre_activation`, `non_production`, `missing_event_time`, `invalid_event_time`, `deactivated`. Синтетические и непроизводственные события (`is_synthetic = true` или `environment != production`) в расчёт не попадают никогда, а в шард команды не записываются вовсе.

## 6. Доставка: очередь, шарды, квитанции

### 6.1. Локальная очередь

- Во время работы `hooks.py` добавляет события инструментов и сессий в `.analytics-local/outbox.jsonl` для передачи через `sync`.
- `collect` читает первичные источники и командные шарды в локальный производный кеш SQLite. Эти записи в очередь не попадают.
- Хук дописывает строку под блокировкой. При обычной перезаписи очереди используется временный файл с атомарной заменой.
- `outbox.jsonl` — только ожидающие события. Отправленное уходит из очереди и подтверждается квитанцией.

### 6.2. Шарды

`sync` → `flush_to_team_store`:

1. Группировка по `contributor` и месяцу `occurred_at[:7]`: `logs/analytics/events/<contributor>/<YYYY-MM>.jsonl`.
2. Проверки перед записью: имя участника соответствует `[a-zA-Z0-9_-][a-zA-Z0-9_.-]*` без завершающей точки, путь остаётся внутри `events/`; событие производственное; `visibility_scope = team`. Иначе — отказ (`Invalid contributor`, `Non-production event cannot enter the team store`, `Event is not shared with team`).
3. Запись под файловой блокировкой (`file_lock`) с атомарной заменой: известные `event_id` собираются из всех шардов, новые дописываются.
4. Результат: `{"inserted": N, "duplicated": M}`.

Тестовый режим `simulate_ack_loss` возвращает `confirmed: 0, pending: <всего>` — используется для проверки восстановления очереди.

### 6.3. Квитанции

`receipts.json` хранит `event_id → confirmed_at`. После успешной записи события подтверждаются, а очередь очищается. `delivery.pending` = события в очереди без квитанции; `delivery.last_sync` = максимум `confirmed_at`. При потере квитанции события отправятся повторно, но дедупликация по `event_id` не создаст дублей — это и есть смысл квитанций.

## 7. Офлайн-обмен пакетом

Нужен, когда у участника нет сети для `sync`, но есть другой канал (архив, общая папка, машина коллеги).

| Направление | Команда | Что получается |
|---|---|---|
| Экспорт | `python3 tools/dev_analytics.py sync --export-bundle out.json` | JSON `{"schema_version": 1, "events": [...]}` только из очереди; пакет с событием, у которого `visibility_scope != team`, не создаётся |
| Импорт | `python3 tools/dev_analytics.py sync --import-bundle out.json` | Пакет проверяется на `schema_version = 1` и принимается через `_deliver` с дедупликацией; версия не совпала — отказ (`Unsupported bundle`) |

Правила: пакет — тоже выгрузка, поэтому его события проходят `validate_safe_export` и правило видимости; пакет не заменяет `sync` и не «снимает» квитанции у отправителя — подтверждение приходит тем же дедупликатором при последующей отправке.

## 8. Как написать новый адаптер сборщика

Адаптер — функция «прочитать источник → вернуть нормализуемые события». Требования:

Для `session_logs` объединяй `session-logs` и `main` по имени файла и `session_id` без учёта регистра. Сохраняй короткие исторические ID и записи v1/v2 без `finished_at`. При совпадении содержимого с учётом LF/CRLF учитывай запись один раз. Различия фиксируй в диагностике. Локальный черновик не заменяет публикацию. Строгая проверка завершения применяется к новым публикациям.

1. **Только чтение источника.** Адаптер не правит `logs/sessions/`, Git, GitHub и `Reports/`.
2. **Стабильный `unique_key`.** Один факт источника должен давать один `unique_key` (номер PR + раунд, `run_id` + `attempt`, `commit_sha` + путь). `occurred_at` берётся из факта источника, а не из «сейчас».
3. **Минимум полей.** Возвращаются только обязательные поля типа события плюс те, что нужны формуле метрики (`MANDATORY_FIELDS_BY_EVENT` в `constants.py` — источник истины).
4. **Без секретов и приватных текстов.** Промпты, транскрипты, переменные окружения, cookies и токены не передаются даже «для отладки»: редактирование их вырежет, но событие может быть отклонено целиком.
5. **Нет значений «по умолчанию» вместо данных.** Неизвестное значение не заполняется нулём; поле опускается, а метрика получает `unavailable`.
6. **Идемпотентность.** Повторный запуск адаптера не должен создавать новые `event_id` для тех же фактов — это проверяется прогоном `collect` дважды и сравнением `duplicated`.
7. **Тегированность источника.** `source_id` — имя адаптера (`github_actions`, `git`, `quality_snapshot` и т. д.), чтобы `required_sources` метрики могли указать её точно.
8. **Проверка совместимости.** Новый тип события добавляется в `MANDATORY_FIELDS_BY_EVENT` и в `EVENT_TYPES`, а реестр обновляется тем же PR (`mandatory_fields_by_event`).

После слияния владелец активирует готовые метрики командой `activate --post-merge --commit <sha> --all-ready`. Для общего источника используется `activate --source <source_id>`, для журналов участника — `init --contributor <login> --machine <machine> --enroll`. Все команды выполняются через `python3 tools/dev_analytics.py`.

Проверка после внедрения:

```bash
python3 tools/dev_analytics.py validate
```

```bash
python3 tools/dev_analytics.py coverage
```
