# Скиллы и встроенные тулзы — `pig-game-development`

Единый реестр проектных скиллов и скриптов ускорения/экономии.
*(Состав субагентов-ролей вынесен в [subagents.md](subagents.md), без дублирования.)*

Перед стартом каждого майлстоуна менеджер **один раз** просматривает этот файл, чтобы сразу задействовать готовые скрипты и не тратить токены на повторный поиск.

**Маркировка происхождения (`Origin`):**
- `home` — домашний (проектный) скилл или скрипт из этого репозитория.
- `external` — пользовательский скилл или инструмент из личного каталога контрибьютора; автоматически логируется в `logs/sessions/` с пометкой `origin: "external"` и попадает в сводку `README.md`.

---

## 1. Проектные скиллы (`.agents/skills/`)

| Скилл | Origin | Когда использовать | Путь |
| :--- | :---: | :--- | :--- |
| `dev-analytics` | `home` | Collect and deliver development analytics | `.agents/skills/dev-analytics/SKILL.md` |
| `continue-work` | `home` | Основной цикл роя по фразе «продолжи работу»: синхронизация → своя работа → ревью чужих PR → слияние (`gh pr merge`) → захват следующей задачи → нарезка → остановка с чекпоинтом и отчётом человеку | `.agents/skills/continue-work/SKILL.md` |
| `epic-close-report` | `home` | Документальный отчёт при завершении эпика «Маяка»: `pig-game-base/log/epics/<EPIC_ID>-report.md` по шаблону `epic-report.template.md`, строка в `log/epics/README.md`, `status: "done"` в `epics.json`; запускается по `needs_report` из `tools/swarm_progress.py` | `.agents/skills/epic-close-report/SKILL.md` |
| `milestone-kickoff` | `home` | Одноразовый ритуал старта майлстоуна: `library.md`, `skills.md`, `agents.md`, ADR, создание `worktree`; лимиты роя (<=3 майлстоунов на рой; на время демо предел снят, калибровка №2, `docs/swarm/calibration.md`) | `.agents/skills/milestone-kickoff/SKILL.md` |
| `task-delegation` | `home` | Оформление брифа по `templates/task-brief.md` (для задач роя — ссылка на issue и ID роадмапы), контроль лимитов (задачи и открытые PR участника — без предела, калибровка №1; <=6 субагентов на сессию; майлстоуны — без предела на время демо, калибровка №2, `docs/swarm/calibration.md`), сбор телеметрии | `.agents/skills/task-delegation/SKILL.md` |
| `parallel-qa-run` | `home` | Разбиение и параллельный прогон независимых тестов без `fail-fast` | `.agents/skills/parallel-qa-run/SKILL.md` |
| `checkpoint-handoff` | `home` | Сохранение и возобновление состояния по `templates/checkpoint.md`; в рое чекпоинт публикуется комментарием в issue (`tools/swarm_claim.py checkpoint`), возобновление — с любой машины | `.agents/skills/checkpoint-handoff/SKILL.md` |
| `unity-safe-edit` | `home` | Безопасная работа с `.unity`, `.prefab`, `.asset`, `.meta` и GUID | `.agents/skills/unity-safe-edit/SKILL.md` |
| `library-maintenance` | `home` | Регламент работы `library-supervisor`: сбор логов сессий, пересборка `README.md`, чистка дублей; синхронизация отдельным PR под замком `SW-SYNC`, когда нужна свежая сводка | `.agents/skills/library-maintenance/SKILL.md` |
| `milestone-retro-log` | `home` | Формирование рекомендаций в `pig-game-base/log/` в конце майлстоуна (файл — только запись; по каждой рекомендации задача или PR со ссылкой рядом) | `.agents/skills/milestone-retro-log/SKILL.md` |
| `heavy-research` | `home` | Тяжёлые исследования (Workflow, deep research, фактчекинг) этапами с остановкой по лимиту: проверка остатка (`scripts/limits.py`) перед каждым этапом, чекпоинты в `pig-game-base/research/architecture/<run>/`, шаблон `templates/staged-workflow.js` | `.agents/skills/heavy-research/SKILL.md` |
| `machine-inventory` | `home` | Один раз на машину: опись железа в `docs/team/machines.yaml` через PR (задача 0.7). Хук `pig-sync.sh` напоминает, пока отметки нет | `.agents/skills/machine-inventory/SKILL.md` |
| `anim-clips` | `home` | Создание и проверка анимационных клипов из спецификации: контакт ног, петли, движение корня и визуальные доказательства | `.agents/skills/anim-clips/SKILL.md` |
| `death-clip` | `home` | Описание ролика смерти по причине и уровню жестокости, проверка спецификации и анимационных данных | `.agents/skills/death-clip/SKILL.md` |
| `localization` | `home` | Создание, перевод и проверка строк en/ru, форм множественного числа, глоссария и токенов ввода | `.agents/skills/localization/SKILL.md` |
| `model-character` | `home` | Генерация и правка моделей людей и собак; риг и анимация описаны отдельно | `.agents/skills/model-character/SKILL.md` |
| `model-pig` | `home` | Модель свиньи по породе, стадии и кондиции с морфами веса | `.agents/skills/model-pig/SKILL.md` |
| `model-prop` | `home` | Генерация и правка статичных предметов фермы в стиле игры | `.agents/skills/model-prop/SKILL.md` |
| `narrative-event` | `home` | Создание событий и развилок по общей схеме с проверкой ключей локализации | `.agents/skills/narrative-event/SKILL.md` |
| `rig-quadruped` | `home` | Создание и проверка рига и привязки тела четвероногого или серого человекоподобного персонажа | `.agents/skills/rig-quadruped/SKILL.md` |
| `pig-game-project` | `home` | Навигация по двум репозиториям проекта, правилам и закреплённому контексту задачи | `.agents/skills/pig-game-project/SKILL.md` |
| `workflow-authoring` | `home` | Создание и правка рабочих процедур, скиллов, ролей и шаблонов по запросу | `.agents/skills/workflow-authoring/SKILL.md` |
| `orchestration-audit` | `home` | Аудит оркестрации, навыков и ролей по свидетельствам с проверкой актуальности обратной связи | `.agents/skills/orchestration-audit/SKILL.md` |

