"""Stdlib validation for the keywords used by the two ADR-014 schemas."""

import math
import re


def is_number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


TYPES = {"object": dict, "array": list, "string": str}
KEYWORDS = {
    "$schema", "$id", "title", "type", "required", "properties", "additionalProperties",
    "pattern", "enum", "const", "uniqueItems", "items", "allOf", "if", "then",
}


def design_errors(schema, value, path=()):
    """Yield (path, message) pairs using the checked-in schema as the source of rules."""
    unknown = schema.keys() - KEYWORDS
    if unknown:
        raise ValueError(f"Unsupported design schema keywords: {', '.join(sorted(unknown))}")
    kind = schema.get("type")
    if kind and not (is_number(value) if kind == "number" else isinstance(value, TYPES[kind])):
        yield path, f"{value!r} is not of type {kind!r}"
        return
    if "enum" in schema and value not in schema["enum"]:
        yield path, f"{value!r} is not one of {schema['enum']!r}"
    if "const" in schema and value != schema["const"]:
        yield path, f"Expected {schema['const']!r}"
    if "pattern" in schema and isinstance(value, str) and not re.search(schema["pattern"], value):
        yield path, f"{value!r} does not match {schema['pattern']!r}"
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                yield path, f"{key!r} is a required property"
        properties = schema.get("properties", {})
        for key in sorted(value.keys() - properties.keys()):
            if schema.get("additionalProperties") is False:
                yield (*path, key), f"Unexpected property {key!r}"
        for key in sorted(value.keys() & properties.keys()):
            yield from design_errors(properties[key], value[key], (*path, key))
    if isinstance(value, list):
        if schema.get("uniqueItems") and any(item in value[:i] for i, item in enumerate(value)):
            yield path, "Array items must be unique"
        if "items" in schema:
            for i, item in enumerate(value):
                yield from design_errors(schema["items"], item, (*path, i))
    for part in schema.get("allOf", []):
        yield from design_errors(part, value, path)
    if "if" in schema and "then" in schema and next(design_errors(schema["if"], value, path), None) is None:
        yield from design_errors(schema["then"], value, path)
