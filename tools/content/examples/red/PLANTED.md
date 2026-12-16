# Заложенные дефекты (красный прогон lint_content.py)

| Файл | Дефект | Ожидаемый код |
|---|---|---|
| fat.trait.json | polarity `evil`; неизвестный стат `charisma`; тег `tag.passage.wide_door` не определён; ключи строк не в CSV | schema, ref_missing, loc_missing |
| runt_again.trait.json | id `trait.runt` повторяется; отрицательная черта с scoreMult 0.9 < 1 | duplicate_id, schema |
| inspection.event.json | условие `run.players >= 6` (больше 4); случайное событие с весом 0; show_caption без textKey; ссылки на несуществующие черты `trait.lazy`, `trait.ghost`; ключ строки не в CSV | schema, ref_missing, loc_missing |
| broken_corridor.module.json | проход в несуществующий сокет; клетка вне площади; rotY 45; проп `prop.tractor` | semantic, schema, ref_missing |
| truncated.event.json | обрезанный JSON | json_parse |
| notes.json | у файла нет вида в имени | no_schema |
