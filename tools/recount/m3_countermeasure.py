"""Пересчитать условие B9 (контрмера второго забега, R33, ЗР-13).

Пример запуска:

    python3 -B tools/recount/m3_countermeasure.py report.json

Один JSON-объект из Sim.Runner --mode levelgen --b9 --seeds 42 --summary <абсолютный путь>:

* descriptors: [забег 1, забег 2], каждый {runSeed, contentVersion, stageId,
  slots: [{slotId, variationId}], conditions: [{id, params: {slotId}}]};
* memory: {escape_tag, runNumber} - снимок памяти, runNumber == 2;
* validators: {l1, l3_solo, l3_coop} - булевы результаты L1 после подстановки
  и бота L3 на альтернативе в соло и в коопе;
* controlRun: дескриптор контрольного повтора забега 2 без тега (тот же
  формат);
* catalog (необязательно): список известных variationId. Без него допустимые
  вариации берутся из content/data/modules: для размещения с moduleId из этих
  данных проверяется пара moduleId и variationId; неизвестный moduleId полного
  размещения отклоняется. Для неполных фикстур допустима любая известная вариация.

Засчитывается, только если выполнены все условия: дескрипторы различаются
заменой базовой вариации на сваренную из каталога ровно в целевом слоте (slotId из условия
countermeasure.welded_gap_v1 забега 2); L1 и оба прогона L3 зелёные; в
контрольном повторе щель осталась открытой и условий нет. Других условий нет
(ровно одна мера), тег памяти tag.passage.narrow_gap; контрольные слоты равны
слотам забега 1. Пустой conditions
при активном снимке - резерв без меры, не засчитано.

Коды выхода: 0 - все условия выполнены, 1 - не выполнены, 2 - ошибка ввода.
"""

import argparse
import json
from pathlib import Path
import re
import sys


MEASURE_ID = "countermeasure.welded_gap_v1"
ROOT = Path(__file__).resolve().parents[2]
MEASURE_PATH = ROOT / "content" / "data" / "countermeasures" / f"{MEASURE_ID}.json"
MODULES_DIR = ROOT / "content" / "data" / "modules"
TAG_RE = re.compile(r"^tag\.passage\.[a-z0-9_]+$")
IDENTITY = ("runSeed", "contentVersion", "stageId")


def as_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def reject_constant(value):
    raise ValueError(f"invalid JSON number {value}")


def text(value, where):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: expected a non-empty string")
    return value


def mapping(value, where):
    if not isinstance(value, dict):
        raise ValueError(f"{where}: expected an object")
    return value


