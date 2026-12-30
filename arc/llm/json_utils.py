"""Robust JSON extraction from model output.

Models wrap JSON in prose, fences, or trailing commentary often enough that every
structured call needs this. The extractor is deliberately forgiving about *framing*
and deliberately strict about *content*: it never invents values.
"""

from __future__ import annotations

import json
import re
from typing import Any

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)
_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def extract_json_object(text: str) -> dict[str, Any] | None:
    """Return the first JSON object found in ``text``, or ``None``."""
    if not text:
        return None
    for candidate in _candidates(text):
        parsed = _try_load(candidate)
        if isinstance(parsed, dict):
            return parsed
        if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
            return {"items": parsed}
    return None


def extract_json_list(text: str) -> list[Any] | None:
    if not text:
        return None
    for candidate in _candidates(text):
        parsed = _try_load(candidate)
        if isinstance(parsed, list):
            return parsed
    return None


def extract_json_any(text: str) -> Any | None:
    if not text:
        return None
    for candidate in _candidates(text):
        parsed = _try_load(candidate)
        if parsed is not None:
            return parsed
    return None


def _candidates(text: str) -> list[str]:
    out: list[str] = []
    stripped = text.strip()
    out.append(stripped)
    for match in _FENCE_RE.finditer(text):
        out.append(match.group(1).strip())
    # Widest object span first, then progressively from each opening brace.
    match = _OBJECT_RE.search(text)
    if match:
        out.append(match.group(0))
    for index, character in enumerate(text):
        if character == "{":
            out.append(text[index:])
    seen: set[str] = set()
    unique: list[str] = []
    for candidate in out:
        if candidate and candidate not in seen:
            seen.add(candidate)
            unique.append(candidate)
    return unique


def _try_load(candidate: str) -> Any | None:
    for attempt in (candidate, _trim_to_balanced(candidate), _repair(candidate)):
        if attempt is None:
            continue
        try:
            return json.loads(attempt)
        except (json.JSONDecodeError, TypeError):
            continue
    return None


def _trim_to_balanced(text: str) -> str | None:
    """Cut text down to the last character that balances the opening brace."""
    depth = 0
    in_string = False
    escape = False
    start = text.find("{")
    if start < 0:
        start = text.find("[")
    if start < 0:
        return None
    for index in range(start, len(text)):
        character = text[index]
        if in_string:
            if escape:
                escape = False
            elif character == "\\":
                escape = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character in "{[":
            depth += 1
        elif character in "}]":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def _escape_control_chars(text: str) -> str:
    """Escape raw control characters that sit inside JSON string values.

    Models sometimes write a real newline or tab inside a string instead of
    ``\\n`` / ``\\t``. ``json.loads`` rejects that as an invalid control character,
    so an otherwise complete object was thrown away (and the caller retried the
    same request three times). Escaping them keeps the content intact.
    """
    escapes = {"\n": "\\n", "\r": "\\r", "\t": "\\t", "\b": "\\b", "\f": "\\f"}
    out: list[str] = []
    in_string = False
    escape = False
    for ch in text:
        if in_string:
            if escape:
                escape = False
                out.append(ch)
                continue
            if ch == "\\":
                escape = True
                out.append(ch)
                continue
            if ch == '"':
                in_string = False
                out.append(ch)
                continue
            if ord(ch) < 0x20:
                out.append(escapes.get(ch, f"\\u{ord(ch):04x}"))
                continue
            out.append(ch)
            continue
        if ch == '"':
            in_string = True
        out.append(ch)
    return "".join(out)


def _repair(text: str) -> str | None:
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = candidate.strip("`")
        if candidate[:4].lower() == "json":
            candidate = candidate[4:]
    candidate = candidate.strip()
    candidate = _escape_control_chars(candidate)
    candidate = re.sub(r",\s*([}\]])", r"\1", candidate)
    candidate = candidate.replace("\u201c", '"').replace("\u201d", '"')
    candidate = candidate.replace("\u2018", "'").replace("\u2019", "'")
    opens_curly = candidate.count("{") - candidate.count("}")
    opens_square = candidate.count("[") - candidate.count("]")
    if opens_curly > 0:
        candidate += "}" * opens_curly
    if opens_square > 0:
        candidate += "]" * opens_square
    if not candidate.startswith(("{", "[")):
        start = min(
            (index for index in (candidate.find("{"), candidate.find("[")) if index >= 0),
            default=-1,
        )
        if start < 0:
            return None
        candidate = candidate[start:]
    return candidate


def coerce_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def coerce_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            parsed = extract_json_list(text)
            if parsed is not None:
                return parsed
        return [item.strip() for item in re.split(r"[,\n;]", text) if item.strip()]
    return [value]


def coerce_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def coerce_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def coerce_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if isinstance(value, (int, float)):
        return bool(value)
    return default


__all__ = [
    "extract_json_object",
    "extract_json_list",
    "extract_json_any",
    "coerce_str",
    "coerce_list",
    "coerce_float",
    "coerce_int",
    "coerce_bool",
]