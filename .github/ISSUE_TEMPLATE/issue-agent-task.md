---
name: Задача агенту
about: Одна задача для агента с типом, «готово» и доказательствами
title: "[<type>] <что сделать>"
labels: ["type:code"]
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

- [ ] Все проверки из `tools/dod/<type>.yaml` зелёные, манифест `.evidence/<issue>/manifest.json` приложен.
- [ ] У каждой новой проверки есть красный прогон на подложенной ошибке.
- [ ] An independent participant verified the current SHA under [AGENTS.md §8](../../AGENTS.md).
- [ ] Приёмка человека: <S | O | C | не нужна>. Если нужна, приложен ответ человека.

## Ресурсы

- [ ] Нужен редактор Unity (`needs:editor`)
- [ ] Для локальной проверки нужен GPU автора PR (`needs:gpu`)
- Оценка: <N> сессий агента

## Зависимости

- blocked-by: #<номер>
