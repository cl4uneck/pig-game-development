---
name: epic-close-report
description: Документальный отчёт при завершении эпика «Маяка» (epic close report, закрытие эпика). Запускай, когда `tools/swarm_progress.py` показывает эпик с `needs_report` (эпик `sealed`, открытых задач нет или все вехи выполнены), когда сливаешь последний PR эпика или когда участник просит закрыть эпик. Пишет `pig-game-base/log/epics/<EPIC_ID>-report.md` по шаблону, обновляет `log/epics/README.md` и переводит эпик в `status: "done"` в `epics.json` одним PR в базу.
---

# Skill: `epic-close-report` — отчёт закрытия эпика

Эпики майлстоунов («Маяк») лежат в `pig-game-base/production/roadmap/epics.json` (схема `epics.v1`, читаемая версия — `epics.md` рядом; правила — `production/swarm/README.md`, раздел 16; индекс отчётов — `log/epics/README.md`). Жизненный цикл эпика: `locked` → `slicing` (из него режут задачи, `continue-work` шаг 6) → `sealed` (все вехи покрыты задачами, новых не режут) → `done`. **Эпик не считается закрытым без документального отчёта**: статус `done` ставится только тем же PR, что добавляет файл отчёта.

`PY` — интерпретатор проекта (как в `continue-work`). Команды — из корня `pig-game-development`.

## Когда запускать

- `PY tools/swarm_progress.py` в строке «Нужен документальный отчёт» перечисляет эпик (флаг `needs_report: true`);
- ты слил последний открытый PR эпика в статусе `sealed`;
- `PY tools/swarm_progress.py --check-reports` вернул код 1 (долг по отчёту или эпик `done` без файла отчёта);
- участник прямо попросил закрыть эпик.

Эпик в `slicing` или `locked` не закрывай: сначала нарезка и перевод в `sealed` (`continue-work` шаг 6). Если у `sealed`-эпика остались открытые задачи, отчёт не пишется — доводи задачи.

## Порядок действий

1. **Сверка.** `PY tools/swarm_epics.py show <EPIC_ID>` (`expected_result`, `deliverables`, `budget_tasks`, `hard_cap`, `report_path`, `excludes`) и `PY tools/swarm_progress.py --format json` — строка эпика: `%`, вехи, открыто/закрыто, остаток. Открытых задач эпика быть не должно; закрытые как `not_planned` в счёт не идут, но в отчёте перечисляются.
2. **Свидетельства.** По каждой вехе `deliverables[]` собери задачи (маркер `swarm:task` с `epic`/`deliverable`), слитые PR и SHA слияния, проверки из тел PR (команды и коды возврата). Без свидетельства веха не считается выполненной: так и пиши в отчёте и не ставь `done: true`.
3. **Worktree базы.** Отдельный worktree `pig-game-base` от `origin/main`, ветка `task/epic-<EPIC_ID>-report` (в `main` не пушим).
4. **Отчёт.** Скопируй `log/epics/epic-report.template.md` в путь из `report_path` эпика (обычно `log/epics/<EPIC_ID>-report.md`) и заполни все разделы шаблона: шапка (эпик, майлстоун, дата, автор и сессия, PR отчёта и PR эпика, статус `done`); 1 — итог по объёму (`budget_tasks`, `hard_cap`, факт закрытых задач, баги и `fix-main` сверх плана; таблица issue → PR → веха → слитый SHA); 2 — проверка вех (вес, статус, конкретное доказательство: SHA, тест или гейт с кодом возврата, сцена, билд, скриншот); 3 — подтверждение `expected_result` (что проверено, чем, на каком SHA); 4 — отклонения, перенесённые хвосты (issue и эпик-получатель), выводы; 5 — разблокированные эпики.
5. **Индекс.** Замени заглушку или добавь строку в таблицу «Индекс» `log/epics/README.md`: эпик, майлстоун, дата закрытия, «план N / факт задач», ссылка на отчёт, статус `done`.
6. **Статус эпика.** В `production/roadmap/epics.json` поставь эпику `"status": "done"`, вехам с подтверждёнными доказательствами — `"done": true`; обнови `updated_on`. То же — в читаемой версии `production/roadmap/epics.md`. Эпики, у которых в `depends_on` все эпики теперь `done`, перечисли в разделе 5 отчёта; перевод их в `slicing` — решение по шлюзу майлстоуна и заморозке нарезки, без него оставь `locked` и напиши причину. Проверь: `PY tools/swarm_epics.py validate --epics-file <worktree базы>/production/roadmap/epics.json` → код 0.
7. **Проверка.** `PY tools/swarm_progress.py --epics-file <worktree базы>/production/roadmap/epics.json --check-reports` — эпик больше не в списке долгов (код 0, если других долгов нет). `git diff --check` в worktree базы.
8. **PR в базу.** Один PR `cl4uneck/pig-game-base`: отчёт, строка индекса и статус в `epics.json` вместе. Заголовок `[<EPIC_ID>] Отчёт закрытия эпика`, тело по шаблону PR базы с маркером `<!-- swarm:pr {"task_id":"<EPIC_ID>-REPORT","issue":<N или null>,"session":"<S>"} -->`. Слияние — по правилам базы (`AGENTS.md`, зона самослияния; `epics.json` вне `decisions/**`).
9. **Лог.** Событие в лог сессии: `PY tools/log_session.py add-event --session <LOG> --type pr_open --repo cl4uneck/pig-game-base --pr <PR> --task-id <EPIC_ID>-REPORT --details '{"epic":"<EPIC_ID>","kind":"epic_close_report"}'`. Строка в отчёт человеку (`continue-work` шаг 7): эпик закрыт, PR, итоговый `%`.

## Чего не делать

- Не ставь `done` без файла отчёта и не пиши отчёт отдельно от смены статуса.
- Не правь `research/**`, `decisions/**` и первичные свидетельства в базе; ссылки на них — можно.
- Не переоценивай `%`: он считается `swarm_progress.py` по весам вех, а не вручную.
- Не закрывай чужой эпик в работе: если по эпику есть открытый PR, дождись его слияния.
