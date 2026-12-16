# Машинные проверки и «готово»

Дата: 9 декабря 2026, правка wf3 `fix-tools-b`. Черновик инструментов для блокеров Б1 (харнесс) и Б7 (конвейер строк) из readiness-review. «Готово» и хуки ведёт C. S и O принимают свои части чек-листов.

Пути в этом файле — пути игрового репозитория (раскладка ADR-007). В репозитории исследований эти файлы лежат в папке toolkit (pig-game-base/research/architecture/2026-12-09-autonomy-readiness/toolkit), перенос делает `tools/migrate/migrate_toolkit.py`.

Здесь лежат:

- «готово» для 14 типов задач в машинном виде;
- гейт, который запускает проверки и пишет манифест доказательств;
- Stop-хук для Claude Code и Codex;
- проверка приёмки человеком (`accept_check.py`, предложение C5);
- валидаторы: строки, контент, события, звук, картинки Steam;
- перенос toolkit в игровой репозиторий с проверкой путей.

У каждого инструмента есть `--help`, JSON на stdout, коды выхода, красный прогон на заложенных дефектах и зелёный на чистых данных. Логи прогонов лежат в репозитории исследований (ADR-007: доказательства не коммитим в игру): pig-game-base/research/architecture/2026-12-09-autonomy-readiness/toolkit/evidence/gates/.

## Что здесь

| Путь | Что делает | Зависимости |
|---|---|---|
| `tools/dod/dod.schema.json` | Схема файла «готово» | — |
| `tools/dod/<type>.json` | «Готово» для 14 типов: проверки, `applies_to`, `owns`, доказательства, приёмка человеком | — |
| `tools/harness/run_gate.py` | Запускает проверки типа, проверяет границы задачи, пишет `.evidence/<task>/manifest.json` | stdlib |
| `tools/harness/stop_gate.py` | Stop-хук: не даёт агенту закончить без зелёного свежего манифеста; `--check-install` проверяет установку хуков | stdlib |
| `tools/harness/accept_check.py` | Принял ли PR человек из списка, а не агент | stdlib, `gh` |
| `tools/harness/people.json` | Кто люди (S, O, C), кто машинный пользователь и боты | — |
| `tools/harness/gatelib.py` | Общие функции: отпечаток рабочего дерева, id задачи, метки issue, sha256 | stdlib |
| `tools/harness/evidence.schema.json` | Схема манифеста | — |
| `tools/harness/review.schema.json` | Схема `review.json`: ревью другого вендора, привязанное к коммиту и рабочему дереву | — |
| `tools/package.json`, `tools/package-lock.json` | `gltf-validator` 2.0.0-dev.3.10 (Apache-2.0) для гейтов `asset-3d` и `animation`: `npm ci` в `tools/` | Node |
| `.gitignore` (корень) | Приходит с переносом (шаблон `game.gitignore` из toolkit): `.evidence/`, `__pycache__/`, `tools/.venv`, `tools/node_modules` | — |
| `.claude/settings.json` | Блок `hooks.Stop`; при переносе вливается в `.claude/settings.json` | — |
| `tools/harness/codex-hooks.json` | Шаблон для `$CODEX_HOME/hooks.json` (по умолчанию `~/.codex/hooks.json`) | — |
| `tools/loc/check_strings.py` | Гейт CSV локализации, единственный | stdlib, `git` |
| `tools/narrative/lint_event.py` | Гейт событий сюжета | jsonschema |
| `tools/narrative/schema_check.py` | Проверка JSON по схеме для скиллов | jsonschema |
| `content/schemas/` | Схемы контента: черта, событие (одна на всё), модуль | — |
| `tools/content/lint_content.py` | JSON Schema и ссылки для `content/*.json` | jsonschema |
| `tools/content/examples/` | Зелёные и красные примеры, `known_ids.json`, `loc.csv` | — |
| `tools/anim/deathclip/lint_deathclip.py` | Проверка карточек смертей | stdlib |
| `tools/audio/audio_analyze.py` | LUFS, true peak, клиппинг, тишина, длительность, шов петли | numpy, scipy, soundfile, pyloudnorm |
| `tools/store/steam_assets_check.py` | Размеры, форматы, альфа, скриншоты Steam | Pillow |
| `tools/migrate/path-map.json` | Куда идёт каждый файл toolkit (контракт C4) | — |
| `tools/migrate/migrate_toolkit.py` | Перенос и `--check` путей | stdlib |
| `tools/tests/` | Красные и зелёные прогоны всех инструментов | venv |
| `tools/requirements.txt` | Закреплённые версии пакетов | — |

