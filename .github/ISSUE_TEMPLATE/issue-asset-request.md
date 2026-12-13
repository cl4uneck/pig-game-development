---
name: Заказ ассета
about: Модель, анимация, иконка или модуль по спеке. Делает агент, принимает человек по листу
title: "[asset] <id ассета>"
labels: ["type:asset-3d", "needs-accept:S"]
assignees: []
---

<!-- Тип: asset-3d | animation | level-module | ui (2D, иконки). -->

## Ассет

- id: `<например pig_tamworth_adult>`
- Класс: <предмет | свинья | человек | модуль | иконка | клип>
- Спека: `content/art/<…>.json` (если нет — агент пишет её первой)
- Скилл агента: `<model-prop | model-pig | model-character | rig-quadruped | anim-clips | death-clip>`

## Зачем в игре

<Где игрок это увидит. Какой тег прохода или механику обслуживает.>

## Бюджеты

- Треугольники: <…>; кости: <…>; палитра: `content/art/palettes/<stage>.json`

## «Готово»

- [ ] Проверки `tools/dod/<type>.yaml` зелёные, манифест приложен.
- [ ] Лист 4 видов (или ролик ≤ 30 с для клипа) в PR.
- [ ] Строка в `assets/provenance.jsonl`.
- [ ] Приёмка: <S | C выборочно> по карточке <ART-S… | ANIM-S…>, итерация <N из 3>.
