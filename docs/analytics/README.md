# Проектная аналитика разработки 180 DAYS

| | |
|---|---|
| Назначение | Единая точка входа в документацию по сбору, хранению и представлению метрик разработки `cl4uneck/pig-game-development` и `cl4uneck/pig-game-base` |
| Основание | [ADR-018](../../../../pig-game-base/decisions/adr/ADR-018-development-analytics.md) (предложение), [контракт аналитики разработки](../../../../pig-game-base/architecture/development-analytics-contract.md) |
| Реализация | `tools/dev_analytics.py` (CLI) и пакет `tools/dev_analytics/` (реестр, хранилище, безопасность, активация) |
| Состояние в ветке | Код сборщика, реестр метрик на 193 метрики, журнал активации и реестр источников готовы; правило обязательного сбора ждёт слияния PR и однократной активации на каждой машине |
| Схема данных | `schema_version = 1` |

Проектная аналитика отвечает на вопросы «сколько стоит задача», «где стоит работа», «что выросло за неделю» и «почему проверка снова красная» — без ручного пересчёта и без второго источника учёта. Она **читает** первичные источники (логи сессий, Git, GitHub, `Reports/`, снимки качества) и **дописывает** производные: локальный кеш, шарды событий и отчёты.

## 1. Навигация

| Документ | Что внутри |
|---|---|
| [architecture.md](architecture.md) | Потоки событий, хранение, очистка, безопасность и ограничения |
| [metric-registry.md](metric-registry.md) | Реестр метрик: категории, `metric_id`, версии, формулы, единицы, точность, видимость; методика активации и версионирования |
| [events-and-schemas.md](events-and-schemas.md) | Канонические типы событий, обязательные поля, схемы JSON, дедупликация, квитанции, офлайн-обмен, адаптеры сборщиков |
| [game-analytics-contract.md](game-analytics-contract.md) | Мост к игровой телеметрии M2/M3: общие идентификаторы, манифест сборки, классы связи, правило общих затрат |
| [operations-and-onboarding.md](operations-and-onboarding.md) | Установка, активация после слияния, онбординг участника, дашборд, отчёты, диагностика, восстановление очереди |
| Скилл [`dev-analytics`](../../.agents/skills/dev-analytics/SKILL.md) | Короткая инструкция агенту: как собрать, проверить полноту, разобрать инцидент и выгрузить манифест |
| Реестр метрик (данные) | [`logs/analytics/metric-registry.json`](../../logs/analytics/metric-registry.json) — источник истины для всех таблиц этого раздела |
| Журнал активации (данные) | [`logs/analytics/activation-state.json`](../../logs/analytics/activation-state.json) — даты активации по метрикам |
| Реестр источников (данные) | [`logs/analytics/sources.json`](../../logs/analytics/sources.json) — владельцы источников и состояние подключения |

## 2. Быстрый старт

Одна команда — собрать события, обновить кеш, посчитать метрики и открыть дашборд:

```bash
python3 tools/dev_analytics.py dashboard --collect --out Reports/analytics-dashboard.html
```

Файл `Reports/analytics-dashboard.html` открывается двойным щелчком в браузере: он автономный (никаких внешних скриптов, шрифтов и CDN), интерфейс — на русском, отметки времени показываются в локальном часовом поясе.

Проверка состояния перед работой:

```bash
python3 tools/dev_analytics.py status
```

## 3. Ежедневные команды