Гейт, хук и `accept_check.py` работают на системном `python3` без пакетов: хук не должен зависеть от venv. Нужен Python 3.13 (проверено на 3.13.3): в нём есть `PurePath.full_match` для масок `**`.

## Быстрый старт

```sh
python3.13 -m venv tools/.venv
tools/.venv/bin/pip install -r tools/requirements.txt
sh tools/tests/run_all.sh        # все красные и зелёные прогоны, логи в .evidence/tests/
```

`run_all.sh` сам узнаёт раскладку. В toolkit он берёт `toolkit/.venv` и пишет логи в `pig-game-base/research/architecture/2026-12-09-autonomy-readiness/toolkit/evidence/gates/`.

Результат 9 декабря 2026 (`fix-tools-b`), 0 неожиданных:

| Набор | Случаев или шагов |
|---|---|
| `redgreen.py`: `check_strings` 10, `lint_content` 6, `audio_analyze` 4, `steam_assets_check` 3, `lint_event` 4, `schema_check` 4, `lint_deathclip` 4 | 35 |
| `test_harness.py`: `run_gate` | 36 |
| `test_harness.py`: `stop_gate` | 45 |
| `test_accept.py` | 19 |

## Как агент закрывает задачу

1. Работает в worktree на ветке `task/<id>-<slug>`. До начала работы в корне лежит `.task.json` с `task` и `type`. Его пишет человек или `tools/harness/claim.py` (в плане) из метки issue `type:<x>`.
2. Запускает гейт своего типа:

   ```sh
   python3 tools/harness/run_gate.py --type text-loc
   python3 tools/harness/run_gate.py --type asset-3d,animation   # задача двух типов
   ```

3. Читает `.evidence/<id>/manifest.json` и логи `.evidence/<id>/logs/<check>.log`, чинит красное, запускает снова.
4. Кладёт вложения, которых требует «готово». `review.json` пишет агент другого вендора (задачу делал Claude — ревьюит Codex, и наоборот) по схеме `tools/harness/review.schema.json`:

   ```sh
   python3 tools/harness/run_gate.py --fingerprint   # {"commit": ..., "worktree_tree": ...} -> reviewed_commit, worktree_tree
   ```

   Ревью засчитывается, только если в нём есть все поля (вендор, модель, id сессии, коммит, отпечаток дерева, пересчитанные числа, вердикт), `reviewed_commit` = HEAD, `worktree_tree` = текущий отпечаток, вендор не равен `agent_vendor` из `.task.json` (или `--agent-vendor`), все числа совпали и вердикт `ok`. Иначе вложение красное: `review_self_review`, `review_stale_commit`, `review_stale_tree`, `review_missing_field:<поле>`, `review_number_mismatch:<метрика>`, `review_agent_vendor_unknown`. Stop-хук дополнительно блокирует (`self_review`), если ревью написал вендор той же сессии, что пытается закончить.
5. Пробует закончить. Stop-хук пропускает только свежий зелёный манифест.
6. PR принимается по `AGENTS.md` §8 и ADR-017: для кода нужно ревью другого участника, слияние выполняет менеджер через `gh pr merge` на проверенном SHA; `human-gate` сливает человек.

Коды выхода `run_gate.py`:

| Код | Статус | Значение |
|---|---|---|
| 0 | `green` | Все проверки прошли, вложения на месте, непостроенных проверок нет |
| 1 | `red` | Проверка упала (код выхода, таймаут, нет файла доказательства), нет вложения, или файл вне границ типа (`gate.scope`) |
| 3 | `incomplete` | Всё готовое прошло, но в «готово» есть проверки со статусом `planned` |
| 3 | `partial` | Запуск с `--only`: такой манифест хук не принимает |
| 4 | `needs_human` | Unity CLI ответил кодом, который «готово» отдаёт человеку (18, 3, 4, `OPEN_BLOCKED_BY_DIALOG*`). Не повторять, звать человека |
| 2 | — | Ошибка вызова: нет DoD, нет id задачи, не git, тип не совпадает с `.task.json` |

### Границы задачи: нельзя выбрать удобный тип

Раньше агент мог поменять арт и прогнать гейт типа `legal`, где проверок почти нет. Теперь:

- каждый изменённый файл (и удалённый тоже) должен подходить под `applies_to` одного из выбранных типов. Иначе проверка `gate.scope` красная и перечисляет файлы;
- всегда можно менять только `progress.md`, `.task.json` и `provenance.jsonl`;
- `--type a,b` объединяет границы и запускает проверки обоих типов;
- набор типов должен совпасть с `.task.json`, иначе код 2;
- `stop_gate.py` сверяет тип манифеста с `.task.json` и, с `--check-issue-label`, с метками issue;
- у файла может быть хозяин (`owns` в файле типа). Хозяин — тип, чей подходящий шаблон длиннее до первого `*`. Если хозяина нет среди выбранных типов, `gate.scope` красный (`owned_elsewhere`).

