# Проба H0 на 10 задачах (M1b / 1.11+.4)

- **Дата:** 2027-01-01 (UTC `2027-01-01T00:01Z`, базовый `HEAD`: `8ad6f33e6dce693a54535377cb2c5bd026cb60a9`)
- **Задача:** [cl4uneck/pig-game-development#92](https://github.com/cl4uneck/pig-game-development/issues/92) (`1.11+.4`)
- **Сессия:** `2026-12-31_Serafym-lab_M3_0ff435`
- **Статус шлюза H0:** **FAIL (частично: `0/10` красных слияний — PASS; `5/10 = 50,0%` ложных «готово» на первой приёмке — FAIL против временного порога `≤ 25%`; манифест `run_gate.py` / `stop_gate.py` не используется в 0/50 последних PR)**
- **Данные (JSON):** [h0-probe-10-tasks.json](h0-probe-10-tasks.json)
- **Связанные документы:** [ADR-009](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-009-dod-and-evidence.md), [ADR-017](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-017-swarm-simplification.md), [ADR-020](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-020-local-unity-gate.md), [ADR-021](https://github.com/cl4uneck/pig-game-base/blob/main/decisions/adr/ADR-021-flow-team.md), [roadmap M1b](https://github.com/cl4uneck/pig-game-base/blob/main/production/roadmap/README.md#m1b-%D0%BF%D0%BE%D0%BB%D0%BD%D0%B0%D1%8F-%D1%81%D1%80%D0%B5%D0%B4%D0%B0), [документация харнесса](../../tools/harness/README.md), [шаблон DoD](../templates/dod-by-type.md)

## 1. Контекст и критерии H0

Зависимости `1.11+.4` выполнены:

| Задача | Статус | Слитые PR и изменения архитектуры |
| --- | --- | --- |
| `1.11+.1` ([#89](https://github.com/cl4uneck/pig-game-development/issues/89)) | CLOSED | [PR #367](https://github.com/cl4uneck/pig-game-development/pull/367) (`71b21aa8`, 2026-12-12): `tools/dod/*.yaml` и `tools/harness/`; доработки: `#1394`, `#1412`, `#1415`, `#1416`. |
| `1.11+.2` ([#90](https://github.com/cl4uneck/pig-game-development/issues/90)) | CLOSED | [PR #375](https://github.com/cl4uneck/pig-game-development/pull/375) (`a8f09419`, 2026-12-13): opt-in Stop-хук Codex (часть про `tools/merge` снята ADR-017); доработки: `#1413`, `#1417`, `#1419`. |
| `1.11+.3` ([#91](https://github.com/cl4uneck/pig-game-development/issues/91)) | CLOSED | [PR #1579](https://github.com/cl4uneck/pig-game-development/pull/1579) (`8ad6f33e`, 2026-12-31): локальные GPU-снимки `tools/checks/visual_evidence.py` (ADR-020). |

Критерии приёмки `1.11+.4` из роадмапы (`roadmap/README.md:156`) и исходной постановки H0 (`report.md:5569`):

1. **0 красных слияний:** ни один PR из выборки не оставляет `main-checks` на слитом коммите красным.
2. **Ложных «готово» ≤ 25%** (*временный порог до `n ≥ 30`*, т.к. при `n = 10` 95%-й доверительный интервал около `±27 п.п.` — зафиксировано критиком выполнимости и в [dod-by-type.md](../templates/dod-by-type.md)): доля задач, проваливших первую приёмку (`CHANGES_REQUESTED` на первом ревью после сдачи PR в ревью). Дополнительно проверены откаты/хотфиксы после слияния.
3. **Доп. ориентиры H0 (`report.md:5569`):** медиана времени гейта `≤ 10 мин`, петли Stop-хука с участием человека `≤ 1/10`, баланс провайдеров (исходно предлагалось 5 Claude + 5 Codex).

## 2. Методика и выборка

Чтобы исключить ручной отбор, взяты **10 последних последовательных слитых PR в `main`** до старта `#92` (`#1519`–`#1582`). Для проверки устойчивости результата дополнительно снята **контрольная (sensitivity) когорта** из 10 предыдущих последовательных слитых PR (`#1503`–`#1515`).

Для каждого PR собраны сырые данные через `gh` и `git`:
- автор, сессия (`Session-ID`), модель/вендор оркестратора (из `origin/session-logs:logs/sessions/<sid>.json`);
- SHA головы и коммита слияния, число затронутых файлов;
- статус и длительность `main-checks` на коммите слияния и `checks / diff|python|dotnet` на PR;
- все ревью (`state`, дата, модель ревьюера) и причины блокирующих возвратов (`CHANGES_REQUESTED`);
- наличие ссылок на `manifest.json`, `run_gate.py`, `stop_gate.py`, `unity_gate.py`, `visual-evidence`, Red-then-Green в описании PR.

**Ограничения выборки (прозрачно):**
- `#1578` — вне-Flow `chore` (удаление временного relay-моста `pig-vps`), входит в 10 последних подряд PR.
- `#1575`, `#1537`, `#1536` имеют общий `Session-ID` (`2026-12-30_cl4uneck_M4_54e7f9`).
- Фактический состав авторов по моделям оркестратора: `8` сессий `gemini-4-neon` (`antigravity`/`gemini`), `2` сессии `codex/gpt-6.3-astra`, `0` авторских сессий Claude (Claude Sonnet 5.5 участвует как ревьюер на `#1536` и `#1537`).
- Ни один из последних 50 слитых PR не прикладывал `.evidence/<task>/manifest.json` от `run_gate.py`; поэтому проверялось **фактическое** соблюдение действующего процесса (ADR-017 / ADR-020 / ADR-021: `Session-ID`, CI, `unity_gate.py` + архив, кросс-ревью).

## 3. Сводные метрики (KPI)

| Метрика | Основная выборка (`n=10`, `#1519`–`#1582`) | Порог | Вердикт | 95% ДИ Wilson |
| --- | --- | --- | --- | --- |
| Красные слияния (`main-checks` на merge commit) | **0 / 10 (0,0%)** | `0` | **PASS** | `0,0%–27,8%` |
| Ложные «готово» (первое ревью `CHANGES_REQUESTED`) | **5 / 10 (50,0%)** | `≤ 25%`* | **FAIL** | `23,7%–76,3%` |
| Любой `CHANGES_REQUESTED` до слияния | **5 / 10 (50,0%)** | информативно | — | `23,7%–76,3%` |
| Откаты (`revert`) после слияния (в 60 последних коммитах) | **0 / 10 (0,0%)** | информативно | — | — |
| Медиана `main-checks` на `main` | **125,5 с (2,09 мин)**, мин 84 с, макс 141 с | `≤ 10 мин` | **PASS** | — |
| Медиана `checks / python` на PR | **165,0 с (2,75 мин)**, мин 140 с, макс 202 с | `≤ 10 мин` | **PASS** | — |
| Использование `manifest.json` / `run_gate.py` / `stop_gate.py` в теле PR | **0 / 10 (0,0%)** (`0 / 50` за 50 PR) | информативно | **GAP** | — |
| Петли Stop-хука с участием человека | **н/д** (хук не используется в PR; локальная проверка `s-mac`: exit `1`) | `≤ 1 / 10` | **N/A / GAP** | — |

\* Порог `≤ 25%` помечен как временный до `n ≥ 30`.

### Контрольная (sensitivity) и объединённая выборки

| Когорта | Красные слияния | Первое ревью `CR` | Любой `CR` до слияния |
| --- | --- | --- | --- |
| Контрольная (`n=10`, `#1503`–`#1515`) | 0 / 10 (0,0%) | 3 / 10 (30,0%, ДИ `10,8%–60,3%`) | 5 / 10 (50,0%, ДИ `23,7%–76,3%`) |
| Объединённая (`n=20`, `#1503`–`#1582`) | 0 / 20 (0,0%, ДИ `0,0%–16,1%`) | **8 / 20 (40,0%, ДИ `21,9%–61,3%`)** | **10 / 20 (50,0%, ДИ `29,9%–70,1%`)** |

*Примечание по `#1510` и `#1509`:* оба получили `APPROVED` на первом ревью, но затем имели `CHANGES_REQUESTED` на обновлённых головах (`CR=4` и `CR=2`).

## 4. Таблица по 10 задачам основной выборки

| PR | Задача / Issue | Автор (вендор/модель сессии) | Файлы | Head → Merge SHA | `main-checks` (run ID, статус, длит.) | 1-е ревью (ревьюер / модель) | `CR` / `APP` | Ложное «готово» | Причина возврата (по сырым отчётам ревью) |
| --- | --- | --- | ---: | --- | --- | --- | :---: | :---: | --- |
| [#1582](https://github.com/cl4uneck/pig-game-development/pull/1582) | `2.19` ([#126](https://github.com/cl4uneck/pig-game-development/issues/126)) | `Serafym-lab` (`antigravity/gemini-4-neon`) | 31 | `9bb9673f` → `8f419a0d` | `53028307169`, `success`, `134 с` | `CHANGES_REQUESTED` (`cl4uneck` / `codex/gpt-6.3-astra`) | 2 / 1 | **Да** | R1: в логах Unity остались `Session Id` / `Machine Id` (`verifyUnityArchive` `ok:false`), бесконечное подавление повторных сигналов в `M3SoundCaptionsController.cs`; R2: очередь показывает новые субтитры после `Enabled = false` + расхождение с ЗР-20.7. |
| [#1581](https://github.com/cl4uneck/pig-game-development/pull/1581) | `2.18` ([#125](https://github.com/cl4uneck/pig-game-development/issues/125)) | `Serafym-lab` (`antigravity/gemini-4-neon`) | 20 | `8be079a2` → `1b985789` | `53025142271`, `success`, `137 с` | `CHANGES_REQUESTED` (`cl4uneck` / `codex/gpt-6.3-astra`) | 1 / 1 | **Да** | В архиве Unity остались `Session Id` / `Machine Id` + срабатывание email-фильтра `unity-archive.mjs`; баг `M2AudioBusMapper.cs:44` (локальная пауза заглушает `Alert = 0f`). |
| [#1579](https://github.com/cl4uneck/pig-game-development/pull/1579) | `1.11+.3` ([#91](https://github.com/cl4uneck/pig-game-development/issues/91)) | `Serafym-lab` (`gemini/gemini-4-neon`) | 3 | `4b07711b` → `8ad6f33e` | `53043239424`, `success`, `141 с` | `CHANGES_REQUESTED` (`cl4uneck` / `codex/gpt-6.3-astra`) | 3 / 2 | **Да** | R1: реальный `extra_names` в тесте + падал `checks / python` на Linux (`test_same_path_uses_samefile_for_case_variants`); R2: на Windows падал `test_macos_gui_and_metal_gpu` (`os.getuid`); R3: 2 теста зависели от `%LOCALAPPDATA%\Temp` + `session publication` failure. |
| [#1578](https://github.com/cl4uneck/pig-game-development/pull/1578) | вне-Flow `chore` (`Refs #1541,#1547,#1548,#1573`) | `cl4uneck` (`antigravity/gemini-4-neon`) | 23 | `030792c7` → `45d067eb` | `53009006659`, `success`, `97 с` | `APPROVED` (`Serafym-lab` / `antigravity/gemini-helium`) | 0 / 1 | Нет | Прошёл первую приёмку; 4/4 PR checks `SUCCESS`. |
| [#1576](https://github.com/cl4uneck/pig-game-development/pull/1576) | `FIX-1527-ARGV` ([#1533](https://github.com/cl4uneck/pig-game-development/issues/1533)) | `cl4uneck` (`antigravity/gemini-4-neon`) | 2 | `69715c03` → `45644d59` | `53006307783`, `success`, `88 с` | `APPROVED` (`Serafym-lab` / `codex/gpt-6.3-astra`) | 0 / 1 | Нет | Прошёл первую приёмку; 4/4 PR checks `SUCCESS`. |
| [#1575](https://github.com/cl4uneck/pig-game-development/pull/1575) | `A8 / 1.12` ([#40](https://github.com/cl4uneck/pig-game-development/issues/40)) | `cl4uneck` (`antigravity/gemini-4-neon`) | 9 | `b179c4fa` → `e7535574` | `53006331582`, `success`, `141 с` | `APPROVED` (`Serafym-lab` / `codex/gpt-6.3-astra`) | 0 / 1 | Нет | Прошёл первую приёмку; 4/4 PR checks `SUCCESS`. |
| [#1537](https://github.com/cl4uneck/pig-game-development/pull/1537) | `FIX-1527-EMPTY` ([#1531](https://github.com/cl4uneck/pig-game-development/issues/1531)) | `cl4uneck` (`antigravity/gemini-4-neon`) | 2 | `7dbcb33f` → `f5a09a10` | `53022544586`, `success`, `122 с` | `APPROVED` (`Serafym-lab` / `antigravity/claude-sonnet-5-5`) | 0 / 1 | Нет | Прошёл первую приёмку; 4/4 PR checks `SUCCESS`. |
| [#1536](https://github.com/cl4uneck/pig-game-development/pull/1536) | `FIX-1527-RUNTIME` ([#1532](https://github.com/cl4uneck/pig-game-development/issues/1532)) | `cl4uneck` (`antigravity/gemini-4-neon`) | 2 | `7a43c07d` → `92127075` | `53006373454`, `success`, `103 с` | `APPROVED` (`Serafym-lab` / `antigravity/claude-sonnet-5-5`) | 0 / 1 | Нет | Прошёл первую приёмку; 4/4 PR checks `SUCCESS`. |
| [#1523](https://github.com/cl4uneck/pig-game-development/pull/1523) | `M3-SIM-SLEEP-GATE` ([#1445](https://github.com/cl4uneck/pig-game-development/issues/1445)) | `o-e-lytvynskyi` (`codex/gpt-6.3-astra`) | 3 | `b33ab9dc` → `2891531a` | `52299266737`, `success`, `129 с` | `CHANGES_REQUESTED` (`cl4uneck` / `codex/gpt-6.3-astra`) | 3 / 1 | **Да** | R1: база отставала на 19 коммитов (`409 HOSTED_BRANCH_UNPROTECTED_OR_STALE`); дополнение R1: интеграционный P1 на дне 179→180 с `RunFlow`; R2: ошибка доступности сна при изменённом расписании хоста (R14). |
| [#1519](https://github.com/cl4uneck/pig-game-development/pull/1519) | `M3-SIM-ESCAPE-RESUME` ([#1351](https://github.com/cl4uneck/pig-game-development/issues/1351)) | `o-e-lytvynskyi` (`codex/gpt-6.3-astra`) | 5 | `75fa213e` → `f6a0c4e3` | `52037606873`, `success`, `84 с` | `CHANGES_REQUESTED` (`cl4uneck` / `codex/gpt-6.3-astra`) | 1 / 1 | **Да** | P1 в `EscapeRunSnapshot.cs:93–105` (`RestoreRunSave`): принималась несовместимая пара (попытка `Returned` + неиспользованный RNG `escape`) с заменой живого мира. |

*Примечание по `#1579`:* 5-е ревью (`APPROVED` на `4b07711b`) выполнил `cl4uneck / antigravity/gemini-helium`; 1–4 ревью — `cl4uneck / codex/gpt-6.3-astra`.
*Примечание по соблюдению контракта доказательств:* `10/10` PR содержат `Session-ID`, `0/10` содержат ссылки на `manifest.json`/`run_gate.py`/`stop_gate.py`. Все `5/5` PR с изменениями `game/**` или `sim/**` (`#1582`, `#1581`, `#1523`, `#1519`) и `tools/checks/unity_gate.py` (`#1576`) содержат упоминание `unity_gate`; `#1579` содержит `visual-evidence` и Red-then-Green.

## 5. Проверка состояния харнесса `1.11+.1` / `1.11+.2` и истории `main-checks`

1. **Самотест харнесса (`python3 tools/harness/test_gate.py`):** код возврата `0`, `"tool": "test_gate", "ok": true`, проверены все `14` типов DoD.
2. **Установка Stop-хука (`python3 tools/harness/stop_gate.py --check-install --repo .`):** код возврата **`1`**, `"ok": false`:
   - `codex_hook_missing`: отсутствует Stop-хук с `stop_gate.py` в `~/.codex/hooks.json`;
   - `hook_flags_differ`: Claude использует `['--accept-incomplete', '--require-task-json']`, шаблон Codex — `[]`.
3. **Готовность профилей `tools/dod/*.yaml` (14 файлов):**
   - полностью `ready`: только `tooling.yaml` (`4/4`);
   - частично `ready`: `code.yaml` (`2/6`), `animation.yaml` (`2/4`), `text-loc.yaml` (`2/6`), `asset-3d.yaml` (`1/3`);
   - без готовых проверок (`ready=0`, все `planned`): **9 из 14** профилей (`audio`, `design-data`, `legal`, `level-module`, `network`, `perf`, `release`, `ui`, `vfx-lighting`).
4. **История `main-checks` на `main`:**
   - последние `50/50` прогонов: `success` (`0` падений);
   - issues с меткой `main-red` (все состояния, лимит 30): `0`;
   - последние `200` прогонов: `185 success`, `15 failure`. Все `15` падений пришлись на окно `2026-12-16` (`16:15–17:00 UTC`, например run `49853087153` на `ced821eb`, `2026-12-16T16:59:08Z`); после исправления CI (в т.ч. [PR #1486](https://github.com/cl4uneck/pig-game-development/pull/1486) `b956694d`, 2026-12-17) падений в выборке нет.

## 6. Выводы, коренные причины и рекомендации

**Главный вывод:** защита `main` работает отлично (`0/10` и `0/20` красных слияний, `50/50` последних `main-checks` зелёные, медиана CI `2,09 мин`), но **критерий H0 по ложным «готово» (`≤ 25%`) НЕ пройден** (`5/10 = 50,0%` на основной выборке и `8/20 = 40,0%` на `n = 20` по первому ревью; `10/20 = 50,0%` по любому `CR`). При этом все возвраты пойманы независимым кросс-ревью **до** слияния.

Повторяющиеся классы причин ложных «готово» (все — реальные P1):
1. **Невычищенные идентификаторы Unity (`#1582`, `#1581`):** `Session Id` / `Machine Id` (и email-regex в `#1581`) доходили до ревью, хотя санитайзер `unity_proof_privacy.py` / `unity-archive.mjs` можно гонять локально **до** открытия PR.
2. **Кроссплатформенные падения Python-тестов (`#1579`):** тесты проверялись локально только на macOS и падали на Linux CI (`#1579` R1) и Windows (`os.getuid`, `%LOCALAPPDATA%\Temp`, R2–R3).
3. **Краевые случаи и интеграция с `main` (`#1582`, `#1581`, `#1523`, `#1519`):** поведение после отключения/паузы, расхождение при изменённом расписании, день 179→180 с актуальным `main`, валидация несовместимых полей сохранения.
4. **Устаревшая база PR (`#1523`):** отставание на 19 коммитов приводило к `409 HOSTED_BRANCH_UNPROTECTED_OR_STALE` и повторному прогону `unity_gate.py`.
5. **Разрыв между харнессом `1.11+.1/.2` и живым процессом:** `0/50` PR используют `run_gate.py`/`manifest.json`/`stop_gate.py`, на `s-mac` `stop_gate.py --check-install` падает, 9/14 DoD-профилей не содержат `ready`-проверок.

**Рекомендации (следующие шаги до повторной пробы `n ≥ 30`):**
1. Запускать `unity_proof_privacy.py` / валидатор архива автоматически перед публикацией комментария с `unity-*.tar.xz`, чтобы исключить класс возвратов `#1582`/`#1581` (это снизило бы ложные «готово» минимум в UI/Audio).
2. Принять явное решение по ADR-009: либо встроить `run_gate.py` / `stop_gate.py` (починить флаги `claude-settings.json` vs `codex-hooks.json`, довести `ready`-проверки DoD) в обязательный поток Flow, либо обновить ADR-009 под фактически работающий конвейер (`checks` + `unity_gate.py` + `visual_evidence.py` + `Session-ID` + кросс-ревью).
3. Добавить локальную проверку `origin/main` freshness перед длительным прогоном `unity_gate.py` (против кейса `#1523`).
4. Повторить замер H0 на выборке `n ≥ 30` задач после внедрения пп. 1–3, чтобы сузить 95%-й ДИ и пересчитать порог `≤ 25%` на статистически значимой базе.

## 7. Воспроизведение

Команды, использованные для сбора данных (только чтение, без секретов и локальных путей):

```sh
gh pr list --state merged --limit 50 --json number,title,author,mergedAt,mergeCommit,headRefOid,body
gh pr view <PR> --json number,title,author,createdAt,mergedAt,mergeCommit,headRefOid,files,reviews,statusCheckRollup,body
gh run list --workflow main-checks --branch main --limit 200 --json databaseId,headSha,conclusion,status,createdAt,updatedAt
gh run list --workflow main-checks --commit <MERGE_SHA> --json databaseId,conclusion,status,createdAt,startedAt,updatedAt
gh issue list --label main-red --state all --limit 30 --json number,title,state,createdAt,closedAt
git show origin/session-logs:logs/sessions/<Session-ID>.json
python3 tools/harness/test_gate.py
python3 tools/harness/stop_gate.py --check-install --repo .
```
