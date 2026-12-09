# Ревью Pull Request (`pr-reviewer`)

- **PR / ветка / SHA:** `#<N>` / `<branch>` @ `<full-sha>`
- **Майлстоун / контрибьютор:** `M#` / `<handle>`
- **Модель и `effort` ревьюера:** `<provider/model>` (`<medium|high>`) *(мощнейшая модель доступной серии)*
- **Вердикт:** `RETURN FOR REVISION` *(возврат контрибьютору)* | `RECOMMEND MERGE` *(рекомендация владельцу/мейнтейнеру; не является решением о merge)*

## 1. Проверка формальностей
- [ ] PR оформлен на завершённый майлстоун (или согласован владельцем/мейнтейнером как отдельный PR)
- [ ] Параллельные тесты пройдены без `fail-fast` (`tools/parallel_test_runner.py`)
- [ ] `tools/unity_meta_check.py` чист (если затронуты ассеты Unity)
- [ ] По-сессионные логи `logs/sessions/*.json` валидны и без запрещённых ультра-моделей в субагентах разработки
- [ ] В ветке PR нет ручных правок `README.md` и чужих профилей/логов
- [ ] Есть отчёт внутреннего `code-reviewer` (другая модель, 0 открытых `P0`/`P1`)

## 2. Проверка по сути и базе знаний (`pig-game-base`)
- [ ] Соответствует принятым решениям `decisions/` (Р1–Р35) и архитектуре
- [ ] Нет конфликтов несливаемых файлов Unity (`.unity`, `.prefab`, `.asset`) и сетевых регрессий

## 3. Найденные проблемы и рекомендации
- **P0 (блокеры — обязательный возврат):** `<нет или file:line>`
- **P1 (значительные баги — обязательный возврат):** `<нет или file:line>`
- **P2 / рекомендации (не блокируют merge):** `<список>`

## 4. Рекомендация для владельца (`cl4uneck`) / мейнтейнера (`o-e-lytvynskyi`)
- Почему PR возвращён на доработку **или** почему рекомендуется замерджить (и на что обратить внимание при ручной проверке).
- Напоминание: во время merge в `main` запускается `library-supervisor` (`python tools/supervisor_sync.py --check-links`).

## 5. Телеметрия
```text
Telemetry:
- Role: pr-reviewer
- Model: <provider/model>
- Effort: <medium|high>
- ActiveTimeSec: <seconds>
- Tokens: in=<n|n/a>, cached=<n|n/a>, out=<n|n/a>, accuracy=<exact|estimated|n/a>
- Skills: <names or none>
- Tools: <names or none>
```