| Файлы | Хозяин | Почему |
|---|---|---|
| `tools/assets/data/**` (спеки моделей), `content/art/**`, `game/Assets/Art/**` | `asset-3d` | Спеку нельзя провести как `code` или `tooling` мимо сборки и листа для S |
| `content/anim/**`, `content/art/rigs/**`, `content/deathclips/**`, `content/sim/death_causes.json` | `animation` | |
| `content/art/vfx/**`, `content/lighting/**` | `vfx-lighting` | |
| `tools/**` (кроме спек), `tools/assets/data/budgets.json`, `tools/assets/data/palettes/**`, `content/schemas/**`, `.claude/**`, `.agents/**`, `.codex/**`, `.github/**`, `.gitignore`, `AGENTS.md`, `CLAUDE.md` | `tooling` | Эти файлы задают гейт: пороги, бюджеты, проверки, хуки. Агент не ослабит их внутри своей задачи |

`code` теперь покрывает только код игры: `game/Assets/**/*.cs`, `*.asmdef`, `game/Packages/**`, `game/ProjectSettings/**`, `sim/**`. Инструменты, документы и настройки агентов — тип `tooling` (принимает C). Его проверки: `tools/tests/run_all.sh`, `migrate_toolkit.py --check-only`, а при изменении кода `tools/assets` или `tools/anim` — полный красный и зелёный прогон `build_models.py` и `run_all.sh`. Задача, которая меняет и генератор, и спеку, идёт как `--type asset-3d,tooling`. Первый PR с переносом toolkit — `--type tooling,asset-3d`: он добавляет инструменты и спеки моделей.

### Ошибки Unity CLI

У Unity-проверок в «готово» есть поле `on_error_code`. Числа — код выхода процесса `unity`, строки ЗАГЛАВНЫМИ — `errors[0].code` из JSON-ответа (`*` в конце — префикс). Строковое совпадение важнее. Коды взяты из таблицы «Коды возврата» (pig-game-base/architecture/unity/toolchain.md).

| Код | Действие | Что делает гейт |
|---|---|---|
| 18 (модальное окно), 3, 4 (вход, лицензия), `OPEN_BLOCKED_BY_DIALOG*` | `needs_human` | Сразу `overall: needs_human`, код 4. Хук отвечает `continue: false`: ход заканчивается, агенту не предлагается повторить |
| 12 (редактор не ответил), 17 (занят), 7 (сеть) | `retry` | Запускает `until_ready_cmd` (`unity status --until-ready --project-path <абсолютный путь>/game --format json --timeout 300`), потом повторяет проверку. Не больше `retry_max` (2) раз, потом `red` |
| 8 и прочие | — | `red` сразу |

Если сам `unity status --until-ready` попал на окно (код 18 или `OPEN_BLOCKED_BY_DIALOG*`), проверка тоже `needs_human`. Код 12 в песочнице Codex чаще значит, что песочница не пускает к редактору (AGENTS.md). Повторы его не вылечат, поэтому их не больше двух.

Политику проверяет поддельный `unity` в `PATH` (`test_harness.py`, раздел Unity): 18; 6 с `OPEN_BLOCKED_BY_DIALOG`; 3; 12 и успех; 17 три раза; 12 и окно на `until-ready`; 8. Настоящий Unity не запускался.

## «Готово» по типам

`ready` — инструмент есть и прошёл красный и зелёный прогон. `planned` — цель, её строит задача из колонки «Когда» в файле типа. Пока в типе есть `planned`, гейт отдаёт `incomplete`.

| Тип | ready | planned | Готовые проверки | Принимает |
|---|---|---|---|---|
| `code` | 1 | 6 | `repo.progress_updated` (встроенная) | — (видимое игроку — O или C) |
| `tooling` | 4 | 0 | `tooling.tests`, `tooling.migrate_check`, `tooling.assets_suite`, `tooling.anim_suite` | C |
| `asset-3d` | 1 | 2 | `asset.build` | S |
| `animation` | 2 | 2 | `anim.check`, `anim.deathclip_lint` | S |
| `level-module` | 1 | 3 | `content.lint_modules` | S |
| `design-data` | 1 | 2 | `content.lint` | S |
| `text-loc` | 2 | 4 | `loc.check_strings`, `narrative.lint_event` | S; юридические тексты — O |
| `audio` | 1 | 3 | `audio.analyze` | S, C |
| `ui` | 1 | 4 | `ui.strings` | S |
| `release` | 1 | 3 | `store.assets` | O, S |
| `network` | 0 | 4 | — | C |
| `vfx-lighting` | 0 | 4 | — | S |
| `perf` | 0 | 3 | — | C |
| `legal` | 0 | 5 | — | O |