def load_modules():
    """moduleId -> множество variationId из content/data/modules/*.module.json."""
    modules = {}
    for path in sorted(MODULES_DIR.glob("*.module.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        modules[data["id"]] = frozenset(item["variationId"] for item in data["variations"])
    if not modules:
        raise ValueError(f"no module data in {MODULES_DIR}")
    return modules


def descriptor(value, where, catalog, modules=None):
    value = mapping(value, where)
    result = {}
    for key in IDENTITY:
        item = value.get(key)
        if key == "runSeed" and type(item) is int:
            result[key] = item
        else:
            result[key] = text(item, f"{where}.{key}")
    slots = value.get("slots")
    if not isinstance(slots, list) or not slots:
        raise ValueError(f"{where}.slots: expected a non-empty array")
    result["slots"] = {}
    result["placements"] = {}
    for index, slot in enumerate(slots):
        slot = mapping(slot, f"{where}.slots[{index}]")
        slot_id = text(slot.get("slotId"), f"{where}.slots[{index}].slotId")
        variation = text(slot.get("variationId"), f"{where}.slots[{index}].variationId")
        if slot_id in result["slots"]:
            raise ValueError(f"{where}.slots[{index}]: duplicate slotId {slot_id!r}")
        module = slot.get("moduleId")
        if (modules is not None and "rotation" in slot and module is not None
                and (not isinstance(module, str) or module not in modules)):
            raise ValueError(f"{where}.slots[{index}]: unknown moduleId {module!r}")
        if modules is not None and isinstance(module, str) and module in modules:
            if variation not in modules[module]:
                raise ValueError(f"{where}.slots[{index}]: unknown variationId {variation!r} "
                                 f"for moduleId {module!r}")
        elif variation not in catalog:
            raise ValueError(f"{where}.slots[{index}]: unknown variationId {variation!r}")
        result["slots"][slot_id] = variation
        result["placements"][slot_id] = (slot.get("moduleId"), slot.get("rotation"))
    conditions = value.get("conditions")
    if not isinstance(conditions, list):
        raise ValueError(f"{where}.conditions: expected an array")
    result["conditions"] = []
    for index, cond in enumerate(conditions):
        cond = mapping(cond, f"{where}.conditions[{index}]")
        params = mapping(cond.get("params"), f"{where}.conditions[{index}].params")
        slot_id = text(params.get("slotId"), f"{where}.conditions[{index}].params.slotId")
        if slot_id not in result["slots"]:
            raise ValueError(f"{where}.conditions[{index}]: unknown slotId {slot_id!r}")
        result["conditions"].append((text(cond.get("id"), f"{where}.conditions[{index}].id"), slot_id))
    return result


def recount(data):
    data = mapping(data, "input")
    measure = json.loads(MEASURE_PATH.read_text(encoding="utf-8"))
    base = measure["target"]["variationId"]
    replacement = measure["effect"]["replacementVariationId"]
    required_tag = measure["trigger"]["escape_tag"]
    catalog = {base, replacement, "plain_fence", "gate_latch"}
    modules = None
    if "catalog" not in data:
        modules = load_modules()
        for variations in modules.values():
            catalog = catalog | variations
    else:
        raw = data["catalog"]
        if not isinstance(raw, list) or not raw:
            raise ValueError("catalog: expected a non-empty array")
        catalog = frozenset(text(item, "catalog") for item in raw)
    pair = data.get("descriptors")
    if not isinstance(pair, list) or len(pair) != 2:
        raise ValueError("descriptors: expected exactly two descriptors")
    run1 = descriptor(pair[0], "descriptors[0]", catalog, modules)
    run2 = descriptor(pair[1], "descriptors[1]", catalog, modules)
    control = descriptor(data.get("controlRun"), "controlRun", catalog, modules)
    memory = mapping(data.get("memory"), "memory")
    if not TAG_RE.match(text(memory.get("escape_tag"), "memory.escape_tag")):
        raise ValueError("memory.escape_tag: expected tag.passage.<name>")
    if type(memory.get("runNumber")) is not int or memory["runNumber"] != 2:
        raise ValueError("memory.runNumber: expected 2")
    validators = mapping(data.get("validators"), "validators")
    for key in ("l1", "l3_solo", "l3_coop"):
        if type(validators.get(key)) is not bool:
            raise ValueError(f"validators.{key}: expected a boolean")

    reasons = []
    if memory["escape_tag"] != required_tag:
        reasons.append(f"escape_tag {memory['escape_tag']!r} does not activate {MEASURE_ID} "
                       f"(expected {required_tag!r})")
    if run1["placements"] != run2["placements"] or run1["placements"] != control["placements"]:
        reasons.append("slot modules or rotations differ")
    others = [cid for cid, _ in run2["conditions"] if cid != MEASURE_ID]
    if others:
        reasons.append(f"run 2 has other active conditions {others!r}, exactly one allowed")
    measures = [slot for cid, slot in run2["conditions"] if cid == MEASURE_ID]
    if not measures:
        reasons.append("run 2 has no countermeasure condition (reserve without a measure)")
        target = None
    else:
        if len(measures) != 1:
            reasons.append("run 2 has more than one countermeasure condition")
        target = measures[0]
    if run1["conditions"]:
        reasons.append("run 1 must have no conditions")
    for key in IDENTITY:
        if run1[key] != run2[key]:
            reasons.append(f"descriptors differ in {key}")
    differing = sorted(s for s in set(run1["slots"]) | set(run2["slots"])
                       if run1["slots"].get(s) != run2["slots"].get(s))
    if not differing:
        reasons.append("descriptors do not differ")
    elif target is not None and differing != [target]:
        reasons.append(f"descriptors differ in slots {differing!r}, not only target {target!r}")
    if target is not None:
        module = run2["placements"][target][0]
        if module is not None and module != measure["target"]["moduleId"]:
            reasons.append(f"wrong module in target slot {target!r}")
        if run1["slots"].get(target) != base or run2["slots"][target] != replacement:
            reasons.append(f"target slot {target!r} is not {base}->{replacement}")
        if control["slots"].get(target) != base:
            reasons.append("control run without the tag closed the gap")
    if control["slots"] != run1["slots"]:
        reasons.append("control run slots differ from run 1 (other slots must stay fixed)")
    if control["conditions"]:
        reasons.append("control run must have no conditions")
    for key in IDENTITY:
        if control[key] != run2[key]:
            reasons.append(f"control run differs from run 2 in {key}")
    for key, label in (("l1", "L1 after substitution"), ("l3_solo", "L3 solo"), ("l3_coop", "L3 coop")):
        if not validators[key]:
            reasons.append(f"{label} failed")
    return {"status": "FAIL" if reasons else "PASS", "targetSlot": target,
            "differingSlots": differing, "reasons": reasons}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        with args.report.open(encoding="utf-8") as file:
            data = json.load(file, object_pairs_hook=as_object, parse_constant=reject_constant)
        result = recount(data)
    except (OSError, ValueError, RecursionError) as error:
        print(json.dumps({"status": "ERROR", "reasons": [str(error)]}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
