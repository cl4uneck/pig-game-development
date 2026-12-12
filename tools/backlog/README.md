# Бэклог M2

Запускайте из корня `pig-game-development`. Нужны Python 3.10+ и две
библиотеки из `requirements.txt`. База знаний ищется рядом с репозиторием
или каталогом worktree. Явный путь можно задать флагом `--kb` или переменной
`PIG_KB_PATH`.

```sh
python3 -m pip install -r tools/backlog/requirements.txt
python3 tools/backlog/validate_backlog.py --json
python3 tools/backlog/test_backlog.py
python3 tools/backlog/produce.py --dry-run --json > /tmp/pig-m2-seed.json
python3 tools/backlog/sync.py --backlog backlog/M2.yaml --snapshot /tmp/pig-swarm-snapshot.json --wip-limit 10 --json
python3 tools/backlog/sync.py graph --backlog backlog/M2.yaml --kb ~/work/project-pig/pig-game-base --format text
python3 tools/backlog/sync.py wip --snapshot /tmp/pig-swarm-snapshot.json --wip-limit 6 --json
python3 tools/backlog/sync.py wip --live --wip-limit 6 --json   # свежий снимок вместо файла
```

В Windows shell используйте `py -3`:

```powershell
py -3 -m pip install -r tools/backlog/requirements.txt
py -3 tools/backlog/validate_backlog.py --json
py -3 -B -m unittest discover -s tools/backlog -v
py -3 tools/backlog/produce.py --dry-run --json > pig-m2-seed.json
py -3 tools/backlog/sync.py --backlog backlog\M2.yaml --snapshot $env:TEMP\pig-swarm-snapshot.json --wip-limit 10 --json
py -3 tools/backlog/sync.py graph --backlog backlog\M2.yaml --kb $HOME\work\project-pig\pig-game-base --format mermaid
py -3 tools/backlog/sync.py wip --snapshot $env:TEMP\pig-swarm-snapshot.json --wip-limit 6 --json
```

## `sync.py` — сверка бэклога со снимком очереди, граф и WIP

`sync.py` только читает: GitHub не мутирует ни один режим (по умолчанию dry-run).
Снимок очереди — файл формата `tools/swarm_queue.py snapshot` (офлайн-режим для тестов и CI);
флаг `--live` собирает свежий снимок через тот же `swarm_queue.py snapshot --out` (тоже чтение)
в уникальный временный каталог, который убирается автоматически.
Коды возврата: `0` — успех; `1` — превышен лимит WIP, цикл/висячая ссылка в графе или бэклог
не прошёл валидацию; `2` — ошибка сети или файла снимка (в том числе отсутствующего) и неверные
флаги CLI (сообщение — в stderr, stdout пуст).

Флаг источника снимка: для `sync` и `wip` обязателен ровно один из `--snapshot` или `--live`;
оба сразу или ни одного — код `2`, к GitHub инструмент не обращается. `graph` сеть не использует:
`--snapshot` опционален, а `--live` — ошибка кода `2`.

Команды:

- `sync` (по умолчанию) — сравнивает карточки `backlog/M2.yaml` со снимком issues и печатает
  категории `in_sync`, `missing_in_github` (карта есть, issue нет), `extra_in_github` (issue с
  меткой майлстоуна, карты нет), `status_drift` и `deps_drift` (расхождение статуса или
  `depends_on` с маркером `swarm:task`). Отложенные карточки (`status: deferred`) при сверке
  пропускаются. С `--wip-limit N` отчёт дополнительно содержит блок `wip`; при превышении
  лимита `ok: false` и код `1`. Сами расхождения не валит прогон — это отчёт, не гейт.
- `graph` — граф зависимостей активных карточек (отложенные исключены). Сначала прогоняет
  `validate_backlog.py`: цикл или висячая ссылка — код `1` с текстом ошибки. Форматы `--format`:
  `json` (по умолчанию), `text`, `mermaid`, `dot`. В отчёте: `topo_order`, `critical_path`
  (самая длинная цепочка зависимостей), `ready_to_start` (все `depends_on` закрыты/done;
  внешние зависимости закрываются по снимку через `--snapshot`, иначе считаются неотвеченными)
  и `blocked` с точным списком `unmet_deps`.
- `wip` — активный WIP по участникам и суммарно. Активна задача, если на ней метка
  `status:claimed`/`status:in-review` **или** в снимке есть её клейм любого состояния
  (`fresh`/`stale`/`expired`) — метки issue отстают от ref, поэтому клейм считается всегда,
  как в `swarm_queue.Queue.active_zone_issues()`. Исполнитель берётся из клейма (`letter`,
  затем `holder`), иначе из `assignees` issue через таблицу `participants`
  `tools/swarm_config.json` (`cl4uneck` → `C`, `Serafym-lab` → `S`, `o-e-lytvynskyi` → `O`),
  иначе — `unassigned`. `--wip-limit N` задаёт лимит и на сумму, и на каждого
  участника; без флага берётся `limits.wip_total` из `tools/swarm_config.json`, и, пока этого
  ключа в конфиге нет, суммарный лимит не проверяется (`violators` пуст) — для гейта передавайте
  `--wip-limit` явно. Превышение —
  `ok: false`, код `1`, список нарушителей в `violators`.

Весь JSON печатается с `ensure_ascii=True`, все файлы читаются как UTF-8: вывод не падает
при `PYTHONIOENCODING=cp1251` (регрессионный тест — `test_backlog.SyncTests`).

Обе команды всегда выводят JSON, в том числе без `--json`. Не-ASCII символы
экранируются как `\uXXXX`, поэтому вывод в консоль и перенаправление не зависят
от кодировки Python stdout (например, Windows cp1251); JSON-парсер восстанавливает
исходные строки.

Валидатор читает таблицу M2 из `production/roadmap/README.md` и таблицы
дорожек из `production/roadmap/parallel-plan.md` в указанном checkout.
Карточка связывается со строкой роадмапы через `roadmap_rows` и со строкой
параллельного плана через свой ID. Один ID роадмапы может покрываться
несколькими карточками. Внешние зависимости перечислены в
`external_dependencies` и сверяются со снимком очереди
`production/swarm/queue-seed-2026-12-10.json` в базе.

План локальный. В `tasks` идут карточки в порядке зависимостей.
Отложенные и закрытые карточки отображаются в `excluded`. Поле `owner`
указывает владельца приёмки, `for` задаёт адресата очереди или `null`.
Состояние открытой issue определяет `swarm_seed.py` по очереди.

`swarm_seed.py` читает полученный JSON через `--seed`. Для офлайн-проверки
сохраните поле `external_dependencies` из плана отдельным JSON-массивом и
передайте его в `swarm_seed.py validate --queue-snapshot`.