Все 14 файлов проходят `tools/dod/dod.schema.json` (случай `lint_content` → «DoD files validate»). Схема требует `red_test` у каждой `ready`-проверки и `planned_in` у `planned`.

`asset.build` собирает только изменённое: `run_gate` передаёт изменённые файлы в `build_models.py --changed`. Лист `models/contact_sheet.png` показывает только изменённые ассеты, листы 4 видов `models/sheets/<id>.png` каждого изменённого ассета становятся обязательными вложениями (`report_attachments` из `models/summary.json`). Сквозной прогон `asset-3d` и `animation` через `run_gate.py` в перенесённом репозитории — в `check_all.sh` папки прогона (журнал `pig-game-base/research/architecture/2026-12-09-autonomy-readiness/toolkit/evidence/final/`).

## Манифест доказательств

Файл `.evidence/<task>/manifest.json` пишет только `run_gate.py`. Схема — `tools/harness/evidence.schema.json`.

| Поле | Что хранит |
|---|---|
| `overall`, `red`, `planned` | Итог (`green`, `incomplete`, `partial`, `red`, `needs_human`) и списки упавших и непостроенных проверок |
| `types` | Все типы задачи при `--type a,b` |
| `checks[]` | Команда, статус (в том числе `needs_human`), код выхода последней попытки, `errors0_code`, `attempts` при повторах, время, лог, сводка |
| `attachments[]` | Вложения из «готово»: есть ли, sha256 |
| `files[]` | sha256 и размер каждого файла в `.evidence/<task>/` |
| `dod.sha256` | Хэш файла «готово» на момент прогона |
| `repo.worktree_tree` | Хэш git-дерева всего рабочего каталога без `.evidence/`, включая неотслеживаемые файлы |

`worktree_tree` считается через временную копию индекса (`GIT_INDEX_FILE`, `git add -A`, `git write-tree`), настоящий индекс не трогается. Любая правка любого файла после прогона меняет хэш.

## Stop-хук

`stop_gate.py` читает JSON хука со stdin и решает:

| Причина | Когда | Ответ |
|---|---|---|
| — | Не git, не ветка задачи, или изменений нет и манифеста нет | Пропустить |
| `no_task_json` | С `--require-task-json`: изменения есть, а типа нет ни в `.task.json`, ни в метке issue | Блок |
| `no_manifest` | Есть изменения, нет манифеста | Блок |
| `bad_manifest` | Манифест не читается, неполный или от другой задачи | Блок |
| `wrong_type` | `.task.json` или метка issue говорят о другом типе | Блок |
| `label_mismatch` | С `--check-issue-label`: метки `type:<x>` не совпадают с `.task.json` | Блок |
| `label_unavailable` | С `--check-issue-label`: `gh` не прочитал issue | Блок (fail closed) |
| `needs_human` | Гейт получил от Unity код, отданный человеку | `continue: false` сразу |
| `red` | Гейт красный: список проверок и путей к логам | Блок |
| `partial` | Гейт запускали с `--only` | Блок |
| `incomplete` | Есть `planned`-проверки | Блок; пропуск с `--accept-incomplete` |
| `stale_dod` | Файл «готово» изменился после прогона | Блок |
| `stale_tree` | Любой файл изменился после прогона | Блок |
| `evidence_changed` | Файл доказательства пропал или изменён | Блок |
| `self_review` | `review.json` написал вендор этой же сессии (`--vendor` хука) | Блок |
| `internal_error` | Сам хук упал | Блок (fail closed) |