Все команды запускаются из корня checkout или worktree `pig-game-development` (Windows: `py -3` вместо `python3`). Подкоманды и флаги принадлежат CLI; первая строка ниже — та же, что в [быстром старте](#2-быстрый-старт).

| Команда | Назначение | Что пишет |
|---|---|---|
| `python3 tools/dev_analytics.py dashboard --collect --out Reports/analytics-dashboard.html` | Полный цикл: сбор → метрики → автономный HTML-дашборд | `Reports/analytics-dashboard.html`, локальный кеш |
| `python3 tools/dev_analytics.py init --contributor <login> --machine <machine> --enroll` | Зарегистрировать источник сессий участника на машине | `logs/analytics/sources.json`, `.analytics-local/` |
| `python3 tools/dev_analytics.py activate --source github_issues` | Активировать общий источник после подключения | `logs/analytics/sources.json` |
| `python3 tools/dev_analytics.py activate --post-merge --commit <sha> --all-ready` | После слияния однократно активировать готовые метрики | `logs/analytics/activation-state.json` |
| `python3 tools/dev_analytics.py collect` | Прочитать первичные источники и шарды команды | Локальный производный кеш SQLite |
| `hooks.py` | Во время работы записать события инструментов и сессий для последующего `sync` | `outbox.jsonl` вне Git |
| `python3 tools/dev_analytics.py sync` | Отправить очередь в шарды команды, сверить квитанции, обменяться офлайн-пакетом | `logs/analytics/events/<contributor>/<YYYY-MM>.jsonl`, `receipts.json` |
| `python3 tools/dev_analytics.py validate` | Проверить события, реестр метрик и безопасность выгрузки; ничего не публикует | отчёт в stdout, код возврата |
| `python3 tools/dev_analytics.py status` | Короткая сводка: состояние активации, размер очереди, свежесть кеша, незакрытые сессии | stdout |
| `python3 tools/dev_analytics.py metrics` | Показать значения метрик с точностью и единицей | stdout |
| `python3 tools/dev_analytics.py agents` | Запуски агентов, успешность, принятие с первой попытки, стоимость результата | stdout |
| `python3 tools/dev_analytics.py costs` | Токены и расходы по провайдерам, эквивалент API, расход квоты | stdout |
| `python3 tools/dev_analytics.py progress` | Прогресс майлстоунов: объём, остаток, скорость, прогноз | stdout |
| `python3 tools/dev_analytics.py quality` | Снимки качества: маркеры долга, покрытие, дублирование, зоны риска | stdout |
| `python3 tools/dev_analytics.py incidents` | Инциденты CI по сигнатурам: повторы, восстановление `main` | stdout |
| `python3 tools/dev_analytics.py frictions` | Трения: блокирующие правила, ручные повторы, кандидаты на автоматизацию | stdout |
| `python3 tools/dev_analytics.py coverage` | Покрытие источников и полнота полей по участникам | stdout |
| `python3 tools/dev_analytics.py manifest list` | Просмотр и экспорт манифестов сборок (`list` / `export` / `validate`) | `logs/analytics/manifests/<build_id>.json` |
| `python3 tools/dev_analytics.py report` | Отчёт по ограниченному набору данных в нужном формате | `Reports/` |
| `python3 tools/dev_analytics.py dashboard` | Только пересборка HTML-дашборда (без `--collect`, если кеш свежий) | `Reports/analytics-dashboard.html` |
| `python3 tools/dev_analytics.py export` | Выгрузить нормализованные данные в обменный формат с проверкой безопасности | файл, указанный в команде |
| `python3 tools/dev_analytics.py doctor` | Диагностика окружения: Python, права, каталоги, лимиты, причины пустых метрик | stdout, код возврата |

Коды возврата: `0` — успех, `1` — проверка не прошла (валидация, безопасность, доктор нашёл проблему), `2` — ошибка использования или окружения. Ненулевой код никогда не означает «данных нет»: отсутствие данных — это нормальное значение `unavailable`, а не ошибка и не ноль.

## 4. Предварительный аудит: что реально доступно

### 4.1. Матрица покрытия

Таблица ниже — сводка [реестра метрик](../../logs/analytics/metric-registry.json) по источникам. «Доступность» и «точность» взяты из полей `required_sources`, `accuracy` и `collection_status` реестра.

| Группа метрик | Источник | Доступность | Точность | Способ автоматизации |
|---|---|---|---|---|
| `historical.*` — 5 метрик × 2 версии схемы сессии | `session_logs` (`logs/sessions/*.json` из `session-logs` и `main`, плюс локальные черновики) | `historical` — читается как есть, задним числом не пересчитывается | `exact` | Чтение опубликованных логов v1/v2; без переписывания файлов |
| `tasks.*` — 16 метрик | `github_issues` (GitHub Issues) | `awaiting_activation` до активации источника | `exact` | Снимок очереди и метаданных issues через GitHub API; `task_key` = `repository_id#task_id` |
| `time.*` — 16 метрик интервалов | `dev_analytics` (собственные события интервалов) | `awaiting_activation` | `exact` | События `task_event`, `pr_event`, `review_event`, `ci_workflow_run`; объединение пересекающихся интервалов |
| `milestone.*` — 14 метрик, из них `milestone.forecast` | `github_issues` | `awaiting_activation`; `forecast` — `estimated` | `exact` / `estimated` | Состав задач майлстоуна, скорость закрытия, p10–p90 при достаточной выборке |
| `agent.*` — 16 метрик | `dev_analytics` | `awaiting_activation` | `exact` | События `agent_run` с фактической моделью, ролью и провайдером |
| `usage.*` — 17 метрик, из них `usage.api_equivalent` | `dev_analytics` | `awaiting_activation`; эквивалент API — `estimated` | `exact` / `estimated` | Токены из событий и `tools/pricing.json`; фактические расходы — только подтверждённые списания |
| `team.*` — 21 метрика | `dev_analytics` | `awaiting_activation` | `exact` | События `swarm_event`, `session_start`/`session_finish`, `friction` |
| `git.*` — 9 метрик | `git` (история репозиториев) | `awaiting_activation` | `exact` | `git log --numstat`; коммиты сверяются по `(repository_id, commit_sha)` |
| `pr.*` — 10 метрик | `github` (Pull Requests) | `awaiting_activation` | `exact` | События `pr_event` и `review_event`; длительности — разности отметок UTC |
| `ci.*` — 24 метрики, из них `ci.flaky` | `github_actions` | `awaiting_activation`; нестабильность — `estimated` | `exact` / `estimated` | События `ci_workflow_run`, `ci_job`, `check_run`, `test_result`, `incident_event` |
| `quality.*` — 13 метрик, из них `quality.hotspots` | `quality_snapshot` | `awaiting_activation`; зоны риска — `estimated` | `exact` / `estimated` | Событие `quality_snapshot` на коммит; метрики кода считаются на SHA |
| `tool.*` — 11 метрик, из них `tool.automation` | `dev_analytics` | `awaiting_activation`; кандидаты на автоматизацию — `estimated` | `exact` / `estimated` | Событие `tool_usage`; трения из логов сессий |
| `delivery.*` — 10 метрик | `dev_analytics` | `awaiting_activation` | `exact` | Состояние источников, очередь, квитанции, отказы, пробелы сбора |
| `cross.*` — 11 метрик | `dev_analytics` + `game_playtest_telemetry` | `unavailable` до появления телеметрии M2/M3 | `exact` по определению, данные пока отсутствуют | Манифест сборки и будущие `playtest_signal`; правило позднейшей активации |

Итого: 193 уникальных `metric_id`, 198 строк реестра (исторические метрики хранят по две версии схемы сессии). Все метрики имеют `visibility_scope = team`. Пять метрик помечены `estimated` по определению: `milestone.forecast`, `usage.api_equivalent`, `ci.flaky`, `quality.hotspots`, `tool.automation`.

### 4.2. Реальные ограничения по средам агентов

| Среда / провайдер | Что доступно | Ограничение и как оно отражено |
|---|---|---|
| Claude Code (Anthropic) | Полный цикл: события, токены, лимиты | Кеш лимитов T3 обновляется только когда окно T3 активно; устаревший кеш даёт `unavailable` для `usage.quota_remaining`, а не ноль |
| Codex (OpenAI) | Полный цикл событий; хуки Claude Code не выполняются | Синхронизацию и старт сбора запускает агент сам; пропуск шага виден в `delivery.coverage` |
| Сторонние модели через `delegate_task` | Поле `provider` и `model` фиксируются фактически | Точные токены зависят от провайдера; при отсутствии — `estimated` или `unavailable`, подстановка нуля запрещена |
| Машина без сети | Очередь `outbox.jsonl` и локальный кеш | События копятся локально, отправка при возврате связи; время последней передачи видно в `delivery.last_sync` |
| Машина без активации | Историческая часть (`historical.*`) | Производственные метрики остаются `unavailable` до активации; разработка не блокируется |
| GitHub без прав на API | События из собственных действий | `tasks.*`, `pr.*`, `ci.*` неполны; пробел помечается `suspected_gap`, а не нулём |
| Игровая телеметрия M2/M3 | Пока нет данных | Все `cross.*` — `unavailable`; контракт готов, см. [game-analytics-contract.md](game-analytics-contract.md) |

Ключевое правило аудита: **отсутствие данных — это `unavailable`, а не `0`**. Любая сводка, где `unavailable` заменён нулём, считается дефектом сбора.

## 5. Границы

- Первичные источники не переписываются: `logs/sessions/`, Git-история, GitHub и `Reports/` остаются неизменными.
- Реестр метрик, журнал активации и реестр источников меняются обычным PR, а не правкой в событии.
- Внешних аналитических сервисов и облачных приёмников нет: данные остаются в репозиториях и на машинах участников.
- Схема связи с игровой телеметрией — только словарь идентификаторов и манифест сборки; игровой код не затрагивается.
