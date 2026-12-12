# game/ — проект Unity

Здесь будет проект Unity 6.3 LTS (6000.3.30f1, URP), адаптер движка к `sim/`.

Пока папка пуста: без активированной лицензии `unity projects create` возвращает код 4. Лицензию активирует человек.

## Когда лицензия активирована

1. **Человек на этой машине выполняет:**

   ```
   unity auth login
   unity terms accept 6000.3.30f1
   unity license activate --personal --accept-eula
   ```

   Затем даёт T3 Code и терминалу право Screen Recording.
2. **Агент проверяет готовность.** Должно вернуть `true`:

   ```
   unity preflight --format json
   ```

   В ответе смотрим `.data.auth.success`, `.data.license.success` и `.data.license.data.active`.
3. **Агент создаёт проект отдельной задачей с PR** (роадмап, задача 1.6 «привет-PR»). Путь пишем буквально, без переменных:

   ```
   unity projects create game --no-cloud --editor-version 6000.3.30f1 --template com.unity.template.urp-blank --output-dir /Users/<user>/work/180-days --format json
   unity pipeline install --project-path /Users/<user>/work/180-days/game --version 1.0.1 --no-skill
   ```

   Дальше:
   - закрепить пакеты из `architecture-docs/unity/toolchain.md` (раздел «Пакеты»);
   - Force Text, Unix line endings;
   - подключить Sim.Core как исходники через asmdef или как DLL (решение в задаче);
   - `unity recompile --strict`, затем снимок `unity command capture game_view` в PR.

Проверка `unity-meta-pairs` в `tools/check` начинает работать, как только появится `game/Assets`.