Блок — это `{"decision": "block", "reason": "..."}` с кодом выхода 0. Причина становится следующим сообщением агенту. Оба вендора документируют этот формат для Stop ([Claude Code](https://code.claude.com/docs/en/hooks), [Codex](https://developers.openai.com/codex/hooks), проверено 9 декабря 2026).

Защита от петли: если хук блокирует больше `--max-blocks` (3) раз подряд в одном ходе (`stop_hook_active: true`), он отдаёт `{"continue": false, "stopReason": "..."}`. В `.evidence/<task>/stop_gate_state.json` пишется `needs_human: true`. Новый ход начинает счёт с 1.

В обоих конфигах стоят `--accept-incomplete --require-task-json`. C убирает `--accept-incomplete`, когда у типов не останется `planned`. `--check-issue-label` C включает, когда `gh` на машинах агентов вошёл под машинным пользователем.

### Claude Code

При переносе `.claude/settings.json` вливается в `.claude/settings.json`. Команда:

```json
"command": "python3 \"${CLAUDE_PROJECT_DIR}/tools/harness/stop_gate.py\" --vendor claude --accept-incomplete --require-task-json"
```

Путь только через `CLAUDE_PROJECT_DIR`: при неверном пути `python3` выходит с кодом 2, и это ненадёжно блокирует. `--check-install` проверяет путь.

### Codex: хук на уровне пользователя

Codex читает хуки из двух слоёв: пользовательского `$CODEX_HOME/hooks.json` и проектного `.codex/hooks.json` ([Codex hooks](https://developers.openai.com/codex/hooks), проверено 9 декабря 2026). Проектный слой не используем:

- внутри git worktree Codex молча игнорирует проектный `.codex/hooks.json` ([openai/codex#27133](https://github.com/openai/codex/issues/27133), открыт на 9 декабря 2026), а каждая линия агента — worktree;
- проектные настройки Codex держим на уровне пользователя (pig-game-base/architecture/unity/toolchain.md, раздел про Codex; [openai/codex#64487](https://github.com/openai/codex/issues/64487)).

Поэтому:

1. Источник правды — шаблон `tools/harness/codex-hooks.json` в репозитории.
2. Человек на каждой машине копирует его в `~/.codex/hooks.json` (или `$CODEX_HOME/hooks.json`) и один раз доверяет хуку в `/hooks`. Изменённый хук Codex молча пропускает, пока ему снова не доверят.
3. Хук срабатывает во всех репозиториях. Команда ищет `tools/harness/stop_gate.py` в корне текущего git. Если его нет, печатает `{}` и выходит с 0 (проверено в логе).
4. `--vendor codex` при пропуске печатает `{}`: Codex на Stop ждёт JSON на stdout.
5. `stop_gate.py --check-install --repo <worktree>` (задача env-check 1.3) находит:

| Код | Проблема |
|---|---|
| `claude_hook_missing`, `claude_hook_path`, `claude_vendor_flag`, `claude_settings_unreadable` | Хук Claude отсутствует или вызван неверно |
| `codex_hook_missing`, `codex_hook_path`, `codex_vendor_flag` | В `$CODEX_HOME/hooks.json` нет хука или он вызван неверно |
| `codex_hook_drift` | Пользовательский хук отличается от шаблона в репозитории |
| `codex_hook_duplicate` | Хук запускает гейт дважды |
| `codex_project_hooks` | В репозитории есть `.codex/hooks.json`: в worktree он не работает, удалить |
| `hook_flags_differ`, `hook_flag_missing` | У Claude и Codex разные флаги гейта, или нет `--require-task-json` |

Доверие через `/hooks` снаружи проверить нельзя. Это ручной шаг в отчёте (`manual`).

### Чего хук не делает

- Не защищает от агента, который нарочно подделает манифест. Проверки автора, CI и ревью PR выполняются по `AGENTS.md` §8; автоматического повторного гейта при слиянии нет (ADR-017).
- `.task.json` агент технически может переписать. Страховка: `gate.scope` (файлы вне типа красные) и `--check-issue-label` (тип из метки issue, которую ставит человек).
- После `needs_human` агент может снова вызвать `run_gate.py` руками. Хук это не ловит. Правило — в AGENTS.md: код 18 не повторять.

## Историческая проверка приёмки: `accept_check.py`

Предложение C5 отклонено (ADR-007), метка `accepted` отменена ADR-017. Ниже описан сохранённый аудит исторических данных; он не является условием слияния. Текущий режим по умолчанию — `--require approve`, для исторических меток нужен явный `--require label` или `--require any`.

Идея: агенты пушат, открывают PR и пишут комментарии с отдельного машинного пользователя GitHub. Принимает только человек своей учёткой: метка `accepted` или Approve. Условия GitHub разрешают одну бесплатную машинную учётку на человека, только для автоматических задач; отвечает за неё тот, кто её завёл ([GitHub Terms of Service, B.3](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#3-account-requirements)).

```sh
python3 tools/harness/accept_check.py --repo <owner>/<name> --pr 123 --out .evidence/<id>/accept.json
python3 tools/harness/accept_check.py --repo <owner>/<name> --pr 123 --require-role O   # юридические тексты
```

Данные — `gh api`, только чтение: PR (автор, head sha), timeline (`labeled`, `unlabeled`, `committed`), reviews ([timeline](https://docs.github.com/en/rest/issues/timeline), [reviews](https://docs.github.com/en/rest/pulls/reviews)).

| Правило | Принято, если |
|---|---|
| Метка | Последнее событие метки — `labeled`; поставил человек из `people.json`, не автор PR и не агент; после метки нет коммитов |
| Approve | Последний отзыв этого человека — `APPROVED`, и его `commit_id` равен текущему head |
| `--require-role O` | Принял человек с ролью O |

`tools/harness/people.json` заполняет O по своей карточке: логины S, O, C и машинного пользователя, `confirmed: true`. Пока там `REPLACE_ME` или `confirmed: false`, проверка выходит с кодом 2 (fail closed). Один логин и в людях, и в агентах — тоже код 2.

Коды выхода: 0 принято, 1 не принято (причины в JSON), 2 ошибка вызова, данных или `people.json`.

Ограничение исторического режима метки: дату коммита задаёт автор, поэтому проверка «нет коммитов после метки» слабая. Approve к head SHA этого недостатка не имеет.

## Валидаторы

### `tools/loc/check_strings.py`

Один гейт строк. Отдельный `lint_strings.py` из скилла локализации удалён, его 4 правила перенесены сюда.

```sh
python3 tools/loc/check_strings.py content/loc --actions content/input/actions.json \
  --glossary content/glossary.csv --baseline-ref origin/main \
  --pseudo-out .evidence/<id>/pseudo --out .evidence/<id>/loc_report.json
```

Колонки CSV: обязательные `key, context, max_chars, en, ru, origin_en, origin_ru, status`; формы `en_one, en_other, ru_one, ru_few, ru_many, ru_other`; дальше `source_ref`, `notes`. UTF-8 без BOM. Таблица — файл `content/loc/<table>.csv`. В папке пропускаются `glossary.csv` и `*.pseudo.csv`.

| Код | Ошибка или предупреждение | Правило |
|---|---|---|
| `missing_en`, `missing_ru` | ошибка | Покрытие en = ru = 1.0 |
| `placeholder_mismatch` | ошибка | Плейсхолдеры `{name}` одинаковы во всех формах обоих языков |
| `input_token_mismatch`, `bad_input_token`, `unknown_input_action` | ошибка | Токены `{input:<action>}` одинаковы, действие есть в `actions.json` |
| `plural_missing_form`, `plural_count_missing` | ошибка | У множественной строки есть все формы, `{n}` есть в `ru_one`, `ru_few`, `ru_many`, `en_other` |
| `literal_key_name` | ошибка | Нет `LMB`, `ЛКМ`, `Press E`, `[E]`, `A button`, `RT`…: подсказки берутся из устройства |
| `over_max_chars` | ошибка | Длина ≤ `max_chars`; плейсхолдер = 4 символа, `{input:...}` = 2 |
| `bad_key`, `duplicate_key` | ошибка | Ключ `^[a-z0-9_]+(\.[a-z0-9_]+){2,}$`, уникален во всех таблицах |
| `key_table_mismatch` | ошибка | Первая часть ключа равна имени таблицы: `ui.menu.play` — в `ui.csv` |
| `bad_origin` | ошибка | `origin_en`, `origin_ru` из списка: `human`, `ai_draft`, `ai_translated`, `ai_edited_by_human` |
| `bad_status`, `not_accepted` | ошибка | `status` из `draft, review, accepted` (контракт C2); `--require-accepted` для сборки с M4 |
| `glossary_forbidden` | ошибка | В тексте нет запрещённого слова из `--glossary` |
| `legal_locked_changed`, `legal_locked_removed` | ошибка | Строка с пометкой `legal-locked` в `notes` не изменена и не удалена против `--baseline-ref` (или `--baseline`); снятая пометка — тоже изменение |
| `bom`, `bad_max_chars`, `missing_column`, `bad_glossary` | ошибка | Формат файла |
| `legal_approval_claimed` | предупреждение | В `notes` есть `legal-approved:O`. Это только заявка: подтверждает `accept_check.py --require-role O` |
| `no_glossary`, `no_baseline` | предупреждение | Нет файла глоссария или неизвестна база для сравнения |
| `plural_missing_other`, `plural_forms_identical` | предупреждение | `ru_other` для дробей; одинаковые формы подозрительны |
| `pseudo_over_max`, `missing_context` | предупреждение | Псевдо длиннее `max_chars`: смотреть раскладку |

Псевдолокаль: акценты, `⟦ ⟧`, добивка до ≥ 140% длины. Коды выхода: 0 — нет ошибок, 1 — есть (или предупреждения при `--strict`), 2 — ошибка вызова.

### События сюжета: одна схема

Схема событий одна: `content/schemas/event.schema.json` (контракт C3). По ней работают и `lint_content.py`, и `lint_event.py`, отдельной схемы в скилле больше нет.

- Обязательные поля: `id`, `stage`, `kind`, `trigger`, `conditions`, `weight`, `players`, `effects`, `cutsceneId`, `textKeys`, `lore`, `humorSource`.
- Префикс `id` равен стадии. Случайному событию нужны `weight > 0` и `cooldownRuns ≥ 1`. Лор с доказательством S или E требует `sourceIds`.
- Длина катсцены зависит от формата; `third_person_cut` обязан пропускаться.
- Файл называется `<id>.event.json`.

```sh
tools/.venv/bin/python tools/narrative/lint_event.py content/narrative --schema content/schemas/event.schema.json \
  --strings content/loc --report .evidence/<id>/lint_event.json
```

Коды: `json_parse`, `schema`, `loc_missing`, `duplicate_id`, `file_name`. Без jsonschema — код 2. Пустая папка — PASS, «0 events».

### `tools/content/lint_content.py`

```sh
tools/.venv/bin/python tools/content/lint_content.py content/ --schemas content/schemas --known-ids content/known_ids.json --loc content/loc --out report.json
```

- Схему выбирает по имени файла `<id>.<kind>.json` → `content/schemas/<kind>.schema.json` или по полю `$schema`. Файл без схемы — ошибка `no_schema`.
- Свои ключевые слова: `x-ref: "<kind>"` — id из проверенных файлов или `--known-ids`; `x-loc: true` — ключ есть в CSV из `--loc`.
- Ключи строк — во множественном числе по таблице: `traits.*`, `events.*`, `modules.*`.
- Коды: `json_parse`, `no_schema`, `schema`, `duplicate_id`, `ref_missing`, `loc_missing`, `semantic`; предупреждения `ref_unchecked`, `loc_unchecked`.

### `tools/anim/deathclip/lint_deathclip.py`

`--causes-file` обязателен: без него код 2. Список причин смерти — `content/sim/death_causes.json`. Подробности — в скилле `death-clip`.

### `tools/audio/audio_analyze.py`

```sh
tools/.venv/bin/python tools/audio/audio_analyze.py assets/audio/ --profile auto --out report.json
```

Профиль выбирается по пути (`/sfx/`, `/ui/`, `/loops/`, `/amb/`, `/music/`, суффиксы `_loop`, `_music`) или флагом `--profile`. Пороги — предложение; S и C утверждают их в 2.18.

| Профиль | Длительность, с | True peak | Тишина в начале / в конце | Громкость | Шов петли |
|---|---|---|---|---|---|
| `oneshot` | 0.15–4 | ≤ −1 dBTP | ≤ 20 мс / ≤ 300 мс | — | — |
| `ui` | 0.03–1.5 | ≤ −1 dBTP | ≤ 10 / ≤ 200 мс | — | — |
| `loop` | 20–600 | ≤ −1 dBTP | ≤ 10 / ≤ 10 мс | — | кривизна на стыке ≤ 4× обычной или < −40 dBFS; RMS краёв ±3 dB |
| `music` | 30–900 | ≤ −1 dBTP | ≤ 50 мс / ≤ 3 с | −20 ± 1 LUFS | — |

Громкость — ITU-R BS.1770-4 через pyloudnorm. True peak — передискретизация ×4. Калибровка синусами — в логе.

### `tools/store/steam_assets_check.py`

```sh
tools/.venv/bin/python tools/store/steam_assets_check.py marketing/store/current --out report.json
```

Размеры сверены 9 декабря 2026 со страницами Valve: [store assets](https://partner.steamgames.com/doc/store/assets/standard), [library assets](https://partner.steamgames.com/doc/store/assets/libraryassets). Формат проверяется по байтам. Текст на капсулах и «только геймплей» — ручные проверки в `manual_checks` для O и S.

## Перенос в игровой репозиторий

Карта путей — `tools/migrate/path-map.json` (контракт C4). Правила идут по порядку, побеждает первое.

| В toolkit | В игре |
|---|---|
| `tools/**` | `tools/**` |
| `content/schemas/**` | `content/schemas/**` |
| `.claude/settings.json` | вливается в `.claude/settings.json` |
| `tools/harness/codex-hooks.json` | остаётся шаблоном; человек копирует в `$CODEX_HOME/hooks.json` |
| `blender/**`, `tools/anim/**` | `tools/assets/**`, `tools/anim/**` |
| `checks/*.py`, `checks/*.js` / `checks/*.md` | `tools/assets/checks/` / `docs/checks/` |
| `skills/<name>/SKILL.md` | `.claude/skills/<name>/SKILL.md` и `.agents/skills/<name>/SKILL.md` |
| скрипты и примеры `narrative-event`, `localization`, `death-clip` | `tools/narrative/`, `tools/loc/`, `tools/anim/deathclip/` |
| `docs/cards/**` | `docs/cards/**` |
| `templates/issue-*.md`, `tools/cards/check_cards.py`, прочие шаблоны | `.github/ISSUE_TEMPLATE/`, `tools/cards/`, `docs/templates/` |
| `evidence/**`, `.venv`, `check_all.sh`, `README.md` (индекс прогона) | не переносятся: доказательства цитируются как pig-game-base/research/architecture/2026-12-09-autonomy-readiness/… |

Скиллы Claude Code ищет в `.claude/skills/` ([документация](https://code.claude.com/docs/en/skills)), Codex — в `.agents/skills/` от текущей папки до корня репозитория ([документация](https://developers.openai.com/codex/skills), проверено 9 декабря 2026).

```sh
python3 tools/migrate/migrate_toolkit.py --target <пустая папка> --check --report migrate.json
python3 tools/migrate/migrate_toolkit.py --target <папка> --check-only     # проверить уже перенесённое
python3 tools/migrate/migrate_toolkit.py --target . --check-only          # то же изнутри репозитория игры (так работает tooling.migrate_check)
```

`--check` ищет в переносимых текстах (`*.md`, `tools/dod/*.json`, `.claude/settings.json`, шаблон Codex):

- пути, которые начинаются с папки toolkit, вне цитаты исследований (`pig-game-base/research/architecture/...`);
- пути под `tools/`, `content/schemas/`, `docs/cards/`, `docs/templates/`, `docs/checks/`, `.claude/skills/`, `.agents/skills/`, `.github/ISSUE_TEMPLATE/`, которых нет в цели;
- относительные ссылки Markdown, которые никуда не ведут.

Инструменты из плана (`tools/harness/claim.py`, `tools/loc/coverage.py` и др.) и папки, которые создаёт установка (`tools/.venv`, `tools/node_modules`), отчёт показывает как `PLANNED`, не как промахи. Коды выхода: 0 чисто, 1 промахи, конфликты или файлы без правила, 2 ошибка вызова. При копировании цель внутри toolkit скрипт отвергает. `--check-only` ничего не копирует, поэтому работает и на самом репозитории игры (`--target .`).

### Подключение к CI и приёмке PR

1. Перенести toolkit: `migrate_toolkit.py --target <репозиторий игры> --check`. Первый PR — `--type tooling,asset-3d`.
2. Установка: `python3.13 -m venv tools/.venv && tools/.venv/bin/pip install -r tools/requirements.txt`, затем `npm ci` в `tools/` (версия валидатора закреплена в `tools/package-lock.json`). `.gitignore` приходит с переносом (шаблон `game.gitignore`): `.evidence/`, `__pycache__/`, `tools/.venv`, `tools/node_modules`. Без косой черты в конце у двух последних: venv или `node_modules` по символической ссылке для git — файл, а не папка.
3. На каждой машине: `~/.codex/hooks.json` ← `tools/harness/codex-hooks.json`, доверить в `/hooks`. Проверить `stop_gate.py --check-install`.
4. Приёмка и слияние — по `AGENTS.md` §8 (ADR-017): проверки автора и CI, ревью другого участника для кода, `gh pr merge` на проверенном SHA. Для `human-gate` решение принимает и сливает человек.
5. В CI на каждый PR, меняющий `tools/`: `sh tools/tests/run_all.sh`. Красный прогон обязан оставаться красным.

## Не проверено

- Хуки не запускались внутри живых сессий Claude Code и Codex, в том числе под app-server T3. Проверены скрипты на JSON хука и настоящие строки команд обоих конфигов через `sh -c`.
- `accept_check.py` в живом режиме (`gh api`) не запускался: только записанные ответы (`tools/tests/fixtures/accept/`). Форма ответов взята из документации GitHub REST, не из живого API.
- `--check-issue-label` проверен с поддельным `gh` в `PATH`, не с настоящим GitHub.
- Политика ошибок Unity проверена с поддельным `unity`. Настоящий Unity CLI в этом прогоне не запускался.
- Windows не проверялся: `python3` в команде хука, `sh -c` для Codex, пути с обратной косой чертой.
- Ревью `review.json` проверяется по форме, коммиту, дереву и вендору. Что его написал именно другой вендор, а не тот же агент под чужим именем, гейт доказать не может: нужна подпись или запуск ревью из CI.
- `jobs.models.json` принадлежит `asset-3d`: его меняет каждая новая модель. Удаление красных задач ловит `--min-red 14` в команде `asset.build` (файл DoD принадлежит `tooling`), но подмену красной задачи на безобидную гейт не видит.
- Пороги звука, диапазоны схем контента и длины плейсхолдеров — предложения, их утверждают S и C.
- Скорость гейта на реальном репозитории с LFS не мерилась.
