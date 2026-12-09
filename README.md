# Pig Game Development (**180 DAYS**)

Репозиторий разработки кооперативной 3D-игры **180 DAYS** на Unity.

- **Правила оркестрации (точка входа для агентов):** [AGENTS.md](AGENTS.md)
- **Библиотека-навигатор и таблица шаблонов:** [library.md](library.md)
- **Команда гейм-студии (субагенты):** [subagents.md](subagents.md)
- **Скиллы и встроенные тулзы:** [skills.md](skills.md)
- **База знаний проекта:** [cl4uneck/pig-game-base](https://github.com/cl4uneck/pig-game-base)
- **Исследования (первичные источники, ADR, роадмапа):** [cl4uneck/project-pig-research](https://github.com/cl4uneck/project-pig-research)
- **Локальная раскладка:** все три репозитория лежат рядом в `~/work/project-pig/` (`pig-game-development/`, `pig-game-base/`, `project-pig-research/`); на этом построены относительные пути в `library.md` и `tools/kb_lookup.py`.

> Секция статистики ниже поддерживается **`library-supervisor`** и пересобирается автоматически скриптом `tools/supervisor_sync.py` из по-сессионных логов `logs/sessions/`. Не редактируйте таблицы вручную.

---

<!-- STATS:START -->
## 1. Профили контрибьюторов

| Контрибьютор | Задачи | Майлстоуны | Активное время агентов | Доля времени | Основная модель (`effort`) | Расчётная стоимость API | Профиль |
| :--- | :---: | :--- | :---: | :---: | :--- | :---: | :--- |
| `o-e-lytvynskyi` | 1 | M0 | 1h 30m | 100% | `claude-opus-5-5` (`high`) | $0.00 | [o-e-lytvynskyi.json](logs/contributors/o-e-lytvynskyi.json) |
| `cl4uneck` | 0 | — | 0m | 0% | — | $0.00 | [cl4uneck.json](logs/contributors/cl4uneck.json) |

## 2. Использованные скиллы, субагенты и тулзы

| Категория | Название | Происхождение | Использований | Контрибьюторов | Последнее использование |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `skill` | `workflow-authoring` | `external` | 1 | 1 | 2026-12-09 |
| `tool` | `log_session.py` | `home` | 1 | 1 | 2026-12-09 |
| `tool` | `parallel_test_runner.py` | `home` | 1 | 1 | 2026-12-09 |
| `tool` | `unity_meta_check.py` | `home` | 1 | 1 | 2026-12-09 |

## 3. Журнал задач и запусков

| Дата | Майлстоун | Задача | Контрибьютор | Модель (`effort`) | Активное время | Использовано (скиллы / роли / тулзы) | API-стоимость |
| :--- | :---: | :--- | :--- | :--- | :---: | :--- | :---: |
| 2026-12-09 | M0 | `M0-0.7` Скилл machine-inventory: опись машин один раз и автоматически (РА-13) | `o-e-lytvynskyi` | `claude-opus-5-5` (`high`) | 1h 30m | workflow-authoring*, parallel_test_runner.py, unity_meta_check.py, log_session.py | $0.00 |

---

## Общая сводка проекта

- **Всего сессий / выполнено задач:** `1` сессий / `1` задач
- **Активных майлстоунов:** `1` (M0) *(лимит параллельности: до 3 майлстоунов, до 3 тасков)*
- **Суммарное активное время работы агентов:** `1h 30m` *(среднее на задачу: `1h 30m`)*
- **Суммарная расчётная стоимость по API (эквивалент):** `$0.00` *(средняя стоимость задачи: `$0.00`; тарифы: `tools/pricing.json`)*
- **Самые популярные модели и `effort`:** `claude-opus-5-5` (`high`) — 1 (100%, 1h 30m)
- **Вклад контрибьюторов (время / API-$):** `o-e-lytvynskyi`: 1h 30m / $0.00; `cl4uneck`: 0m / $0.00
- **Использованные ресурсы (`home` vs `external`):** скиллов `1` (`1` external), субагентов `0` (`0` external), тулзов `3` (`0` external)
- **Параллельные тесты (без `fail-fast`):** 1/1 задач (100% параллельно), сьютов пройдено 5/5

### Расход токенов (внизу, по контрибьюторам и итого)

- **`o-e-lytvynskyi`:** Input `0` · Cached `0` (`0%` cache hit) · Output `0` · **Total `0`** *(accuracy: `n/a`)*
- **`cl4uneck`:** Input `0` · Cached `0` (`0%` cache hit) · Output `0` · **Total `0`** *(accuracy: `n/a`)*
- **Итого по проекту:** Input **`0`** · Cached **`0`** (`0%` cache hit) · Output **`0`** · **Total `0`**
<!-- STATS:END -->
