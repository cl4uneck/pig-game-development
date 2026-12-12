---
name: Задача агенту
about: Одна задача для агента с типом, «готово» и доказательствами
title: "[<type>] <что сделать>"
labels: ["type:code", "status:ready"]
assignees: []
---

<!-- Тип поменяйте в метке: type:code | asset-3d | animation | level-module | design-data | text-loc | audio | ui | release | network | vfx-lighting | perf | legal -->

## Что сделать

<1–3 фразы. Что станет правдой, когда задача закрыта.>

## Задача роадмапы и карточка

- Роадмапа: <N.N>
- Карточка человека, если есть: <ID>
- Бэклог: `backlog/M<n>.yaml`, id <…>

## Входы

- `<путь>` — <зачем>

## Выходы

- `<путь>` — <формат, схема>

## «Готово»

- [ ] Все проверки из `tools/dod/<type>.json` зелёные, манифест `.evidence/<issue>/manifest.json` приложен.
- [ ] У каждой новой проверки есть красный прогон на подложенной ошибке.
- [ ] Ревью агента другого вендора: `.evidence/<issue>/review.json` (стандартный шаг из `docs/templates/task-card-human-via-ai.md`).
- [ ] Приёмка человека: <S | O | C | не нужна> (метка `needs-accept:<S|O|C>`; `accepted` ставит человек из своего аккаунта).

## Ресурсы

- [ ] Нужен редактор Unity (`needs:editor`)
- [ ] Нужна GPU-машина (`needs:gpu`)
- Оценка: <N> сессий агента

## Зависимости

- blocked-by: #<номер>
