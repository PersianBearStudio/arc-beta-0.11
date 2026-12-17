"""A compact JSON-Schema subset validator.

Why not ``jsonschema``: the tool layer only needs object/array/scalar typing, enum,
bounds and required fields. Implementing it keeps startup fast and makes validation
errors phrased for a *model* ("arguments.path must be a string"), which materially
improves self-repair on the next turn.

Supported keywords: type, properties, required, additionalProperties, enum,
items, minimum, maximum, minItems, maxItems, minLength, maxLength, pattern.
"""

from __future__ import annotations

import re
from typing import Any

_TYPE_MAP = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
    "object": dict,
    "null": type(None),
}


def validate(instance: Any, schema: dict[str, Any], *, path: str = "arguments") -> list[str]:
    """Return a list of human-readable problems (empty means valid)."""
    problems: list[str] = []
    _validate(instance, schema, path, problems)
    return problems


def _validate(value: Any, schema: dict[str, Any], path: str, problems: list[str]) -> None:
    if not isinstance(schema, dict):
        return

    expected = schema.get("type")
    if expected is not None:
        types = expected if isinstance(expected, list) else [expected]
        if not any(_matches_type(value, item) for item in types):
            problems.append(f"{path} should be {' or '.join(types)} (got {_type_name(value)})")
            return

    enum = schema.get("enum")
    if isinstance(enum, list) and value not in enum:
        problems.append(f"{path} must be one of {enum} (got {value!r})")

    if isinstance(value, str):
        min_length = schema.get("minLength")
        if isinstance(min_length, int) and len(value) < min_length:
            problems.append(f"{path} is too short (min {min_length})")
        max_length = schema.get("maxLength")
        if isinstance(max_length, int) and len(value) > max_length:
            problems.append(f"{path} is too long (max {max_length})")
        pattern = schema.get("pattern")
        if isinstance(pattern, str):
            try:
                if not re.search(pattern, value):
                    problems.append(f"{path} does not match the required pattern")
            except re.error:
                pass

    if isinstance(value, bool):
        return

    if isinstance(value, (int, float)):
        minimum = schema.get("minimum")
        if isinstance(minimum, (int, float)) and value < minimum:
            problems.append(f"{path} must be >= {minimum}")
        maximum = schema.get("maximum")
        if isinstance(maximum, (int, float)) and value > maximum:
            problems.append(f"{path} must be <= {maximum}")

    if isinstance(value, list):
        min_items = schema.get("minItems")
        if isinstance(min_items, int) and len(value) < min_items:
            problems.append(f"{path} needs at least {min_items} item(s)")
        max_items = schema.get("maxItems")
        if isinstance(max_items, int) and len(value) > max_items:
            problems.append(f"{path} allows at most {max_items} item(s)")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                _validate(item, item_schema, f"{path}[{index}]", problems)

    if isinstance(value, dict):
        required = schema.get("required")
        if isinstance(required, list):
            for key in required:
                if key not in value:
                    problems.append(f"{path}.{key} is required")
        properties = schema.get("properties")
        if isinstance(properties, dict):
            for key, subschema in properties.items():
                if key in value:
                    _validate(value[key], subschema, f"{path}.{key}", problems)
            if schema.get("additionalProperties") is False:
                for key in value:
                    if key not in properties:
                        problems.append(
                            f"{path}.{key} is not a recognised argument "
                            f"(allowed: {', '.join(sorted(properties))})"
                        )


def _matches_type(value: Any, expected: str) -> bool:
    # A {{N.field}} citation is resolved later to the right type; do not reject it now.
    if isinstance(value, str) and "{{" in value and "}}" in value:
        return True
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    python_type = _TYPE_MAP.get(expected)
    if python_type is None:
        return True
    if expected == "boolean":
        return isinstance(value, bool)
    if python_type is str:
        return isinstance(value, str)
    return isinstance(value, python_type)


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def coerce_scalars(value: Any, schema: dict[str, Any]) -> Any:
    """Best-effort coercion of strings that should be numbers/booleans.

    Models routinely emit ``{"count": "5"}``. Rejecting that would waste a turn for
    no safety benefit, so we coerce *only* when the schema is explicit.
    """
    if not isinstance(schema, dict):
        return value
    expected = schema.get("type")
    if expected == "integer" and isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    if expected == "number" and isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return value
    if expected == "boolean" and isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "1"}:
            return True
        if lowered in {"false", "no", "0"}:
            return False
        return value
    if expected == "array" and not isinstance(value, list) and value is not None:
        return [value]
    if expected == "object" and isinstance(value, dict):
        properties = schema.get("properties") or {}
        return {
            key: coerce_scalars(item, properties.get(key, {})) if key in properties else item
            for key, item in value.items()
        }
    return value


__all__ = ["validate", "coerce_scalars"]