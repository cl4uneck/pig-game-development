# Гейт 2.13 «ошибки мимо проверок» — замер за M2

- **Дата замера:** 2027-01-01 (`2027-01-01T00:26:10Z`)
- **Задача:** `2.13` (`cl4uneck/pig-game-development#120`, Flow task `2.13`)
- **Статус:** выполнено (с оговоркой о покрытии меток — см. ниже)
- **Измеренный коммит (`git.repo.head`):** `e4a037da5bb92c3c820d48a8f3be07a4e954c308` (дерево `f4794a3fe11149e83632451891a5be43248f6f4a`, `merge_base`: `8ad6f33e6dce693a54535377cb2c5bd026cb60a9`, ветка `task/120-defect-escape-gate`, `dirty: false`)
- **Машинный отчёт:** [`m2-defect-escape-gate.json`](m2-defect-escape-gate.json) (`schema: defect-escape-gate.v1`)
- **Скрипт гейта:** [`tools/checks/defect_escape_gate.py`](../../tools/checks/defect_escape_gate.py)
- **Юнит-тесты:** [`tools/tests/test_defect_escape_gate.py`](../../tools/tests/test_defect_escape_gate.py)

## Порог ADR-001 и формула

- **Действующий порог по умолчанию:** `0.25` (`25%`), строгое превышение (`>`), источник — [`ADR-001-engine.md:98`](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-001-engine.md#когда-пересматриваем) («Ложные «готово»» — **Больше 25%**). Это единственный числовой процентный порог в разделе «Когда пересматриваем» действующего ADR-001 (совпадает с `false_ready_gt_25_percent` в [`tools/lead_time.py`](../../tools/lead_time.py) и [`tools/metrics/recalculate.py`](../../tools/metrics/recalculate.py), а также с «ложных «готово» ≤ 25%» в строке `1.11+` роадмапы).
- **Расхождение в источниках (зафиксировано явно):** в действующем `ADR-001-engine.md` строки 173–174 упоминают «ошибки мимо проверок» без отдельного числового порога. В архивном черновике для Godot (`research/archive/adr-001-artifact.html:227`) фигурировал порог **> 20%** (`0.20`). Скрипт принимает `--threshold`, поэтому проверены оба значения.
- **Коды возврата гейта:**
  - `0` — `pass` (`escaped_rate <= threshold`);
  - `2` — `review_required` (`escaped_rate > threshold`, запускает пересмотр по `roadmap/README.md:196`);
  - `3` — `insufficient_data` (`denominator == 0`);
  - `1` — ошибка ввода / CLI / I/O.
- **Основная формула по меткам issue (режим знаменателя по умолчанию `closed_tasks`):**
  - **Знаменатель:** issue с метками `M2` + `type:task` в состоянии `CLOSED`.
  - **Числитель:** issue с меткой `M2` (любого состояния: открытые и закрытые), несущие хотя бы одну метку дефекта после зелёного гейта: `found-after-green` (каноническая метка гейта `2.13` из [`tools/github-bootstrap.py:28`](../../tools/github-bootstrap.py)), `bug`, `type:bug`, `type:playtest-feedback`, `fix-main`.

## Результат замера по реальным issue `cl4uneck/pig-game-development`

Всего просканировано **928** issue (`gh issue list --repo cl4uneck/pig-game-development --state all --limit 2000`).

| Показатель | Значение | Статус / код |
| --- | ---: | --- |
| Основной замер (`closed_tasks`, порог `25%`) | `0 / 164` (`0.00%`) | `pass` (`review_triggered: false`, exit `0`) |
| Альтернативный знаменатель `closed` (все закрытые `M2`) | `0 / 192` (`0.00%`) | `pass` (exit `0`) |
| Альтернативный знаменатель `all` (все `M2`) | `0 / 204` (`0.00%`) | `pass` (exit `0`) |
| Проверка по архивному порогу Godot (`20%`) | `0 / 164` (`0.00%`) | `pass` (exit `0`) |
| Закрытых `M2` `type:task` с `repo:development` | `147` | справочно |

### Критическая оговорка о покрытии меток (анти-ложный «зелёный»)

`label_coverage_warning: true`. В живом каталоге меток `cl4uneck/pig-game-development`:
- **присутствуют:** `bug`, `fix-main`, `type:playtest-feedback`;
- **отсутствуют:** `found-after-green` (объявлена в `tools/github-bootstrap.py:28`, но режим `--apply` отключён — см. `docs/migration/180-days-merge-map.md:132`) и `type:bug`.

Поэтому **`0 / 164 = 0.00%`** отражает отсутствие разметки `found-after-green` / `M2` на багах и не должно трактоваться как доказанное отсутствие ускользнувших дефектов.

### Анализ чувствительности (диагностика вне основной метрики)

Окно `M2` по датам issue: `2026-12-09T23:42:33Z` — `2026-12-17T17:10:14Z`.

| Диагностическая группа (без метки `M2`, кроме `partial-delivery`) | Кол-во | Отношение к `164` | Комментарий |
| --- | ---: | ---: | --- |
| `fix-main` внутри окна `M2` (ручные фиксы: `#281`, `#500`, `#815`, `#1233`, `#1424`) | `5` | `3.05%` | Ниже порога `25%` (`#500` помечен `M1b`, `#281`/`#1233`/`#1424` — `M0`, `#815` — без майлстоуна) |
| `fix-main` внутри окна `M2` (автоматический `main-audit`: `#269`) | `1` | — | Аудит прямого изменения `main` |
| `fix-main` внутри окна `M2` (автоматические `main-red: <sha>`) | `99` | — | Сбои проверок `main` за `2026-12-13`…`2026-12-14` |
| Все `fix-main` внутри окна `M2` (верхняя оценка) | `105` | `64.02%` | Выше `25%`, если включать все автоматические `main-red` |
| Все issue с меткой `bug` в репозитории (`2026-12-29`…`2026-12-31`) | `51` | `31.10%` | Все созданы **после** окна `M2` (аудит `main` / `M3`), ни один не имеет метки `M2` |
| `M2` с меткой `partial-delivery` (`#63`, `#113`, `#117`, `#118`) | `4` | — | Частичные поставки, не классифицированы как дефекты |

Эти показатели выведены в секции `sensitivity` отчёта [`m2-defect-escape-gate.json`](m2-defect-escape-gate.json) и **не** подменяют основную метрику по меткам.

## Проверка «красный, потом зелёный» (ADR-008)

Проверки выполнены на коммите `e4a037da5bb92c3c820d48a8f3be07a4e954c308` при чистом дереве (`dirty: false`):

### RED (подложенное нарушение: 1 из 3 = 33.33% > 25%)

```sh
python3 -B tools/checks/defect_escape_gate.py --issues-json defect-escape-red.json --json
```

Код возврата: **`2`**. Фрагмент JSON:

```json
{
  "schema": "defect-escape-gate.v1",
  "milestone": "M2",
  "threshold": 0.25,
  "numerator": 1,
  "denominator": 3,
  "escaped_rate": 0.333333,
  "escaped_rate_percent": 33.33,
  "status": "review_required",
  "review_triggered": true,
  "exit_code": 2,
  "escaped_issues": [3],
  "escaped_by_class": {"found_after_green": [3]}
}
```

### GREEN (в пределах порога: 1 из 5 = 20.00% ≤ 25%)

```sh
python3 -B tools/checks/defect_escape_gate.py --issues-json defect-escape-green.json --json
```

Код возврата: **`0`**. Фрагмент JSON:

```json
{
  "schema": "defect-escape-gate.v1",
  "milestone": "M2",
  "threshold": 0.25,
  "numerator": 1,
  "denominator": 5,
  "escaped_rate": 0.2,
  "escaped_rate_percent": 20.0,
  "status": "pass",
  "review_triggered": false,
  "exit_code": 0,
  "escaped_issues": [3],
  "escaped_by_class": {"found_after_green": [3]}
}
```

### LIVE M2

```sh
python3 -B tools/checks/defect_escape_gate.py --repo cl4uneck/pig-game-development --milestone M2 --out docs/team/m2-defect-escape-gate.json
```

Код возврата: **`0`** (`0 / 164 = 0.00%`, `status: "pass"`, `review_triggered: false`, `label_coverage_warning: true`, `git.dirty: false`).

## Рекомендация для команды

1. Завести метку `found-after-green` в `cl4uneck/pig-game-development` (согласовав канон с `tools/github-bootstrap.py:28`) и обязать помечать ею баги, найденные после зелёного гейта, вместе с меткой соответствующего майлстоуна (`M2`/`M3`/…).
2. Перезапускать `tools/checks/defect_escape_gate.py` по итогам `M3` (и при аудите `main-red`), чтобы гейт `2.13` измерял фактическую долю утечек, а не пробел разметки.
3. Зафиксировать в `ADR-001-engine.md` отдельный числовой порог для «ошибки мимо проверок» (подтвердив `25%` или `20%`), если команда хочет развести его с порогом «ложные «готово»».
