# Библиотека-навигатор (`pig-game-development` + `pig-game-base`)

Единый навигатор для ИИ-агентов: где искать код, правила, базу знаний, логи и **обязательные шаблоны**.
Перед стартом майлстоуна менеджер открывает этот файл один раз и передаёт субагентам точные пути. За актуальностью и отсутствием дубликатов следит **`library-supervisor`**.

---

## 1. Таблица шаблонов (ОБЯЗАТЕЛЬНО К ИСПОЛЬЗОВАНИЮ)

> **Важно для всех агентов:** не придумывайте собственные форматы брифов, логов, чекпоинтов и ревью. Всегда берите шаблон из таблицы ниже. Менеджер обязан ссылаться на нужный шаблон при постановке задач субагентам.

| Шаблон | Назначение | Кто использует | Путь |
| :--- | :--- | :--- | :--- |
| **Worker brief** | Flow task, current fence, worktree, base SHA, allowed files and acceptance criteria | `orchestrator` | [templates/task-brief.md](templates/task-brief.md) |
| **Session log** | v2 schema, work and roles, including compatibility with historical records | `orchestrator` | [templates/session-log.json](templates/session-log.json) |
| **Checkpoint** | Progress, evidence, assignment and next action | `orchestrator` | [templates/checkpoint.md](templates/checkpoint.md) |
| **Отчёт внутреннего ревью** *(по желанию)* | Формат замечаний (`P0`/`P1`/`P2`) и вердикта, если автор сам запросил ревью до PR | `code-reviewer` | [templates/review-report.md](templates/review-report.md) |
| **Отчёт ревью PR** | Короткое ревью PR другого участника: критерии приёмки, реальные риски, вердикт `APPROVE` / `REQUEST_CHANGES` (`AGENTS.md` §8 п. 4) | ревьюер другого участника | [templates/pr-review.md](templates/pr-review.md) |
| **Decision proposal** | Alternatives, recommendation, impact and rollback | Assigned author | [templates/decision-proposal.md](templates/decision-proposal.md) |
| **Спецификация механики** | Игровая механика одним документом: правила, состояния, `tunables`, критерии бота (ADR-008), приёмка, открытые вопросы с классом; образец — [templates/examples/mechanic-spec-example.md](templates/examples/mechanic-spec-example.md) | `game-designer` | [templates/mechanic-spec.md](templates/mechanic-spec.md) |
| **Decision authority** | Summary of AGENTS §§8–9 | All roles | [templates/autonomy-frames.md](templates/autonomy-frames.md) |
| **Issue and PR templates** | Public task descriptions, human decisions and publication | Contributors | [.github/ISSUE_TEMPLATE/](.github/ISSUE_TEMPLATE/) and [PR template](.github/pull_request_template.md) |
| **Рекомендации майлстоуна** | Итоговые предложения по скиллам, субагентам и тулзам (файл — только запись; по каждой рекомендации задача или PR со ссылкой рядом) | `orchestrator` / `library-supervisor` | `../pig-game-base/log/milestones/M0-recommendations.template.md` |

---

## 2. Карта репозитория разработки (`pig-game-development`)

