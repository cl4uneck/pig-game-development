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
| `flow` | `home` | Team startup, assignment, worktree, handoff, review and closeout | `.agents/skills/flow/SKILL.md` |
| `milestone-kickoff` | `home` | Check onboarding, accepted policies, decision records and session setup | `.agents/skills/milestone-kickoff/SKILL.md` |
| `task-delegation` | `home` | Prepare a worker brief scoped to the current Flow assignment | `.agents/skills/task-delegation/SKILL.md` |
| `parallel-qa-run` | `home` | Разбиение и параллельный прогон независимых тестов без `fail-fast` | `.agents/skills/parallel-qa-run/SKILL.md` |
| `checkpoint-handoff` | `home` | Checkpoint, transfer and verify a resumed assignment | `.agents/skills/checkpoint-handoff/SKILL.md` |
| `unity-safe-edit` | `home` | Безопасная работа с `.unity`, `.prefab`, `.asset`, `.meta` и GUID | `.agents/skills/unity-safe-edit/SKILL.md` |
| `library-maintenance` | `home` | Rebuild statistics and check library links in a separate reviewed change | `.agents/skills/library-maintenance/SKILL.md` |
| `milestone-retro-log` | `home` | Формирование рекомендаций в `pig-game-base/log/` в конце майлстоуна (файл — только запись; по каждой рекомендации задача или PR со ссылкой рядом) | `.agents/skills/milestone-retro-log/SKILL.md` |
| `heavy-research` | `home` | Тяжёлые исследования (Workflow, deep research, фактчекинг) этапами с остановкой по лимиту: проверка остатка (`scripts/limits.py`) перед каждым этапом, чекпоинты в `pig-game-base/research/architecture/<run>/`, шаблон `templates/staged-workflow.js` | `.agents/skills/heavy-research/SKILL.md` |
| `machine-inventory` | `home` | Check hardware inventory and record authorized changes to `docs/team/machines.yaml` | `.agents/skills/machine-inventory/SKILL.md` |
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

Client-specific delegation and checkpoint features may carry working context. Flow remains authoritative for task ownership and state.

---

## 2. Встроенные тулзы и скрипты (`tools/`)

Скрипты выполняют детерминированные операции локально за **0 токенов**, ускоряют работу и убирают человеческие/агентские ошибки подсчёта.

| Скрипт / тулза | Origin | Что делает | Какую экономию даёт |
| :--- | :---: | :--- | :--- |
| `tools/dev_analytics.py` | `home` | Collect and deliver development analytics | Event reporting |
| `tools/contributor.py` | `home` | Проверяет/создаёт профиль контрибьютора в `logs/contributors/<handle>.json` | Быстрый онбординг без ручных правок JSON |
| `tools/timer.py` | `home` | Замеряет чистое активное время работы агента/субагентов (start/stop, без пауз ожидания человека; умеет импортировать интервалы `startedAt`/`completedAt`) | Точный учёт реального времени работы |
| `tools/log_session.py` | `home` | Record project work in the shared v2 session log under AGENTS §7 | One log per session and stable historical reporting |
| `tools/stage_relay.py` | `home` | Проверяет ветку, описание PR и журнал автора, передаёт их через pig-vps | Собирает материалы для публикации без доступа автора к GitHub |
| `tools/relay_pr.py` | `home` | Сверяет SHA и журнал с материалами на pig-vps, по подтверждению открывает PR | Подбирает независимого ревьюера и сохраняет авторство коммитов |
| `tools/supervisor_sync.py` | `home` | Rebuild contributor profiles and README statistics and validate links | Reproducible reporting |
| `tools/pricing.json` | `home` | Справочник API-тарифов ($/1M input, cached, output) для Claude / Gemini / GPT / DeepSeek с датой актуальности | Единый честный пересчёт API-эквивалента для всей команды |
| `tools/kb_lookup.py` | `home` | Быстрый поиск по `pig-game-base` (разделы, ADR, решения Р1–Р35) с компактным выводом | В 3–5× меньше входных токенов на чтение базы знаний |
| `tools/parallel_test_runner.py` | `home` | Параллельный запуск независимых тест-сьютов (EditMode / PlayMode / Python-утилиты / шарды) **без `fail-fast`** и с независимым отчётом по каждому набору | Ускоряет прогон тестов в разы; ошибка в 1 тесте не срывает остальные |
| `tools/log_trim.py` | `home` | Сжимает длинные логи Unity/CI, оставляя только ошибки, стектрейсы, коды возврата и краткую сводку | Экономит тысячи входных токенов на триаже |
| `tools/unity_meta_check.py` | `home` | Проверяет отсутствие висячих/пропущенных `.meta` и дублей GUID до запуска Unity | Ловит поломки ассетов за <1 секунду вместо тяжелой сборки |
| `tools/t3_limits.py` | `home` | Читает лимиты моделей из кеша T3 Code (`~/.t3/caches/<provider>.json`, блок `usageLimits`): окна 5 часов и неделя, процент расхода, время до сброса, возраст данных. `--threshold N` даёт код 10, если остаток в любом окне ≤ N%, код 20, если свежих данных нет; `--json` для скриптов. T3 обновляет кеш, только пока его окно в фокусе; при устаревшем кеше Claude скрипт сам спрашивает `api.anthropic.com/api/oauth/usage` с токеном Claude Code (без вызова модели, не чаще раза в 5 минут в любом режиме, `--api-min-interval` не меньше 300; `--api never` отключает). Окна из API проходят те же пороги, что и окна T3 (`--session-threshold`, `--weekly-threshold`, `--model`) | Агент сам видит остаток квоты в сессиях T3, без вопроса пользователю |
| `tools/worktree_guard.py` | `home` | Проверяет перед правками, что агент работает в `worktree` (не на `main`), и блокирует случайный пуш в `main` | Защита от нарушения Git-правил проекта |
| `tools/flow.py` | `home` | [Coordinate tasks through Flow Team](docs/flow/README.md) | One authoritative assignment per task |
| `tools/team_config.json` | `home` | Local team configuration | Shared settings for standalone tools |
| `tools/session_stats.py` | `home` | Read project session history for reporting | Preserves compatibility with older logs |
| `tools/whoami.py` | `home` | Identify the authenticated contributor | Explicit local identity |
| `tools/unity_slots.py` | `home` | Inspect available Unity editor capacity | Avoid competing editor runs |
| `tools/install-agent-guards` | `home` | **Охранный.** `tools/install-agent-guards [--check]` ставит и проверяет хуки и правила агентов на машине (запрет пуша в `main`, force-push, `--no-verify`). Слияние в `main` — `gh pr merge` по `AGENTS.md` §8 (скрипта `tools/merge` нет с 12.12.2026) | Защита `main` от прямого пуша без ручных проверок |
