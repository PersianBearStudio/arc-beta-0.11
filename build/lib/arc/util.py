"""Small shared utilities: ids, hashing, atomic writes, path safety, text shaping.

Kept dependency-free so every subsystem can use them.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
import unicodedata
import uuid
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# identifiers and time
# ---------------------------------------------------------------------------


def new_id(prefix: str = "") -> str:
    """Short, sortable, collision-resistant id."""
    raw = f"{int(time.time() * 1000):011x}{uuid.uuid4().hex[:10]}"
    return f"{prefix}{raw}" if prefix else raw


def utc_now() -> datetime:
    return datetime.now(tz=UTC)


def iso_now() -> str:
    return utc_now().isoformat(timespec="milliseconds")


def to_epoch(value: datetime | float | int | str | None) -> float:
    if value is None:
        return time.time()
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=UTC)
        return dt.timestamp()
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return time.time()


def compact_duration(seconds: float) -> str:
    if seconds < 1:
        return f"{int(seconds * 1000)}ms"
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, secs = divmod(int(seconds), 60)
    if minutes < 60:
        return f"{minutes}m{secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m"


# ---------------------------------------------------------------------------
# hashing and embedding stubs
# ---------------------------------------------------------------------------


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def short_hash(text: str, length: int = 12) -> str:
    return sha256_text(text)[:length]


def stable_fingerprint(*parts: Any) -> str:
    """Order-independent-ish fingerprint of structured parts, for dedupe keys."""
    blob = json.dumps(parts, sort_keys=True, default=str, ensure_ascii=False)
    return short_hash(blob, 16)


def fnv1a(text: str) -> int:
    h = 0x811C9DC5
    for byte in text.encode("utf-8", "replace"):
        h ^= byte
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


# ---------------------------------------------------------------------------
# text
# ---------------------------------------------------------------------------


_WS_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\s\u0600-\u06FF]", re.UNICODE)
_DIGITS_RE = re.compile(r"\d")


def normalize_space(text: str) -> str:
    return _WS_RE.sub(" ", text or "").strip()


def normalize_for_match(text: str) -> str:
    """Casefold, strip diacritics, drop punctuation and digits.

    Persian/Arabic text is normalised for the common codepoint variants so lexical
    memory search matches the way people actually type.
    """
    if not text:
        return ""
    folded = unicodedata.normalize("NFKC", text).casefold()
    folded = (
        folded.replace("\u064a", "\u06cc")  # Arabic yeh -> Persian yeh
        .replace("\u0643", "\u06a9")  # Arabic kaf -> Persian kē
        .replace("\u0629", "\u0647")  # teh marbuta -> heh
        .replace("\u200c", " ")  # ZWNJ -> space
    )
    folded = _PUNCT_RE.sub(" ", folded)
    return normalize_space(folded)


def tokenize(text: str) -> list[str]:
    return [t for t in normalize_for_match(text).split() if len(t) > 1]


def truncate(text: str, limit: int, suffix: str = "…") -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    if limit <= len(suffix):
        return text[:limit]
    return text[: limit - len(suffix)] + suffix


def word_wrap_truncate(text: str, limit: int) -> str:
    text = normalize_space(text)
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return (cut or text[:limit]) + "…"


def looks_like_secret(text: str) -> bool:
    """Cheap heuristic used by redaction to avoid echoing credentials."""
    if not text:
        return False
    patterns = (
        r"sk-[A-Za-z0-9_\-]{16,}",
        r"nvapi-[A-Za-z0-9_\-]{20,}",
        r"ghp_[A-Za-z0-9]{20,}",
        r"github_pat_[A-Za-z0-9_]{20,}",
        r"AIza[0-9A-Za-z_\-]{30,}",
        r"xox[baprs]-[A-Za-z0-9\-]{10,}",
        r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.",
        r"(?i)\b(?:password|passwd|secret|token|api[_-]?key)\b\s*[:=]\s*\S{4,}",
        r"\b(?:\d[ -]?){13,19}\b",
    )
    return any(re.search(p, text) for p in patterns)


def redact(text: str, replacement: str = "[redacted]") -> str:
    if not text:
        return ""
    out = text
    for pattern in (
        r"sk-[A-Za-z0-9_\-]{16,}",
        r"nvapi-[A-Za-z0-9_\-]{20,}",
        r"ghp_[A-Za-z0-9]{20,}",
        r"github_pat_[A-Za-z0-9_]{20,}",
        r"AIza[0-9A-Za-z_\-]{30,}",
        r"xox[baprs]-[A-Za-z0-9\-]{10,}",
        r"(?i)((?:password|passwd|secret|token|api[_-]?key)\s*[:=]\s*)\S+",
    ):
        out = re.sub(pattern, lambda m: (m.group(1) if m.groups() else "") + replacement, out)
    return out


def human_bytes(count: float) -> str:
    step = 1024.0
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(count) < step or unit == "TB":
            return f"{count:.0f} {unit}" if unit == "B" else f"{count:.1f} {unit}"
        count /= step
    return f"{count:.1f} TB"


# ---------------------------------------------------------------------------
# filesystem
# ---------------------------------------------------------------------------


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write via a temp file in the same directory, then replace. Crash-safe."""
    ensure_dir(path.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, payload: Any, indent: int = 2) -> None:
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=indent))


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return default


def iter_files(
    root: Path,
    *,
    pattern: str = "*",
    recursive: bool = True,
    include_hidden: bool = False,
    max_files: int = 20_000,
) -> Iterator[Path]:
    """Bounded directory walk that tolerates permission errors."""
    seen = 0
    if not root.exists():
        return
    candidates = root.rglob(pattern) if recursive else root.glob(pattern)
    for path in candidates:
        if not include_hidden and any(part.startswith(".") for part in path.parts):
            continue
        try:
            if not path.is_file():
                continue
        except OSError:
            continue
        yield path
        seen += 1
        if seen >= max_files:
            return


def is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


# ---------------------------------------------------------------------------
# collections
# ---------------------------------------------------------------------------


def chunked(items: Iterable[Any], size: int) -> Iterator[list[Any]]:
    batch: list[Any] = []
    for item in items:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def dedupe_stable(items: Iterable[Any]) -> list[Any]:
    """Preserve order while removing duplicates (works for unhashable items too)."""
    out: list[Any] = []
    seen: set[str] = set()
    for item in items:
        key = item if isinstance(item, str) else json.dumps(item, sort_keys=True, default=str)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = na = nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / (na**0.5 * nb**0.5)