| Что нужно | Путь | Ответственность |
| :--- | :--- | :--- |
| Главные правила оркестрации, параллелизм, модели | [AGENTS.md](AGENTS.md) | Единственный источник правил (плюс 1-строчные мосты [CLAUDE.md](CLAUDE.md) и [GEMINI.md](GEMINI.md)) |
| Полная команда гейм-студии (роли субагентов) | [subagents.md](subagents.md) | Состав ролей, границы файлов, подбор моделей и `effort` |
| Скиллы и встроенные скрипты/тулзы | [skills.md](skills.md) | Каталог скиллов и `tools/` (`home` vs `external`) |
| Профили всех контрибьюторов, 3 таблицы и сводка | [README.md](README.md) | Обновляется только `library-supervisor` через `tools/supervisor_sync.py` |
| Шаблоны документов и логов | `templates/` | Файлы из таблицы шаблонов выше |
| Скрипты автоматизации, учёта и параллельных тестов | `tools/` | Python-скрипты и `tools/pricing.json` |
| Development analytics | `docs/analytics/README.md` | Collector and delivery documentation |
| Analytics events | `logs/analytics/` | Metric registry and team events |
| По-сессионные логи (без merge-конфликтов) | `logs/sessions/` | Один обязательный JSON v2 на сессию. После `finish` выполни `tools/log_session.py publish --session <LOG>` без PR. Таймер, токены и стоимость по желанию |
| Профили всех контрибьюторов | `logs/contributors/` | 1 файл JSON на контрибьютора (агрегируется супервизором) |
| Checkpoints | [Handoff skill](.agents/skills/checkpoint-handoff/SKILL.md) | Verify the current holder and revision before resuming |
| Task coordination | [Flow guide](docs/flow/README.md) | `tools/flow.py` and [Team policy](.orchestration/team.json) |
| Operational decisions | [Proposal](docs/flow/decision.md) | [Freeze and rollback](docs/flow/cutover.md) |
| GitHub templates | `.github/` | Task descriptions, human approvals and PR evidence |
| Проектные скиллы (общие для Claude и Codex) | `.agents/skills/` | Каталог — [skills.md](skills.md) |
| Данные команды | `docs/team/` | Опись машин `machines.yaml` |
| Код и ассеты игры Unity *(после M0)* | `unity/` *(или `src/`)* | Уточняется по итогам инициализации M0 |

---

## 3. Карта базы знаний (`cl4uneck/pig-game-base`)

> **Как искать:** сначала локально через `../pig-game-base` (или `PIG_KB_PATH` / `trackedFolders` в T3 Code), либо быстрым скриптом `tools/kb_lookup.py`. Соблюдай правила `pig-game-base/AGENTS.md` (индекс раздела → `rg` → проверка статусов решений Р1–Р35).

| Вопрос / задача | Раздел в `pig-game-base` | Что внутри |
| :--- | :--- | :--- |
| Точка входа и правила базы | `README.md`, `AGENTS.md` | Навигация и правила оформления записей |
| Геймдизайн, кор-луп, кооп, баланс | `design/README.md` | Механики, прогрессия, открытые вопросы |
| Архитектура Unity, сеть, симуляция, сейвы | `architecture/README.md` | Инварианты, стек, сетевая модель |
| Принятые решения (ADR, Р1–Р35) | `decisions/README.md` | **Обязательно сверять перед реализацией** |
| Тексты ADR | `decisions/adr/` | ADR-001…, переехали из репозитория исследований |
| Роадмапа, план параллельной работы, ЗР | `production/roadmap/` | Роадмапа, `parallel-plan.md`, карточки решений ЗР |
| Historical design | `production/swarm/` | Background to ADR-016 and ADR-017. See the [Flow proposal](docs/flow/decision.md) for the replacement. |
| Среда разработчика | `production/setup/` | Инструкции настройки ОС и машин |
| Рабочее пространство | `production/workspace/` | Раскладка репозиториев, таблица «откуда → куда» |
| Unity toolchain | `architecture/unity/` | Версии, пакеты, сборка |
| Роадмап M0–M6, среда Unity, Steam | `production/README.md` | Майлстоуны, критерии приёмки, инструкции среды |
| Арт, стиль, звук, пайплайн ассетов | `art-audio/README.md` | Референсы, правила ассетов, лицензии |
| Тестирование, пробы, плейтесты | `testing/README.md` | Методики QA и протоколы плейтестов |
| Первичные исследования и архивы | `research/README.md` (`research/architecture/`, `research/archive/`) | Открывать только когда нужны первичные данные |
| Milestone recommendations | `log/README.md` | Keep the retrospective and link each actionable recommendation to a reviewed task or decision. |

---

## 4. Исходные исследования (`cl4uneck/project-pig-research`) — выведен из работы

Репозиторий выведен из работы 10 декабря 2026, его содержимое переехало в `pig-game-base`. Таблица «откуда → куда»: [../pig-game-base/production/workspace/README.md](../pig-game-base/production/workspace/README.md). Правило «не сканировать целиком» теперь относится к `research/` базы: открывать только конкретные файлы по ссылкам из индексов.
