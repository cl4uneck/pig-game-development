# Первая карточка: перенос инструментария

Черновик от 9 декабря 2026, прогон `2026-12-09-autonomy-readiness`. Эту карточку берут первой: без неё входы остальных карточек не найдутся в репозитории игры.

Карта путей — `tools/migrate/path-map.json` (раскладка ADR-007). Коротко:

| В инструментарии | В репозитории игры |
|---|---|
| скрипты Blender | `tools/assets/`, анимация — `tools/anim/` |
| проверки моделей | `tools/assets/checks/`, описание — `docs/checks/` |
| гейт, хук, «готово», линтеры | `tools/harness/`, `tools/dod/`, `tools/loc/`, `tools/narrative/`, `tools/content/`, `tools/store/`, `tools/audio/` |
| схемы контента | `content/schemas/` |
| скиллы | `.claude/skills/<имя>/SKILL.md` и `.agents/skills/<имя>/SKILL.md` |
| карточки | `docs/cards/` |
| шаблоны issue | `.github/ISSUE_TEMPLATE/` |
| другие шаблоны | `docs/templates/`, линтер карточек — `tools/cards/check_cards.py` |
| доказательства прогона | не переносятся (ADR-007), остаются в репозитории исследований |

Обзор, план и чекпоинты прогона в репозиторий игры не копируем. Карточки ссылаются на них так: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/<файл>` (репозиторий `cl4uneck/project-pig-research`, локально `~/work/project-pig/`).

---

## C-00. Перенести инструментарий в репозиторий игры

- **Ведёт:** C (исполнитель, токен C до L-20). **Ревью:** O (раскладка по ADR-007; он же ставит метку `accepted`), агент другого вендора. **Голосуют:** не нужно.
- **Цель:** всё, что построил прогон (гейт, хук, «готово», скрипты Blender, скиллы, карточки, шаблоны), лежит в репозитории игры по путям ADR-007. Каждый путь в карточках, шаблонах, скиллах и командах «готово» находится. Агент делает перенос сам, люди только принимают PR.
- **Что открывает:** все остальные карточки (их входы — пути репозитория игры), L-20, PROD-C1, задачи 1.11, 1.13, 2.5–2.7.
- **Входы:**
  - инструментарий прогона: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/` (его туда публикует O в шаге 0; до этого папка есть только на Mac O в `~/work/pig-game/docs/research/2026-12-09-autonomy-readiness/`);
  - скрипт переноса и карта путей внутри него: `tools/migrate/migrate_toolkit.py`, `tools/migrate/path-map.json`;
  - `tools/README.md` внутри него, раздел «Перенос в репозиторий игры»;
  - `project-pig/architecture-docs/adr/ADR-007-repo-and-collaboration.md`, раздел о раскладке репозитория.