В среде T3 общие `t3-delegation` и `t3-checkpoint-handoff` дополняют соответственно проектные `task-delegation` и `checkpoint-handoff`: актуальные правила среды и разрешения проверяются отдельно. Запись исторического имени `continue-work:home` сохраняется как есть и не считается автоматически использованием `continue-work`.

---

## 2. Встроенные тулзы и скрипты (`tools/`)

Скрипты выполняют детерминированные операции локально за **0 токенов**, ускоряют работу и убирают человеческие/агентские ошибки подсчёта.

| Скрипт / тулза | Origin | Что делает | Какую экономию даёт |
| :--- | :---: | :--- | :--- |
| `tools/dev_analytics.py` | `home` | Collect and deliver development analytics | Event reporting |
| `tools/contributor.py` | `home` | Проверяет/создаёт профиль контрибьютора в `logs/contributors/<handle>.json` | Быстрый онбординг без ручных правок JSON |
| `tools/timer.py` | `home` | Замеряет чистое активное время работы агента/субагентов (start/stop, без пауз ожидания человека; умеет импортировать интервалы `startedAt`/`completedAt`) | Точный учёт реального времени работы |
| `tools/log_session.py` | `home` | Создаёт обязательный лог сессии `logs/sessions/<date>_<handle>_<milestone>_<id>.json` (схема v2) с моделью, `effort`, необязательной телеметрией и `home`/`external` ресурсами. Подкоманды: `init`, `add-task`, `add-event` (события роя в `swarm_events`), `finish` (блок `swarm`: причина остановки, лимиты), `from-json`, `publish` (один завершённый лог в `main` без PR) | 0 merge-конфликтов, автоматический расчёт цены, события роя без ручного JSON |
| `tools/supervisor_sync.py` | `home` | Инструмент `library-supervisor`: агрегирует все `logs/sessions/*.json`, обновляет профили всех контрибьюторов, пересобирает 4 таблицы (включая «Рой») + сводку в `README.md`, проверяет битые ссылки и дубли | 0 токенов на пересчёт статистики и обновление `README.md` |
| `tools/pricing.json` | `home` | Справочник API-тарифов ($/1M input, cached, output) для Claude / Gemini / GPT / DeepSeek с датой актуальности | Единый честный пересчёт API-эквивалента для всей команды |
| `tools/kb_lookup.py` | `home` | Быстрый поиск по `pig-game-base` (разделы, ADR, решения Р1–Р35) с компактным выводом | В 3–5× меньше входных токенов на чтение базы знаний |
| `tools/parallel_test_runner.py` | `home` | Параллельный запуск независимых тест-сьютов (EditMode / PlayMode / Python-утилиты / шарды) **без `fail-fast`** и с независимым отчётом по каждому набору | Ускоряет прогон тестов в разы; ошибка в 1 тесте не срывает остальные |
| `tools/log_trim.py` | `home` | Сжимает длинные логи Unity/CI, оставляя только ошибки, стектрейсы, коды возврата и краткую сводку | Экономит тысячи входных токенов на триаже |
| `tools/unity_meta_check.py` | `home` | Проверяет отсутствие висячих/пропущенных `.meta` и дублей GUID до запуска Unity | Ловит поломки ассетов за <1 секунду вместо тяжелой сборки |
| `tools/t3_limits.py` | `home` | Читает лимиты моделей из кеша T3 Code (`~/.t3/caches/<provider>.json`, блок `usageLimits`): окна 5 часов и неделя, процент расхода, время до сброса, возраст данных. `--threshold N` даёт код 10, если остаток в любом окне ≤ N%, код 20, если свежих данных нет; `--json` для скриптов. T3 обновляет кеш, только пока его окно в фокусе; при устаревшем кеше Claude скрипт сам спрашивает `api.anthropic.com/api/oauth/usage` с токеном Claude Code (без вызова модели, не чаще раза в 5 минут в любом режиме, `--api-min-interval` не меньше 300; `--api never` отключает). Окна из API проходят те же пороги, что и окна T3 (`--session-threshold`, `--weekly-threshold`, `--model`) | Агент сам видит остаток квоты в сессиях T3, без вопроса пользователю |
| `tools/worktree_guard.py` | `home` | Проверяет перед правками, что агент работает в `worktree` (не на `main`), и блокирует случайный пуш в `main` | Защита от нарушения Git-правил проекта |
| `tools/swarm_lib.py` | `home` | Общая библиотека тулзов роя: конфиг, вызовы GitHub через `gh` (подменяемый `runner` для тестов; при отсутствии авторизации автоматический in-memory fallback на локальный Git Credential Manager через `git credential fill`), разбор машинных блоков `<!-- swarm:… -->` | Единая детерминированная база для всех `swarm_*`, без дублей кода |
| `tools/swarm_config.json` | `home` | Конфиг роя: репозиторий очереди, лимиты (задачи, PR, субагенты, пороги квоты: стоп 5 ч ≤ 10%, экономия ≤ 20%, доводка недели < 10%), сроки аренды клеймов, участники | Лимиты и сроки в одном месте, а не в текстах скиллов |
| `tools/swarm_claim.py` | `home` | Атомарный клейм задач через ветку `claim/<issue>`: `claim`, `heartbeat`, `release`, `takeover`, `list`, `reap`, `checkpoint`. Коды: 0 успех, 3 проиграл гонку, 4 запрещено политикой | Нет двойного захвата задачи тремя агентами; чекпоинт в issue без ручных комментариев |
| `tools/swarm_queue.py` | `home` | Очередь роя из снимка GitHub: `mine`, `review-queue`, `merge-queue`, `next`, `unblock`, `depth`, `humans`, `index`, `check`, `board`; один JSON в stdout (`board` — Markdown закреплённой issue-доски `[SW-BOARD]`) | Агент получает «что делать дальше» за 0 токенов на разбор issues |
| `tools/swarm_seed.py` | `home` | Идемпотентная нарезка issues очереди из seed-файла: `validate`, `plan`, `apply`, `export`; с эпиками «Маяка» (`--epics-file` или `slicing.epics_enforce`) — только из эпиков `slicing`, обязательные `epic` и `deliverable`, лимит `hard_cap`, глубина ID ≤ 1 | Массовое создание задач без дублей и ручной разметки |
| `tools/swarm_epics.py` | `home` | Чтение и проверка `pig-game-base/production/roadmap/epics.json` (схема `epics.v1`): `validate`, `list`, `show`, `depth`; общий модуль для `swarm_seed`, `swarm_queue depth` и `swarm_progress` | Ошибки эпиков ловятся до нарезки, без ручной сверки |
| `tools/swarm_progress.py` | `home` | Прогресс эпиков: честный % по весам вех, остаток задач, итоги по майлстоунам и горизонт до 1.0, список эпиков с долгом по отчёту (`--check-reports` — код 1); живые issues или офлайн `--issues-json`; форматы `table`, `json`, `markdown` | Сводка прогресса для отчёта человеку за 0 токенов на разбор issues |
| `tools/swarm_github_setup.py` | `home` | Идемпотентная настройка GitHub для роя: метки и проверка шаблонов (`labels`, `templates --check`, `all`); без `--apply` — dry-run | Настройка репозиториев одной командой и без дрейфа |
| `tools/swarm_labels.json` | `home` | Справочник меток роя (`status:*` и др.) для `swarm_github_setup.py` и `swarm_queue.py` | Единый источник имён и цветов меток |
| `tools/swarm_stats.py` | `home` | Статистика роя из логов сессий v2 (`swarm_events`): `events`, `metrics` (`--github`, `--markdown`), `frictions` (трения роя по (`kind`, `where`): повторы и `needs_task`; `--since`, `--markdown`) | Метрики роя без отдельного учёта; питает таблицу «Рой» в `README.md` |
| `tools/install-agent-guards` | `home` | **Охранный.** `tools/install-agent-guards [--check]` ставит и проверяет хуки и правила агентов на машине (запрет пуша в `main`, force-push, `--no-verify`). Слияние в `main` — `gh pr merge` по `AGENTS.md` §8 (скрипта `tools/merge` нет с 12.12.2026) | Защита `main` от прямого пуша без ручных проверок |
