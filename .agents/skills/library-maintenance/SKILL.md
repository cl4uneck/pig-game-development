---
name: library-maintenance
description: Регламент работы library-supervisor по агрегации логов сессий, обновлению README.md и контролю чистоты библиотеки.
---

# Skill: `library-maintenance`

Используется ролью `library-supervisor` **во время merge PR майлстоуна в `main`** (а также при аудите библиотеки).

## Порядок действий
1. Убедись, что работа идёт в `worktree` (`python tools/worktree_guard.py check`).
2. Запусти единый детерминированный пересчёт и проверку ссылок:
   `python tools/supervisor_sync.py --check-links`
3. Проверь JSON-отчёт скрипта:
   - `policy_violations` должен быть пустым (нет запрещённых ультра-моделей в субагентах);
   - `link_issues` должен быть пустым (нет битых ссылок в `AGENTS.md`, `library.md`, `subagents.md`, `skills.md`, `README.md`).
4. Убедись, что профили всех контрибьюторов в `logs/contributors/*.json` и 3 таблицы + сводка в `README.md` обновлены без ручных правок.
5. Проверь, что в `library.md`, `skills.md` и `subagents.md` нет дублирующих таблиц или неиспользуемых файлов.
