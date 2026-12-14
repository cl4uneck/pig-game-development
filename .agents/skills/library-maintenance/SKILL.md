---
name: library-maintenance
description: Регламент работы library-supervisor по агрегации логов сессий, обновлению README.md и контролю чистоты библиотеки.
---

# Skill: `library-maintenance`

Используется ролью `library-supervisor` для синхронизации библиотеки **отдельным PR под замком `SW-SYNC`**, когда кто-то хочет обновить сводку (не «во время merge»; решение команды 10.12.2026, [дизайн роя](../../../../pig-game-base/production/swarm/README.md), раздел 11), а также при аудите библиотеки.

Обязательные логи `logs/sessions/**` публикуются отдельно через `tools/log_session.py publish` без PR. Агрегируй опубликованные v1/v2 без изменения исходников.

## Порядок действий
0. Возьми клейм служебной задачи `SW-SYNC` (`tools/swarm_claim.py claim`); пока замок занят, второй синхронизации нет.
1. Убедись, что работа идёт в `worktree` (`python tools/worktree_guard.py check`).
2. Запусти единый детерминированный пересчёт и проверку ссылок:
   `python tools/supervisor_sync.py --check-links`
3. Проверь JSON-отчёт скрипта:
   - `policy_violations` должен быть пустым (модели субагентов и обязательная пара для Blender проходят проверку по §5 `AGENTS.md`);
   - `link_issues` должен быть пустым (нет битых ссылок в `AGENTS.md`, `library.md`, `subagents.md`, `skills.md`, `README.md`).
4. Убедись, что профили всех контрибьюторов в `logs/contributors/*.json` и 3 таблицы + сводка в `README.md` обновлены без ручных правок.
5. Проверь, что в `library.md`, `skills.md` и `subagents.md` нет дублирующих таблиц или неиспользуемых файлов.
6. Оформи результат отдельным PR (ветка `task/<N>-sw-sync`, маркер `swarm:pr`, `Closes cl4uneck/pig-game-development#N`); `README.md` и профили правит только этот PR. PR в зоне самослияния (только `README.md`, `logs/contributors/**`), автор сливает его сам `gh pr merge` (`AGENTS.md` §8 п. 3).
