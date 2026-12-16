---
name: dev-analytics
description: Сбор, проверка полноты и разбор проектной аналитики разработки 180 DAYS (dev analytics, analytics collect, coverage gaps, incidents, frictions, costs, dashboard, report, build manifest). Запускай, когда нужны метрики разработки, проверка покрытия и пробелов сбора, разбор инцидентов CI и трений, пересборка дашборда или отчёта, экспорт манифеста сборки. Не заменяет continue-work (цикл роя) и library-maintenance (синхронизация README и логов).
---

# Skill: `dev-analytics`

Проектная аналитика — слой **чтения** метрик разработки. Первичные источники (`logs/sessions/`, Git, GitHub, `Reports/`) не переписываются; хуки пополняют локальную очередь, а сборщик обновляет кеш SQLite.

Документация: [`docs/analytics/README.md`](../../../docs/analytics/README.md) — точка входа; дальше по надобности `architecture.md`, `metric-registry.md`, `events-and-schemas.md`, `game-analytics-contract.md`, `operations-and-onboarding.md`.

## Границы

- **Не** делает цикл роя, клеймы, ревью и слияния — это `continue-work`.
- **Не** обновляет `README.md`, профили участников и таблицы библиотеки — это `library-maintenance`.
- Не правит первичные источники и не пишет руками в `logs/analytics/events/**` (шард формирует `sync`).
- Не подставляет `0` вместо отсутствующих данных: `unavailable` — правильное значение.
- Работает только с командами `tools/dev_analytics.py`; отчёты и кеш — вне Git (`Reports/`, `.analytics-local/`).

## 1. Состояние и окружение

```bash
python3 tools/dev_analytics.py status
```

```bash
python3 tools/dev_analytics.py doctor
```

`status` — активация, размер очереди, свежесть кеша, незакрытые сессии. `doctor` — версия Python, права, каталоги, причины пустых метрик (`0` — норма, `1` — проблема, `2` — окружение).

Первый запуск в новом checkout: `python3 tools/dev_analytics.py init --contributor <login> --machine <machine>`. Подключение источника участника (однократно, после слияния правила): `python3 tools/dev_analytics.py init --enroll --contributor <login> --machine <machine>`. Процедура активации после слияния: `python3 tools/dev_analytics.py activate --post-merge --commit <sha> --all-ready`.

## 2. Сбор и передача

```bash
python3 tools/dev_analytics.py collect
```

```bash
python3 tools/dev_analytics.py sync
```

```bash
python3 tools/dev_analytics.py validate
```

- Хуки пополняют локальную очередь. Команда `collect` обновляет кеш SQLite из первичных источников и шардов.
- Команда `sync` готовит шард `logs/analytics/events/<contributor>/<YYYY-MM>.jsonl`. Опубликуй шард обычным PR по ADR-017. После слияния выполни `git fetch origin` и снова `sync`. Только события из шарда в `origin/main` получат квитанции и покинут очередь.
- Без сети: `python3 tools/dev_analytics.py sync --export-bundle out.json` на одной машине и `python3 tools/dev_analytics.py sync --import-bundle out.json` на машине с сетью. Повторная отправка безопасна: дедупликация по `event_id`.
- `validate` — проверка схемы и безопасности; отклонённые события видны по классу ошибки, содержимое не печатается.

## 3. Полнота и пробелы покрытия

```bash
python3 tools/dev_analytics.py coverage
```

Читай четыре класса пробелов: `confirmed_gap` (данных нет точно), `suspected_gap` (вероятно нет), `no_activity` (работы не было — не дефект), `unknown_coverage` (источник недоступен). Также смотри `delivery.pending` (очередь без квитанции), `delivery.rejected` (отклонённые), `delivery.last_sync` (последняя передача), `delivery.open_sessions` (незакрытые сессии).

## 4. Метрики, инциденты, трения

```bash
python3 tools/dev_analytics.py metrics
```

```bash
python3 tools/dev_analytics.py incidents
```

```bash
python3 tools/dev_analytics.py frictions
```

```bash
python3 tools/dev_analytics.py costs
```

```bash
python3 tools/dev_analytics.py progress
```

```bash
python3 tools/dev_analytics.py quality
```

```bash
python3 tools/dev_analytics.py agents
```

Разбор инцидента: сигнатура → повторы (`ci.repeats`) → восстановление `main` (`ci.recovery`) → связь с зоной риска (`quality.hotspots`, точность `estimated`). Разбор трения: `tool.blocks`, `tool.manual`, кандидаты на автоматизацию `tool.automation` (`estimated`). Рядом со значением всегда смотри точность: `unavailable` и `estimated` не подходят для жёстких решений.

## 5. Дашборд и отчёты

```bash
python3 tools/dev_analytics.py dashboard --collect --out Reports/analytics-dashboard.html
```

Единственный автономный HTML, на русском, без внешних ресурсов. Только пересборка без нового сбора: `python3 tools/dev_analytics.py dashboard`.

```bash
python3 tools/dev_analytics.py report
```

Отчёт по одной области (10 областей) в MD, JSON, CSV или HTML (печать в PDF штатным диалогом браузера). Всегда указывай «по состоянию на» и `delivery.last_sync` — запоздавшие события меняют прошлые значения.

## 6. Манифест сборки

```bash
python3 tools/dev_analytics.py manifest list
```

```bash
python3 tools/dev_analytics.py manifest export
```

Манифест связывает разработку и игровую телеметрию M2/M3: обязательны `build_id`, `project_id`, `game_version`, точные SHA обоих репозиториев, `created_at`, `source`. Файл `logs/analytics/manifests/<build_id>.json` после публикации не меняется. Игровой код при этом не затрагивается.

## 7. Ограничения, которые надо проговаривать

- Бэкфилла нет: события до активации не считаются, `pre_activation`.
- Сквозные метрики `cross.*` — `unavailable` до появления телеметрии M2/M3 (правило самой поздней активации).
- Пять метрик заведомо `estimated`: `milestone.forecast`, `usage.api_equivalent`, `ci.flaky`, `quality.hotspots`, `tool.automation`.
- Запоздавшие события могут изменить прошлый период — указывай дату сбора.
- Ненулевой код возврата — проверка или окружение, а не «данных нет».