- **Порядок работы:**
  0. O публикует папку прогона (один раз). Промпт агенту O (в T3 Code, в `~/work/project-pig`):
     > Ты техлид. Создай ветку `research/autonomy-readiness-toolkit` в новом worktree `cl4uneck/project-pig-research`. Скопируй `~/work/pig-game/docs/research/2026-12-09-autonomy-readiness/` в `architecture-docs/research/2026-12-09-autonomy-readiness/` без папок `.venv`, `node_modules`, `__pycache__` и файлов `*.blend`. Перед коммитом покажи размер папки и список файлов больше 5 МБ; секретов (токенов, паролей, `config.vdf`) быть не должно — прогони поиск по `token`, `password`, `secret` и покажи результат. Открой PR и напиши мне 2 строки: размер и число файлов. Ничего не сливай.
     O читает 2 строки. PR сливает O (это репозиторий исследований, гейт игры к нему не относится). Ссылка на PR — вход шага 1.
  1. Промпт агенту C (в T3 Code, в репозитории игры):
     > Ты техлид харнесса. Создай ветку `task/<issue>-toolkit-import` в новом worktree репозитория игры. Инструментарий лежит в `<путь к toolkit прогона из project-pig-research>`. (1) Покажи план: `python3 <toolkit>/tools/migrate/migrate_toolkit.py --plan`. (2) Перенеси: `python3 <toolkit>/tools/migrate/migrate_toolkit.py --target <абсолютный путь к worktree> --check --report <worktree>/.evidence/<issue>/migrate.json`, вывод сохрани в `.evidence/<issue>/migrate.log`. Нужен код 0 и `misses: 0`; строки `PLANNED` — это выходы других карточек, они не ошибка. Если задача 1.2 уже положила свои шаблоны issue и перенос дал `CONFLICT`, покажи мне diff и повтори с `--overwrite` только после моего «да». `.gitignore` приходит с переносом (`.evidence/`, `tools/.venv`, `tools/node_modules`). (3) Красный прогон из самого worktree: удали `tools/loc/check_strings.py`, запусти `python3 tools/migrate/migrate_toolkit.py --target . --check-only` (ждём код 1 и промахи), верни файл, повтори (ждём код 0). (4) Установка: `python3.13 -m venv tools/.venv && tools/.venv/bin/pip install -r tools/requirements.txt`, затем `npm ci` в `tools/` (версия валидатора закреплена в `tools/package-lock.json`). Прогони `sh tools/tests/run_all.sh` и `python3 tools/cards/check_cards.py --cards docs/cards --issues .github/ISSUE_TEMPLATE --coverage docs/cards/coverage.json`. (5) Сравни `.claude/skills` и `.agents/skills` командой `diff -r`. (6) Закоммить перенос, положи в корень `.task.json` с `{"task": "<issue>", "type": "tooling,asset-3d", "agent_vendor": "<твой вендор>"}` и прогони гейт: `python3 tools/harness/run_gate.py --type tooling,asset-3d`. Все логи — в `.evidence/<issue>/`, манифест — `.evidence/<issue>/manifest.json`. Если скрипта нет — сначала напиши его, покажи красный и зелёный прогон, потом продолжай. Ничего не сливай: открой PR и напиши мне 3 строки — коды выхода переноса, тестов и линтера карточек, и итог гейта.
  2. Ревью другого вендора — стандартный шаг из шаблона карточки (`docs/templates/task-card-human-via-ai.md`, раздел «Ревью другого вендора»).
  3. C читает 3 строки агента и `review.json`. Ответ одной строкой: `C-00 ok` или `C-00 нет: <что>`. После `ok` агент пишет «готово к метке» и больше не пушит.
  4. O ставит метку `accepted` на PR из своего аккаунта (или Approve). Это переходное правило до L-20: PR открыт с токеном C, а владелец токена свой PR не принимает (`accept_check.py` даёт код 1, если метку ставит автор PR). C метку не ставит.
- **Выходы:** PR в `cl4uneck/project-pig-research` с папкой прогона (шаг 0); `tools/`, `content/schemas/`, `.claude/skills/`, `.agents/skills/`, `.claude/settings.json` (Stop-хук), `docs/cards/`, `docs/templates/`, `docs/checks/`, `.github/ISSUE_TEMPLATE/`, `.gitignore`; `.evidence/<issue>/migrate.log`, `migrate.json`, логи тестов, манифест гейта.
- **Приёмка:**
  - [ ] Машина: папка прогона есть в `project-pig-research` (PR шага 0 слит), без `.venv` и `node_modules`.
  - [ ] Машина: `migrate_toolkit.py --check` — код 0, `misses: 0`; красный прогон `--target . --check-only` на удалённом файле — код 1, после возврата — код 0 (логи в PR).
  - [ ] Машина: `sh tools/tests/run_all.sh` зелёный в репозитории игры (красные случаи остались красными).
  - [ ] Машина: `check_cards.py` на `docs/cards` — код 0; `diff -r .claude/skills .agents/skills` пустой.
  - [ ] Машина: `run_gate.py --type tooling,asset-3d` — `incomplete` (код 3) только из-за ревью или `planned`, без красных проверок; `.evidence/` не попал в `git status`.
  - [ ] Машина: ревьюер другого вендора повторил три команды и записал те же коды в `review.json`.
  - [ ] Человек (C): в описании PR три кода выхода и ссылки на логи; ответ `C-00 ok`.
  - [ ] Человек (O): метка `accepted` из аккаунта O, поставлена последней.
- **Кто ещё смотрит:** O — раскладка по ADR-007 (одна строка в PR) и метка.
- **Время:** O 15 мин на шаг 0 и 10 мин на метку; C 20–30 мин; агент — 2 сессии [оценка].
- **Зависимости:** 1.2 (бутстрап репозитория игры).
- **Майлстоун:** M1a, сразу после 1.2, первой из всех карточек.
