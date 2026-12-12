# Отчёт независимого ревью

- **Задача / PR:** `M#-T#` / `<branch>` @ `<sha>`
- **Автор кода (модель / effort):** `<model>` (`<effort>`)
- **Ревьюер (другая модель / effort):** `<model>` (`<effort>`)
- **Вердикт:** `APPROVED` / `CHANGES REQUESTED`

## 1. Найденные проблемы
- **P0 (блокер / поломка сборки, сети, `.meta`/GUID):** `<нет или список file:line>`
- **P1 (серьёзный баг / нарушение ADR / гонка):** `<нет или список file:line>`
- **P2 (улучшение / читаемость / краевой случай):** `<нет или список file:line>`

## 2. Проверка требований
- [ ] Соответствует решениям `pig-game-base/decisions/` (Р1–Р35)
- [ ] Нет поломанных `.meta` / GUID / несливаемых конфликтов Unity
- [ ] Параллельные тесты прогнаны без `fail-fast`

## 3. Телеметрия
```text
Telemetry:
- Role: code-reviewer
- Model: <provider/model>
- Effort: <low|medium|high|default|n/a>
- ActiveTimeSec: <seconds>
- Tokens: in=<n|n/a>, cached=<n|n/a>, out=<n|n/a>, accuracy=<exact|estimated|n/a>
- Skills: <names or none>
- Tools: <names or none>
```
