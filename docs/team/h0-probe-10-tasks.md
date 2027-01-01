# Проба H0 на 10 задачах · 1.11+.4

**FAIL · частичная поставка по [#92](https://github.com/cl4uneck/pig-game-development/issues/92).**
Красных слияний 0/10 (PASS). Первое ревью потребовало доработки в 3/10 PR (30% при цели ≤25%, FAIL).
На десяти PR допустимы максимум два таких возврата. Это ретроспективная проверка процесса по PR.
Влияние локального харнесса на результат установить нельзя.

Срез `main` — `8ad6f33e6dce693a54535377cb2c5bd026cb60a9`. Пересчёт 2027-01-01 UTC, сессия `2027-01-01_Serafym-lab_M3_d79292`.
Исходная сессия `2026-12-31_Serafym-lab_M3_0ff435`. [JSON v2](h0-probe-10-tasks.json) содержит SHA, время UTC,
авторов, все ревью основной десятки и списки PR обеих выборок по 50.

## Первые решения и последующие возвраты

Берём по одному PR на слияние в порядке первой родительской линии от указанного SHA.
Учитываем первый отзыв GitHub по `submitted_at` до слияния, включая ранние решения на прежних SHA.
В таблице A означает APPROVED, CR — CHANGES_REQUESTED. Только CR в первом столбце решений
считается ложным «готово». Повторные запросы внутри PR не увеличивают число задач.

| PR | Слияние 31.12.2026 UTC | Merge SHA | Первое решение | Все решения по порядку | main-checks (success), с |
| --- | --- | --- | --- | --- | ---: |
| [#1579](https://github.com/cl4uneck/pig-game-development/pull/1579) | 21:44:58 | `8ad6f33e` | CR | CR → CR → CR → A → A | [141](https://github.com/cl4uneck/pig-game-development/actions/runs/53043239424) |
| [#1582](https://github.com/cl4uneck/pig-game-development/pull/1582) | 19:49:59 | `8f419a0d` | CR | CR → CR → A | [134](https://github.com/cl4uneck/pig-game-development/actions/runs/53028307169) |
| [#1581](https://github.com/cl4uneck/pig-game-development/pull/1581) | 19:26:12 | `1b985789` | CR | CR → A | [137](https://github.com/cl4uneck/pig-game-development/actions/runs/53025142271) |
| [#1537](https://github.com/cl4uneck/pig-game-development/pull/1537) | 19:07:24 | `f5a09a10` | A | A | [122](https://github.com/cl4uneck/pig-game-development/actions/runs/53022544586) |
| [#1578](https://github.com/cl4uneck/pig-game-development/pull/1578) | 17:31:53 | `45d067eb` | A | A | [97](https://github.com/cl4uneck/pig-game-development/actions/runs/53009006659) |
| [#1464](https://github.com/cl4uneck/pig-game-development/pull/1464) | 17:29:53 | `abe414db` | A | A → CR → CR → CR → CR → CR → A | [126](https://github.com/cl4uneck/pig-game-development/actions/runs/53008695693) |
| [#1536](https://github.com/cl4uneck/pig-game-development/pull/1536) | 17:13:53 | `92127075` | A | A | [103](https://github.com/cl4uneck/pig-game-development/actions/runs/53006373454) |
| [#1575](https://github.com/cl4uneck/pig-game-development/pull/1575) | 17:13:37 | `e7535574` | A | A | [141](https://github.com/cl4uneck/pig-game-development/actions/runs/53006331582) |
| [#1576](https://github.com/cl4uneck/pig-game-development/pull/1576) | 17:13:28 | `45644d59` | A | A | [88](https://github.com/cl4uneck/pig-game-development/actions/runs/53006307783) |
| [#1462](https://github.com/cl4uneck/pig-game-development/pull/1462) | 13:56:51 | `1beb1258` | A | A → CR → CR → CR → CR → CR → A | [109](https://github.com/cl4uneck/pig-game-development/actions/runs/52977196535) |

У #1464 и #1462 первые одобрения от o-e-lytvynskyi пришли 16 декабря. 22 декабря cl4uneck
запросил изменения на тех же коммитах (соответственно `715ec43f` и `ffa04fd7`).
Поэтому любой CR встречается в 5/10 PR (50%). Первые CR были только у #1579, #1582 и #1581.
Для #1579 стоит проверять тесты на Linux и Windows до сдачи, для #1582 и #1581 — проверять
архивы Unity на оставшиеся идентификаторы и поведение звука и субтитров при паузе или отключении.

Строка `Session-ID` есть в 10/10 описаний, уникальных сессий 8. У #1537, #1536 и #1575
общая `2026-12-30_cl4uneck_M4_54e7f9`. Единица подсчёта — PR. Включён и служебный #1578.

Для каждого merge SHA найден один push-прогон GitHub Actions `main-checks` на main.
Разности `updated_at − created_at` в секундах по возрастанию — 88, 97, 103, 109, 122, 126, 134, 137, 141, 141.
Медиана (122 + 126) / 2 = **124 с**, среднее 119,8 с. Это время CI на GitHub.
Медиана локального H0 на Mac и число петель Stop с участием человека — **NOT_MEASURABLE**.

Контрольные слияния 11–20 по той же линии — #1515, #1508, #1523, #1510, #1509, #1519, #1512, #1477, #1487, #1475.
Красных 0/10, первый CR 7/10, любой CR 9/10. Вместе 0/20, 10/20 и 14/20 соответственно.
Контрольная десятка в критерий #92 не входит.

## Упоминания харнесса и доказательства запуска

Ищем имена файлов без учёта регистра в описании, тексте ревью, общих и построчных комментариях.
Исключаем части других имён (например, `flow-manifest.json`). Каждому PR даём один голос на имя
независимо от числа совпадений. Тексты прочитаны 01.01.2027 UTC до обновления #1593,
поэтому границы слияний фиксированы, а поздние правки описаний могут изменить повторный замер.

| Срез | run_gate.py | stop_gate.py | manifest.json | Ссылка на манифест H0 |
| --- | ---: | ---: | ---: | ---: |
| Первые 10 слияний | 0/10 | 0/10 | 0/10 | 0/10 |
| 50 слияний от того же SHA | 2/50 | 2/50 | 0/50 | 0/50 |
| 50 открытых или слитых по дате создания | 1/50 | 1/50 | 1/50 | 0/50 |

В 50 слияниях от #1579 (31.12.2026 21:44:58 UTC) до #1437 (17.12.2026 08:27:08 UTC)
оба имени скриптов есть в описаниях двух PR.

- [#1412](https://github.com/cl4uneck/pig-game-development/pull/1412) меняет run_gate.py и test_gate.py.
  В описании четыре упоминания run_gate.py и одно stop_gate.py, в ревью ещё одно run_gate.py.
  Автор запускал оба скрипта на задаче `fixture` для проверки изменения входов во время прогона.
- [#1413](https://github.com/cl4uneck/pig-game-development/pull/1413) меняет stop_gate.py, gate_contract.py и test_gate.py.
  В описании по одному упоминанию каждого скрипта при сверке после слияния, в ревью ещё четыре stop_gate.py.
  Проверяли обязательные результаты DoD и допустимые коды выхода.

В дополнительном срезе по созданию от #1596 (01.01.2027 00:52:22 UTC) до #1487 (17.12.2026 02:48:19 UTC)
17 открытых и 33 слитых PR. Единственное совпадение по PR — сам отчёт #1593.
В описании три run_gate.py, шесть stop_gate.py и одно manifest.json, в ревью по одному упоминанию скриптов.
Общие и построчные комментарии не добавили совпадений в обоих срезах.
Тесты харнесса и обсуждение отчёта не подтверждают приёмку рабочей задачи через харнесс.
По отсутствию опубликованного манифеста нельзя судить о числе локальных запусков.

## Локальная диагностика и следующий замер

По исходной сессии на s-mac самотест test_gate.py завершился с кодом 0.
Из 14 профилей DoD полностью готов один, у девяти нет готовых проверок.
Проверка установки stop_gate.py вернула 1 (`codex_hook_missing`, `hook_flags_differ`).
Зависимости #90 и #91 закрыты через #375 и #1579. Перед повторной пробой стоит проверить
установку хука и собирать по каждой задаче манифест с SHA, длительность H0 и вмешательства человека.
Затем повторить проверку обоих критериев #92 на последовательных задачах.

## Воспроизведение

```sh
git log --first-parent --merges -50 --format='%H %s' 8ad6f33e6dce693a54535377cb2c5bd026cb60a9
repo=repos/cl4uneck/pig-game-development
# N и SHA берутся из строки слияния. Сверить merge_commit_sha и merged_at.
gh api "$repo/pulls/$N"
gh api --paginate "$repo/pulls/$N/reviews?per_page=100"
gh api --paginate "$repo/issues/$N/comments?per_page=100"
gh api --paginate "$repo/pulls/$N/comments?per_page=100"
gh api "$repo/actions/workflows/main-checks.yml/runs?branch=main&event=push&head_sha=$SHA"
# Для дополнительной выборки оставить открытые или merged_at != null, взять первые 50 на дату среза.
gh api "$repo/pulls?state=all&sort=created&direction=desc&per_page=100"
```
