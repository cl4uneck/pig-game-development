# M1b: контрольный пример недельного отчёта 1.12

Дата: 2026-12-13. Статус: синтетическая QA-фикстура для A8
(`M1B-LEAD-TIME-FIXTURE`, issue #421), не фактический отчёт команды.
Все SHA ниже вымышлены; они не обозначают коммиты в GitHub.

## Источники и границы

Прочитан локальный снимок `pig-game-base` @
`e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9`:

| Источник | Что проверяет пример |
| --- | --- |
| [Роадмапа, строка 1.12](https://github.com/cl4uneck/pig-game-base/blob/e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9/production/roadmap/README.md) | Еженедельные вмешательства, скорость цикла, ложные «готово», ошибки мимо проверок и время до принятого результата |
| [Параллельный план, 0.2 и A8](https://github.com/cl4uneck/pig-game-base/blob/e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9/production/roadmap/parallel-plan.md#02-как-меряем-успех) | От первого коммита до зелёных обязательных проверок на слитом SHA; части времени, контрактные повторы; независимый пересчёт |
| [ADR-001, «Когда пересматриваем»](https://github.com/cl4uneck/pig-game-base/blob/e55d86993d14e46b3a3d4298b2a75fcdd5cac0f9/decisions/adr/ADR-001-engine.md#когда-пересматриваем) | >1 вмешательства/неделю, медиана цикла >30 с или своп, >25% ложных «готово»; рост успешных приёмочных прогонов |

Устаревшие упоминания `tools/merge`, классов K0–K4, другого вендора и
`agent-review` в плане не восстанавливают эти правила. Рабочие правила берутся
из `AGENTS.md` на `main`: для фикстуры достаточно события слияния и SHA ревью.
Это входные данные и предлагаемые соглашения для A8, не новая политика.

## Правила счёта этого примера

Неделя — полуинтервал `[2026-12-07T00:00:00Z, 2026-12-14T00:00:00Z)`.
Все события в ISO-8601 UTC. Единица длительности — минута, кроме цикла движка
(секунды). В когорту входят четыре PR с первым коммитом внутри недели.

- Работа: первый коммит → открытие PR; это календарный интервал, не агенто-часы.
- Проверки: push → завершение обязательного набора на **том же SHA**;
  для повторов показываем каждый интервал и их сумму. Реальное покрытие набора
  обязательно проверяется до агрегации; `success` означает весь обязательный набор.
- Ревью: последний push головы → подходящее ревью на этой голове.
- Слияние: подходящее ревью → merge; проверка `main`: merge → первый полный
  зелёный набор на **точном merge SHA**, а не на голове PR или следующем `main`.
- Lead time: первый коммит → этот зелёный набор `main`. Красный результат и
  отсутствие результата дают `null`, даже если PR уже слит. Их нельзя исключать
  из отчёта без отдельного количества незавершённых результатов.
- Интервалы проверок и ревью пересекаются: складывать все пять частей для
  получения lead time нельзя. Работа после открытия PR видна в lead time,
  но не в определении первой части из п. 0.2.
- `null` — нет наблюдения/ещё не завершено; `N/A` — неприменимо. `0` — измеренный
  нулевой интервал. В C review и проверки заканчиваются одновременно; ожидание
  слияния всё равно 10 минут. В D review и merge совпадают: ожидание слияния 0.

## Вход: события PR и проверок

JSON самодостаточен. `checks` — последовательные завершённые попытки PR;
`main_runs` — все наблюдаемые завершённые наборы после merge. Отсутствие запуска
не представлено фиктивным успехом. В B контракт слит в 11:00, затем один rebase
и один перезапуск проверок на новой голове; первый коммит задачи не сбрасывается.

```json
{
  "week": ["2026-12-07T00:00:00Z", "2026-12-14T00:00:00Z"],
  "prs": [
    {
      "id": "A-normal", "first": "2026-12-07T09:00:00Z",
      "opened": "2026-12-07T09:30:00Z",
      "checks": [
        {"sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "push": "2026-12-07T09:30:00Z", "end": "2026-12-07T09:50:00Z", "result": "success"}
      ],
      "review": {"sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "at": "2026-12-07T10:10:00Z"},
      "merge": {"sha": "1111111111111111111111111111111111111111", "at": "2026-12-07T10:20:00Z"},
      "main_runs": [
        {"sha": "1111111111111111111111111111111111111111", "end": "2026-12-07T10:30:00Z", "result": "success"}
      ],
      "contract": null, "rebases": 0, "reruns": 0
    },
    {
      "id": "B-contract-retry", "first": "2026-12-08T09:00:00Z",
      "opened": "2026-12-08T10:00:00Z",
      "checks": [
        {"sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "push": "2026-12-08T10:00:00Z", "end": "2026-12-08T10:20:00Z", "result": "success"},
        {"sha": "cccccccccccccccccccccccccccccccccccccccc", "push": "2026-12-08T12:00:00Z", "end": "2026-12-08T12:30:00Z", "result": "success"}
      ],
      "review": {"sha": "cccccccccccccccccccccccccccccccccccccccc", "at": "2026-12-08T13:00:00Z"},
      "merge": {"sha": "2222222222222222222222222222222222222222", "at": "2026-12-08T13:20:00Z"},
      "main_runs": [
        {"sha": "2222222222222222222222222222222222222222", "end": "2026-12-08T13:30:00Z", "result": "success"}
      ],
      "contract": {"sha": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee", "at": "2026-12-08T11:00:00Z"},
      "rebases": 1, "reruns": 1
    },
    {
      "id": "C-red-main", "first": "2026-12-09T09:00:00Z",
      "opened": "2026-12-09T09:30:00Z",
      "checks": [
        {"sha": "dddddddddddddddddddddddddddddddddddddddd", "push": "2026-12-09T09:30:00Z", "end": "2026-12-09T10:00:00Z", "result": "success"}
      ],
      "review": {"sha": "dddddddddddddddddddddddddddddddddddddddd", "at": "2026-12-09T10:00:00Z"},
      "merge": {"sha": "3333333333333333333333333333333333333333", "at": "2026-12-09T10:10:00Z"},
      "main_runs": [
        {"sha": "3333333333333333333333333333333333333333", "end": "2026-12-09T10:20:00Z", "result": "failure"}
      ],
      "contract": null, "rebases": 0, "reruns": 0
    },
    {
      "id": "D-missing-main", "first": "2026-12-10T09:00:00Z",
      "opened": "2026-12-10T09:30:00Z",
      "checks": [
        {"sha": "ffffffffffffffffffffffffffffffffffffffff", "push": "2026-12-10T09:30:00Z", "end": "2026-12-10T10:00:00Z", "result": "success"}
      ],
      "review": {"sha": "ffffffffffffffffffffffffffffffffffffffff", "at": "2026-12-10T10:00:00Z"},
      "merge": {"sha": "4444444444444444444444444444444444444444", "at": "2026-12-10T10:00:00Z"},
      "main_runs": [
        {"sha": "ffffffffffffffffffffffffffffffffffffffff", "end": "2026-12-10T10:10:00Z", "result": "success"},
        {"sha": "5555555555555555555555555555555555555555", "end": "2026-12-10T10:20:00Z", "result": "success"}
      ],
      "contract": null, "rebases": 0, "reruns": 0
    }
  ],
  "interventions": [
    {"id": "I1", "at": "2026-12-07T08:00:00Z", "kind": "login", "clicks": 3},
    {"id": "I2", "at": "2026-12-09T08:00:00Z", "kind": "modal", "clicks": 1}
  ],
  "acceptance": [
    {"task": "A-normal", "sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "ready": "2026-12-07T09:50:00Z", "first_run": "2026-12-07T10:00:00Z", "result": "pass"},
    {"task": "B-contract-retry", "sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "ready": "2026-12-08T10:20:00Z", "first_run": "2026-12-08T11:10:00Z", "result": "fail", "reason": "contract changed"},
    {"task": "C-red-main", "sha": "dddddddddddddddddddddddddddddddddddddddd", "ready": "2026-12-09T10:00:00Z", "first_run": "2026-12-09T10:00:00Z", "result": "pass"},
    {"task": "D-missing-main", "sha": "ffffffffffffffffffffffffffffffffffffffff", "ready": "2026-12-10T10:00:00Z", "first_run": "2026-12-10T10:00:00Z", "result": "pass"}
  ],
  "defects": [
    {"id": "E1", "at": "2026-12-07T09:15:00Z", "detected": "gate", "sha": "6666666666666666666666666666666666666666"},
    {"id": "E2", "at": "2026-12-08T11:45:00Z", "detected": "gate", "sha": "7777777777777777777777777777777777777777"},
    {"id": "E3", "at": "2026-12-09T09:15:00Z", "detected": "gate", "sha": "8888888888888888888888888888888888888888"},
    {"id": "E4", "at": "2026-12-10T11:00:00Z", "detected": "manual_after_green", "sha": "ffffffffffffffffffffffffffffffffffffffff"}
  ],
  "cycle_samples": [
    {"at": "2026-12-07T12:00:00Z", "seconds": 10},
    {"at": "2026-12-08T12:00:00Z", "seconds": 20},
    {"at": "2026-12-09T12:00:00Z", "seconds": 30},
    {"at": "2026-12-10T12:00:00Z", "seconds": 40}
  ],
  "swap_with_two_editors": false
}
```

## Ручной расчёт: ожидаемые ответы

| PR | Работа | Проверки (по попыткам; сумма) | Ревью | Слияние | Проверка main до зелёного | Lead time | Состояние |
| --- | ---: | --- | ---: | ---: | --- | --- | --- |
| A | 30 | 20; 20 | 40 | 10 | 10 | 90 | принят |
| B | 60 | 20 + 30; 50 | 60 | 20 | 10 | 270 | принят после контракта |
| C | 30 | 30; 30 | 30 | 10 | null | null | красный merge SHA |
| D | 30 | 30; 30 | 30 | 0 | null | null | нет результата merge SHA |

Например, A: `10:30 − 09:00 = 90`; B: `13:30 − 09:00 = 270`.
C: `10:20 − 10:10 = 10` — время до **красного** результата, не до принятия.
D: зелёные голова PR и следующий `main` не доказывают принятие merge SHA.
Для A/C/D время контрактного повтора — `N/A`, число повторов — измеренный `0`.
Для B от контракта до повторного push — 60 минут; это не весь lead time.

Приняты 2/4, незавершены 2/4 (1 красный, 1 без проверок). Медиана lead time
только завершённых: `(90 + 270) / 2 = 180` минут, `n=2`; общий `n=4` показывается
рядом, чтобы не скрыть незавершённые PR. Контрактные перепроверки: `1/4 = 25%`,
один rebase, один перезапуск. Очередь Unity p50/p95 — `null`: времён очереди нет.

### Вмешательства, ложное «готово» и дефекты

Это отдельные входы, их нельзя вывести только из статусов PR:

- Вмешательства: два уникальных эпизода I1/I2, `2 > 1` — недельный сигнал
  ADR-001. Четыре клика — детали эпизодов, не четыре вмешательства. Подсчёт
  по эпизодам — соглашение этой фикстуры; A8 должен сохранить единицу учёта.
- Ложное «готово»: одна задача из четырёх упала на **первом** приёмочном прогоне
  после объявления, `1/4 × 100 = 25%`. Строгое `>25%` не сработало. Повтор B
  после исправления не создаёт вторую задачу в знаменателе. Причина возврата
  «смена контракта» сохраняется, но не удаляет наблюдаемое падение.
- Ошибки мимо проверок: четыре уникальных подтверждённых дефекта; E1–E3 пойманы
  локальным гейтом на предыдущих SHA и устранены до push голов из `checks`;
  эти локальные события не входят в интервалы push → PR checks. E4 найден
  вручную после зелёной головы. Число пропусков `1`, доля `1/4 × 100 = 25%`.
  Знаменатель — обнаруженные дефекты, не все существующие ошибки и не PR.
  Это соглашение для A8: строка 1.12 требует метрику, но не задаёт знаменатель
  или порог. Красный main C сам по себе не считается пропущенным дефектом:
  падение набора может иметь инфраструктурную причину, диагноз в примере неизвестен.
- Цикл компиляции + reload: медиана `(20 + 30)/2 = 25` секунд, `n=4`;
  своп при двух редакторах `false`, сигнал `>30 с или своп` не сработал.
- Первые приёмочные прогоны: `3/4 = 75%`. Устойчивый рост — `null`, есть только
  одна неделя. Сигнал вмешательств за одну неделю не доказывает две недели
  нарушения порогов и не является вердиктом сменить движок.

## Независимый пересчёт Python

Код читает входной JSON, вычисляет интервалы напрямую из UTC-меток и сравнивает
с отдельно записанными выше ответами. Ничего из `tools/metrics` не импортируется.
Дополнительные мутации проверяют чувствительность к неправильному SHA, красному
результату и восстановлению точного зелёного merge SHA.

Из корня worktree выполнить без создания других файлов репозитория:

```sh
python3.12 -B - <<'PY'
from pathlib import Path
import re
text = Path('docs/qa/m1b-lead-time-fixture.md').read_text()
code = re.search(r'```python\n(.*?)\n```', text, re.S).group(1)
exec(compile(code, '<lead-time-fixture>', 'exec'))
PY
```

```python
import copy
import json
import re
from datetime import datetime
from pathlib import Path
from statistics import median

text = Path('docs/qa/m1b-lead-time-fixture.md').read_text()
data = json.loads(re.search(r'```json\n(.*?)\n```', text, re.S).group(1))
def utc(value):
    assert value.endswith('Z')
    return datetime.fromisoformat(value.replace('Z', '+00:00'))
def minutes(start, end):
    result = (utc(end) - utc(start)).total_seconds() / 60
    assert result >= 0
    return result

def accepted_at(pr):
    candidates = [r['end'] for r in pr['main_runs']
                  if r['sha'] == pr['merge']['sha'] and r['result'] == 'success'
                  and utc(r['end']) >= utc(pr['merge']['at'])]
    return min(candidates) if candidates else None

def durations(pr):
    last = pr['checks'][-1]
    assert last['sha'] == pr['review']['sha']
    green = accepted_at(pr)
    return [minutes(pr['first'], pr['opened']),
            sum(minutes(c['push'], c['end']) for c in pr['checks']),
            minutes(last['push'], pr['review']['at']),
            minutes(pr['review']['at'], pr['merge']['at']),
            minutes(pr['merge']['at'], green) if green else None,
            minutes(pr['first'], green) if green else None]

# Validate every timestamp and SHA, including metric evidence, not just intervals.
def validate(value, key=''):
    if isinstance(value, dict):
        for k, v in value.items():
            validate(v, k)
    elif isinstance(value, list):
        for v in value:
            validate(v, key)
    elif key == 'sha':
        assert re.fullmatch('[0-9a-f]{40}', value)
    elif isinstance(value, str) and re.match(r'^2026-', value):
        assert utc(data['week'][0]) <= utc(value) <= utc(data['week'][1])
validate(data)
expected = [[30, 20, 40, 10, 10, 90], [60, 50, 60, 20, 10, 270],
            [30, 30, 30, 10, None, None], [30, 30, 30, 0, None, None]]
actual = [durations(pr) for pr in data['prs']]
assert actual == expected, actual
assert [[minutes(c['push'], c['end']) for c in p['checks']]
        for p in data['prs']] == [[20], [20, 30], [30], [30]]
lead = [row[-1] for row in actual if row[-1] is not None]
assert len(lead) == 2 and median(lead) == 180
assert sum(p['reruns'] > 0 for p in data['prs']) / len(actual) == .25
assert sum(p['rebases'] for p in data['prs']) == 1
assert sum(p['reruns'] for p in data['prs']) == 1
b = data['prs'][1]
assert minutes(b['contract']['at'], b['checks'][-1]['push']) == 60
assert minutes(data['prs'][2]['merge']['at'],
               data['prs'][2]['main_runs'][0]['end']) == 10
assert len({i['id'] for i in data['interventions']}) == 2
assert sum(i['clicks'] for i in data['interventions']) == 4
assert len({a['task'] for a in data['acceptance']}) == 4
for a in data['acceptance']:
    assert utc(a['first_run']) >= utc(a['ready'])
false_ready = sum(a['result'] == 'fail' for a in data['acceptance'])
assert false_ready == 1 and false_ready / len(data['acceptance']) == .25
assert not (false_ready / len(data['acceptance']) > .25)
assert len({d['id'] for d in data['defects']}) == 4
escaped = sum(d['detected'] == 'manual_after_green' for d in data['defects'])
assert escaped == 1 and escaped / len(data['defects']) == .25
assert median(c['seconds'] for c in data['cycle_samples']) == 25
assert data['swap_with_two_editors'] is False

# Negative controls: otherwise valid evidence cannot accept a different SHA.
normal = data['prs'][0]
wrong_sha = copy.deepcopy(normal)
wrong_sha['main_runs'][0]['sha'] = '0' * 40
assert accepted_at(wrong_sha) is None
red = copy.deepcopy(normal)
red['main_runs'][0]['result'] = 'failure'
assert accepted_at(red) is None
restored = copy.deepcopy(red)
restored['main_runs'][0]['result'] = 'success'
assert durations(restored) == expected[0]
print(json.dumps({'durations_minutes': actual, 'accepted': len(lead),
                  'incomplete': 2, 'lead_median_minutes': median(lead),
                  'interventions': 2, 'false_ready_percent': 25,
                  'escaped_defects_percent': 25, 'cycle_median_seconds': 25,
                  'negative_controls': 'pass'}, ensure_ascii=False))
```

Ожидаемый stdout:

```text
{"durations_minutes": [[30.0, 20.0, 40.0, 10.0, 10.0, 90.0], [60.0, 50.0, 60.0, 20.0, 10.0, 270.0], [30.0, 30.0, 30.0, 10.0, null, null], [30.0, 30.0, 30.0, 0.0, null, null]], "accepted": 2, "incomplete": 2, "lead_median_minutes": 180.0, "interventions": 2, "false_ready_percent": 25, "escaped_defects_percent": 25, "cycle_median_seconds": 25, "negative_controls": "pass"}
```

A8 должен воспроизвести эти результаты на своём формате входа. Успех пересчёта
этой фикстуры не означает, что A8, отчёт 1.12 или гейт M1b уже реализованы.
