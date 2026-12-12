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
```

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
