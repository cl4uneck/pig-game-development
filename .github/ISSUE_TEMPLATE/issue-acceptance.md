---
name: Запрос приёмки
about: Агент просит человека принять результат через дайджест
title: "[accept] <что принять> (PR #<номер>)"
labels: ["needs-accept:S"]
assignees: []
---

<!-- needs-accept:S | needs-accept:O | needs-accept:C — по таблице делегирования ALL-02. -->

## Что принять

- PR: #<номер>
- Карточка приёмки: <ART-S… | ANIM-S… | AUI-S… | NR-06 | GD-07 | PROD-S1>
- Итерация: <N из 3>

## Что смотреть (не больше 5 пунктов)

1. <пункт>
2. <пункт>

## Файлы

- Пакет для человека: `digest/<дата>/<файл>` (лист или ролик)
- Машинные проверки: `.evidence/<issue>/manifest.json` (все зелёные)
- Ревью PR, если требуется: <ссылка на ревью GitHub>

## Ответ (одной строкой на объект)

Единая грамматика проекта. `tools/digest` принимает только эти формы, остальное переспрашивает:

- `<id> ok` — принято
- `<id> ok с замечаниями: …` — принято, замечания в отдельную задачу
- `<id> нет: …` — следующая итерация
- `<id> позже`

Record the human verdict in the PR and attach the evidence to the Flow task. Apply [AGENTS.md §8](../../AGENTS.md). Only a human may merge a PR marked `human-gate`.
