"""Secret redaction.

Two jobs:

1. Keep credentials out of logs and out of anything sent to a remote model.
2. Keep them out of the approval UI, so a human never sees a token echoed back.

This is a *filter*, not a vault: it reduces accidental exposure, it does not make
storing secrets in plain text safe. A.R.C does not store credentials in the
database at all — they come from environment variables or the config file.
"""

from __future__ import annotations

import re
from typing import Any

from arc.util import redact as _redact_text

_REPLACEMENT = "[redacted]"

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), _REPLACEMENT),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"), _REPLACEMENT),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{16,}\b"), _REPLACEMENT),
    (re.compile(r"\bnvapi-[A-Za-z0-9_\-]{20,}\b"), _REPLACEMENT),
    (re.compile(r"\bnvcf-[A-Za-z0-9_\-]{16,}\b"), _REPLACEMENT),
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"), _REPLACEMENT),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), _REPLACEMENT),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}\b"), _REPLACEMENT),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"), _REPLACEMENT),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), _REPLACEMENT),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b"), _REPLACEMENT),
    (
        re.compile(
            r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|authorization)"
            r"(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
        ),
        r"\1\2" + _REPLACEMENT,
    ),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{10,}"), "Bearer " + _REPLACEMENT),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[card]"),
)

_SECRET_KEY_HINTS = (
    "password", "passwd", "secret", "token", "api_key", "apikey", "authorization",
    "credential", "private_key", "access_key", "session_key", "cookie",
)


def redact_text(text: str) -> str:
    if not text:
        return ""
    out = _redact_text(text)
    for pattern, replacement in _PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def redact_value(key: str, value: Any) -> Any:
    lowered = key.lower().replace("-", "_")
    if any(hint in lowered for hint in _SECRET_KEY_HINTS):
        if isinstance(value, str) and value:
            return _REPLACEMENT
        if isinstance(value, (int, float, bool)):
            return _REPLACEMENT
    if isinstance(value, str):
        return redact_text(value)
    return value


def redact_obj(value: Any, *, depth: int = 0) -> Any:
    """Recursively redact a JSON-ish structure."""
    if depth > 8:
        return value
    if isinstance(value, dict):
        return {key: redact_value(str(key), redact_obj(item, depth=depth + 1)) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_obj(item, depth=depth + 1) for item in value]
    if isinstance(value, tuple):
        return [redact_obj(item, depth=depth + 1) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def looks_secret(value: str) -> bool:
    if not value:
        return False
    return redact_text(value) != value


__all__ = ["redact_text", "redact_obj", "redact_value", "looks_secret"]