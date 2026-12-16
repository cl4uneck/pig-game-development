"""Shared strict JSON parsing and internal telemetry field schema."""
import json
import math
from decimal import Decimal

STRING = {"type": "string"}


def closed_object(properties):
    return {"type": "object", "properties": properties, "additionalProperties": False}


DIAGNOSTICS = closed_object({
    "displayName": STRING,
    "steamPersona": STRING,
    "hostName": STRING,
    "ipv4": STRING,
    "ipv6": STRING,
    "userPath": STRING,
    "signedUrl": STRING,
    "inviteCode": STRING,
    "exception": closed_object({
        "message": STRING,
        "inner": closed_object({"message": STRING}),
    }),
})
INTERNAL_FIELDS = {
    "diagnostics": DIAGNOSTICS,
    "sessionId": STRING,
    "codeHash": {"type": "string", "pattern": r"^[0-9a-f]{8}\Z"},
}
def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate key")
        obj[key] = value
    return obj


def reject_constant(_text):
    raise ValueError("invalid JSON number")


def exact_float(text):
    """Match the schema validator's float handling without rounding a metric."""
    value = float(text)
    if not math.isfinite(value) or Decimal(text) != Decimal(str(value)):
        raise ValueError("unrepresentable JSON number")
    return value


def loads(text):
    return json.loads(text, object_pairs_hook=unique_object,
                      parse_constant=reject_constant, parse_float=exact_float)
