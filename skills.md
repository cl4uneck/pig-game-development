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
| `milestone-kickoff` | `home` | Одноразовый ритуал старта майлстоуна: `library.md`, `skills.md`, `agents.md`, ADR, создание `worktree` | `.agents/skills/milestone-kickoff/SKILL.md` |
| `task-delegation` | `home` | Оформление брифа по `templates/task-brief.md`, контроль лимитов (<=3 тасков / <=3 майлстоунов), сбор телеметрии | `.agents/skills/task-delegation/SKILL.md` |
| `parallel-qa-run` | `home` | Разбиение и параллельный прогон независимых тестов без `fail-fast` | `.agents/skills/parallel-qa-run/SKILL.md` |
| `checkpoint-handoff` | `home` | Сохранение и возобновление состояния по `templates/checkpoint.md` | `.agents/skills/checkpoint-handoff/SKILL.md` |
| `unity-safe-edit` | `home` | Безопасная работа с `.unity`, `.prefab`, `.asset`, `.meta` и GUID | `.agents/skills/unity-safe-edit/SKILL.md` |
| `library-maintenance` | `home` | Регламент работы `library-supervisor`: сбор логов сессий, пересборка `README.md`, чистка дублей | `.agents/skills/library-maintenance/SKILL.md` |
| `milestone-retro-log` | `home` | Формирование рекомендаций в `pig-game-base/log/` в конце майлстоуна (`recommendations-only`) | `.agents/skills/milestone-retro-log/SKILL.md` |
| `machine-inventory` | `home` | Один раз на машину: опись железа в `docs/team/machines.yaml` через PR (задача 0.7). Хук `pig-sync.sh` напоминает, пока отметки нет | `.agents/skills/machine-inventory/SKILL.md` |

---

## 2. Встроенные тулзы и скрипты (`tools/`)

Скрипты выполняют детерминированные операции локально за **0 токенов**, ускоряют работу и убирают человеческие/агентские ошибки подсчёта.

| Скрипт / тулза | Origin | Что делает | Какую экономию даёт |
| :--- | :---: | :--- | :--- |
| `tools/contributor.py` | `home` | Проверяет/создаёт профиль контрибьютора в `logs/contributors/<handle>.json` | Быстрый онбординг без ручных правок JSON |
| `tools/timer.py` | `home` | Замеряет чистое активное время работы агента/субагентов (start/stop, без пауз ожидания человека; умеет импортировать интервалы `startedAt`/`completedAt`) | Точный учёт реального времени работы |
| `tools/log_session.py` | `home` | Создаёт уникальный лог сессии `logs/sessions/<date>_<handle>_<milestone>_<id>.json` с моделью, `effort`, временем, токенами, API-стоимостью и `home`/`external` ресурсами | 0 merge-конфликтов, автоматический расчёт цены |
| `tools/supervisor_sync.py` | `home` | Инструмент `library-supervisor`: агрегирует все `logs/sessions/*.json`, обновляет профили всех контрибьюторов, пересобирает 3 таблицы + сводку в `README.md`, проверяет битые ссылки и дубли | 0 токенов на пересчёт статистики и обновление `README.md` |
| `tools/pricing.json` | `home` | Справочник API-тарифов ($/1M input, cached, output) для Claude / Gemini / GPT / DeepSeek с датой актуальности | Единый честный пересчёт API-эквивалента для всей команды |
| `tools/kb_lookup.py` | `home` | Быстрый поиск по `pig-game-base` (разделы, ADR, решения Р1–Р35) с компактным выводом | В 3–5× меньше входных токенов на чтение базы знаний |
| `tools/parallel_test_runner.py` | `home` | Параллельный запуск независимых тест-сьютов (EditMode / PlayMode / Python-утилиты / шарды) **без `fail-fast`** и с независимым отчётом по каждому набору | Ускоряет прогон тестов в разы; ошибка в 1 тесте не срывает остальные |
| `tools/log_trim.py` | `home` | Сжимает длинные логи Unity/CI, оставляя только ошибки, стектрейсы, коды возврата и краткую сводку | Экономит тысячи входных токенов на триаже |
| `tools/unity_meta_check.py` | `home` | Проверяет отсутствие висячих/пропущенных `.meta` и дублей GUID до запуска Unity | Ловит поломки ассетов за <1 секунду вместо тяжелой сборки |
| `tools/t3_limits.py` | `home` | Читает лимиты моделей из кеша T3 Code (`~/.t3/caches/<provider>.json`, блок `usageLimits`): окна 5 часов и неделя, процент расхода, время до сброса, возраст данных. `--threshold N` даёт код 10, если остаток в любом окне ≤ N%, код 20, если свежих данных нет; `--json` для скриптов | Агент сам видит остаток квоты в сессиях T3, без вопроса пользователю |
| `tools/worktree_guard.py` | `home` | Проверяет перед правками, что агент работает в `worktree` (не на `main`), и блокирует случайный пуш в `main` | Защита от нарушения Git-правил проекта |
