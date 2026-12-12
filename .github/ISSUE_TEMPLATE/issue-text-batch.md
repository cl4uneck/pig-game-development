---
name: Партия текстов
about: Пакет строк одного домена (события, журнал, черты, титры) до 2000 слов на язык
title: "[text] <домен> партия <N>"
labels: ["type:text-loc", "needs-accept:S"]
assignees: []
---

## Партия

- Домен и таблица: `content/loc/<таблица>.csv`
- Карточка: <NR-…>
- Объём: <слов ru> / <слов en>, не больше 2000 на язык
- Язык-источник: <по решению NR-00>

## Входы

- `docs/narrative/bible.md`, `docs/narrative/tone-guide.md`, `docs/narrative/rubric.yaml`, `content/glossary.csv`
- Данные: `content/narrative/<…>/*.json`

## «Готово»

- [ ] `tools/loc/check_strings.py` зелёный (покрытие, формы, плейсхолдеры, длина, глоссарий, токены ввода).
- [ ] `tools/narrative/fact_lint.py` зелёный, если в тексте есть факты о свиньях (скрипт пишет NR-02).
- [ ] `.evidence/<issue>/review.json` агента другого вендора: все строки выше порога рубрики.
- [ ] Пакет `digest/<дата>/<партия>.md`: ключ — ru — en — обратный перевод — оценка.
- [ ] S ответил на каждую строку (`<ключ> ok` / `<ключ> ok с замечаниями: …` / `<ключ> нет: …`).
- [ ] У каждой строки `origin_*` и `status`.
