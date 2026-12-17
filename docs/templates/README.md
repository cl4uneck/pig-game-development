# Шаблоны

Черновик от 9 декабря 2026, прогон `2026-12-09-autonomy-readiness`. Переносит их карточка C-00 (`docs/cards/00-bootstrap.md`) скриптом `tools/migrate/migrate_toolkit.py`.

| Файл | Что это | Где в репозитории игры |
|---|---|---|
| `task-card-human-via-ai.md` | Формат карточки человека, правила промптов, приёмки и голосования, пустой шаблон и пример | `docs/templates/task-card-human-via-ai.md` |
| `dod-by-type.md` | «Готово» по 14 типам задач для людей; ссылки на `tools/dod/<type>.yaml` | `docs/templates/dod-by-type.md` |
| `issue-*.md` | 10 шаблонов issue | `.github/ISSUE_TEMPLATE/` |
| `check_cards.py` | Линтер карточек, шаблонов issue и покрытия обзора | `tools/cards/check_cards.py` |
| `tests/red/` | Подложенные ошибки для красного прогона линтера | `tools/cards/tests/red/` |

## Шаблоны issue

| Файл | Когда |
|---|---|
| `issue-agent-task.md` | Любая задача агенту из бэклога |
| `issue-human-card.md` | Человек берёт карточку |
| `issue-decision.md` | Агент готовит варианты решения |
| `issue-design-vote.md` | Голосование трёх (Р34), с правилом голосования |
| `issue-bug.md` | Баг; метка `escaped-defect`, если прошёл мимо гейта |
| `issue-asset-request.md` | Модель, клип, иконка, модуль |
| `issue-text-batch.md` | Партия текстов ≤ 2000 слов |
| `issue-acceptance.md` | Запрос приёмки через дайджест |
| `issue-playtest-session.md` | Плейтест и сессии через Steam |
| `issue-steamworks-step.md` | Ручной шаг в кабинете Steamworks |

GitHub не требует полей в шапке Markdown-шаблона: `title`, `labels`, `type`, `assignees` необязательны ([docs.github.com](https://docs.github.com/en/communities/using-templates-to-encourage-useful-issues-and-pull-requests/configuring-issue-templates-for-your-repository)). Мы требуем `name`, `about`, `title` и `labels`, чтобы выбор шаблона и метки работали одинаково. Формы YAML (`.yml`) требуют `name`, `description`, `body` ([синтаксис форм](https://docs.github.com/en/communities/using-templates-to-encourage-useful-issues-and-pull-requests/syntax-for-issue-forms)); их можно сделать позже из этих файлов.

## Метки

Линтер пускает только метки из этого списка. Новую метку сначала добавьте сюда и в `check_cards.py`.

| Метка | Смысл |
|---|---|
| `type:<type>` | Тип задачи, 13 значений из `dod-by-type.md` |
| `owner:S`, `owner:O`, `owner:C` | Кто ведёт карточку |
| `needs-accept:S`, `needs-accept:O`, `needs-accept:C` | Ждёт приёмки человека (одна семья меток для всех) |
| `needs:editor`, `needs:gpu` | Для локальной проверки нужен редактор Unity или GPU автора PR |
| `status:ready` | Можно брать |
| `human-card`, `vote`, `decision` | Карточка, голосование, подготовка решения |
| `bug`, `escaped-defect` | Баг; баг после зелёного гейта |
| `playtest`, `steamworks` | Сессии с людьми; ручные шаги Steam |

На PR ставят `human-gate` для утверждения визуального стиля, вердикта плейтеста и правок по нему. Такой PR сливает человек кнопкой GitHub. Метки метрик PROD-C3 — `false-done`, `manual-intervention`, `player-visible`.

## Где что лежит

- Сырые доказательства — только `.evidence/<issue>/` (манифест, логи, отчёты, `review.json`).
- Пакеты для людей — только `digest/<дата>/` (дайджест PROD-S1).
- Ответ человека — одна грамматика: `<id> ok`, `<id> ok с замечаниями: …`, `<id> нет: …`, `<id> позже`.

## Проверка

В репозитории игры (строго, без `--warn-only`):

```bash
python3 tools/cards/check_cards.py --cards docs/cards --issues .github/ISSUE_TEMPLATE --coverage docs/cards/coverage.json
python3 tools/migrate/migrate_toolkit.py --target . --check-only
```

Красный прогон линтера: `python3 tools/cards/check_cards.py --cards tools/cards/tests/red/cards --issues tools/cards/tests/red/issues --coverage tools/cards/tests/red/coverage.json` — ждём код 1 и 17 подложенных ошибок.

Что ловит линтер:

| Правило | Пример ошибки |
|---|---|
| Все поля карточки, промпт агенту, пункты «Машина» и «Человек» в приёмке | нет поля «Время» |
| ID без дублей, ссылки только на существующие карточки | `GD-99` |
| Если в старой карточке в приёмке указано ревью другого вендора, линтер проверяет наличие шага по его запуску | Стандартный шаг пропущен |
| Ссылки по заголовку или цитате, не по номеру строки | «строки 26 и 252» |
| Пути репозитория игры; файлы прогона только с `project-pig-research:` | путь к папке прогона без этой приставки |
| Одна грамматика ответа | `/accept`, `needs-design-review` |
| Нет циклов в полях «Зависимости» | C-98 → C-99 → C-98 |
| У каждого пункта обзора есть карточка; у дисциплины 6а — карточка о ней (ключевые слова) | дисциплина «Звук» закрыта карточкой не о звуке |

`--index docs/cards/INDEX.md` пересобирает индекс карточек: первой идёт C-00.

Прогоны этого прогона исследования: `project-pig-research: architecture-docs/research/2026-12-09-autonomy-readiness/toolkit/evidence/tasks/` (`check_cards.green.log` — строгий зелёный, `check_cards.red.log` — красный, `check_cards.migrate.log` — проверка путей migrate_toolkit.py).
