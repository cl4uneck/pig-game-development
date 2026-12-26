---
name: library-maintenance
description: Регламент работы library-supervisor по агрегации логов сессий, обновлению README.md и контролю чистоты библиотеки.
---

# Skill: `library-maintenance`

The library supervisor rebuilds statistics and checks links in a dedicated reviewed PR.

Обязательные логи `logs/sessions/**` публикуются отдельно через `tools/log_session.py publish` без PR. Перед сводкой обнови `git fetch origin`. Учитывай опубликованные v1/v2 из `session-logs` и `main` через общий модуль `tools/session_store.py`. Проверь диагностику конфликтов и исключи локальные черновики из публикуемой сводки.

## Порядок действий
0. Verify the Flow assignment and confirm there is no concurrent writer updating the same profiles or generated report.
1. Убедись, что работа идёт в `worktree` (`python tools/worktree_guard.py check`).
2. Запусти единый детерминированный пересчёт и проверку ссылок:
   `python tools/supervisor_sync.py --published-only --check-links`
3. Проверь JSON-отчёт скрипта:
   - `policy_violations` должен быть пустым (модели субагентов и обязательная пара для Blender проходят проверку по §5 `AGENTS.md`);
   - `link_issues` должен быть пустым (нет битых ссылок в `AGENTS.md`, `library.md`, `subagents.md`, `skills.md`, `README.md`).
4. Убедись, что профили всех контрибьюторов в `logs/contributors/*.json` и 3 таблицы + сводка в `README.md` обновлены без ручных правок.
5. Проверь, что в `library.md`, `skills.md` и `subagents.md` нет дублирующих таблиц или неиспользуемых файлов.
6. Submit a separate PR with its task reference, reproducible checks and a list of generated files. Follow AGENTS §8 for independent review.
