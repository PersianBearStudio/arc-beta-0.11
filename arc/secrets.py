"""Secret storage.

A single place that answers "what is the API key?" without ever leaking it.

Resolution order for reads:

1. **environment variable** — wins, so CI and one-off runs need no files
2. **Windows DPAPI vault** — per-user encryption via ``CryptProtectData``; the
   ciphertext is useless to another Windows account and to anyone who copies the file
3. **project ``.env``** — convenient, git-ignored, plain text; used only if present

Writes go to the DPAPI vault by default. ``.env`` is only written when explicitly
requested, because a plain-text file is the least safe of the three.

Nothing in this module logs values. :meth:`SecretStore.describe` returns names and
provenance, never contents, and that is what the API and UI consume.
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arc.logging_setup import get_logger
from arc.util import atomic_write_text

log = get_logger(__name__)

IS_WINDOWS = sys.platform == "win32"

#: Conventional names A.R.C looks for, in priority order, per logical secret.
CANONICAL_ALIASES: dict[str, tuple[str, ...]] = {
    "nvidia": ("NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY", "ARC_NVIDIA_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "google": ("GOOGLE_API_KEY", "GEMINI_API_KEY"),
    "openrouter": ("OPENROUTER_API_KEY",),
    "huggingface": ("HF_TOKEN", "HUGGINGFACE_API_KEY"),
    "github": ("GITHUB_TOKEN", "GH_TOKEN"),
}


# ---------------------------------------------------------------------------
# Windows DPAPI
# ---------------------------------------------------------------------------


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_ulong),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _to_blob(data: bytes) -> _DataBlob:
    buffer = ctypes.create_string_buffer(data, len(data))
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))


def _from_blob(blob: _DataBlob) -> bytes:
    try:
        return ctypes.string_at(blob.pbData, blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob.pbData)  # type: ignore[attr-defined]


def protect(data: bytes, *, description: str = "ARC secret") -> bytes:
    """Encrypt for the current Windows user. Raises on failure."""
    if not IS_WINDOWS:
        raise OSError("DPAPI is only available on Windows")
    in_blob = _to_blob(data)
    out_blob = _DataBlob()
    ok = ctypes.windll.crypt32.CryptProtectData(  # type: ignore[attr-defined]
        ctypes.byref(in_blob),
        description,
        None,
        None,
        None,
        0x1,  # CRYPTPROTECT_UI_FORBIDDEN
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"CryptProtectData failed (error {ctypes.GetLastError()})")
    return _from_blob(out_blob)


def unprotect(data: bytes) -> bytes:
    if not IS_WINDOWS:
        raise OSError("DPAPI is only available on Windows")
    in_blob = _to_blob(data)
    out_blob = _DataBlob()
    ok = ctypes.windll.crypt32.CryptUnprotectData(  # type: ignore[attr-defined]
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0x1,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"CryptUnprotectData failed (error {ctypes.GetLastError()})")
    return _from_blob(out_blob)


# ---------------------------------------------------------------------------
# storage
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class SecretRecord:
    name: str
    present: bool
    source: str  # env | dpapi | dotenv | none
    length: int = 0

    def to_dict(self) -> dict[str, Any]:
        # Deliberately no value, no prefix, no suffix: nothing that narrows a guess.
        return {
            "name": self.name,
            "present": self.present,
            "source": self.source,
            "length": self.length,
        }


class DpapiVault:
    """Per-user encrypted JSON blob."""

    name = "dpapi"

    def __init__(self, path: Path | None = None) -> None:
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        self.path = path or (base / "ARC" / "secrets.dat")
        self._cache: dict[str, str] | None = None

    @property
    def available(self) -> bool:
        return IS_WINDOWS

    def _load(self) -> dict[str, str]:
        if self._cache is not None:
            return self._cache
        if not self.path.exists():
            self._cache = {}
            return self._cache
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("secret vault is unreadable (%s); treating it as empty", exc)
            self._cache = {}
            return self._cache
        values: dict[str, str] = {}
        for name, encoded in (raw.get("secrets") or {}).items():
            try:
                values[name] = unprotect(base64.b64decode(encoded)).decode("utf-8")
            except Exception as exc:  # noqa: BLE001 - a stale entry must not break the rest
                log.warning("could not decrypt secret %r: %s", name, exc)
        self._cache = values
        return values

    def _save(self, values: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "secrets": {
                name: base64.b64encode(protect(value.encode("utf-8"), description=f"ARC:{name}")).decode("ascii")
                for name, value in values.items()
            },
        }
        atomic_write_text(self.path, json.dumps(payload, ensure_ascii=False, indent=2))
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        self._cache = dict(values)

    def get(self, name: str) -> str | None:
        return self._load().get(name)

    def set(self, name: str, value: str) -> None:
        values = dict(self._load())
        values[name] = value
        self._save(values)

    def delete(self, name: str) -> None:
        values = dict(self._load())
        if name in values:
            values.pop(name)
            self._save(values)

    def names(self) -> list[str]:
        return sorted(self._load())


class DotEnvFile:
    """Read/write a project ``.env`` without disturbing unrelated lines."""

    name = "dotenv"

    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict[str, str]:
        values: dict[str, str] = {}
        if not self.path.exists():
            return values
        try:
            for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                key, _, raw = stripped.partition("=")
                values[key.strip()] = raw.strip().strip('"').strip("'")
        except OSError:
            pass
        return values

    def get(self, name: str) -> str | None:
        return self._read().get(name)

    def set(self, name: str, value: str) -> None:
        lines: list[str] = []
        replaced = False
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.strip().startswith(f"{name}=") or line.strip().startswith(f"{name} ="):
                    lines.append(f"{name}={value}")
                    replaced = True
                else:
                    lines.append(line)
        if not replaced:
            lines.append(f"{name}={value}")
        atomic_write_text(self.path, "\n".join(lines).rstrip() + "\n")
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def delete(self, name: str) -> None:
        if not self.path.exists():
            return
        kept = [
            line
            for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines()
            if not (line.strip().startswith(f"{name}=") or line.strip().startswith(f"{name} ="))
        ]
        atomic_write_text(self.path, "\n".join(kept).rstrip() + "\n")


class SecretStore:
    """Facade over env, DPAPI and .env."""

    def __init__(self, *, env_file: Path | None = None, vault: DpapiVault | None = None) -> None:
        project_root = Path(__file__).resolve().parent.parent
        self.dotenv = DotEnvFile(env_file or project_root / ".env")
        self.vault = vault or DpapiVault()

    # -- reads ---------------------------------------------------------

    def candidates(self, name: str) -> tuple[str, ...]:
        return CANONICAL_ALIASES.get(name.lower(), (name,))

    def get(self, name: str) -> str | None:
        """Resolve a secret by canonical name or literal variable name."""
        for alias in self.candidates(name):
            value = os.environ.get(alias)
            if value and value.strip():
                return value.strip()
        for alias in self.candidates(name):
            if self.vault.available:
                try:
                    value = self.vault.get(alias)
                except Exception:  # noqa: BLE001
                    value = None
                if value:
                    return value
        for alias in self.candidates(name):
            value = self.dotenv.get(alias)
            if value:
                return value
        return None

    def source_of(self, name: str) -> str:
        for alias in self.candidates(name):
            if os.environ.get(alias):
                return "env"
        if self.vault.available:
            for alias in self.candidates(name):
                try:
                    if self.vault.get(alias):
                        return "dpapi"
                except Exception:  # noqa: BLE001
                    pass
        for alias in self.candidates(name):
            if self.dotenv.get(alias):
                return "dotenv"
        return "none"

    # -- writes --------------------------------------------------------

    def set(self, name: str, value: str, *, target: str = "vault") -> str:
        """Store a secret. Returns where it went.

        ``target`` is ``vault`` (DPAPI, default), ``dotenv``, or ``env``
        (process-only, lost when the process exits).
        """
        value = value.strip()
        if not value:
            raise ValueError("refusing to store an empty secret")
        key = self.candidates(name)[0]
        if target == "dotenv":
            self.dotenv.set(key, value)
            return "dotenv"
        if target == "env":
            os.environ[key] = value
            return "env"
        if not self.vault.available:
            # Non-Windows: fall back to .env rather than pretending to encrypt.
            self.dotenv.set(key, value)
            return "dotenv"
        self.vault.set(key, value)
        return "dpapi"

    def delete(self, name: str) -> list[str]:
        removed: list[str] = []
        for alias in self.candidates(name):
            if os.environ.pop(alias, None) is not None:
                removed.append(f"env:{alias}")
            if self.vault.available:
                try:
                    if self.vault.get(alias):
                        self.vault.delete(alias)
                        removed.append(f"dpapi:{alias}")
                except Exception:  # noqa: BLE001
                    pass
            if self.dotenv.get(alias):
                self.dotenv.delete(alias)
                removed.append(f"dotenv:{alias}")
        return removed

    # -- introspection -------------------------------------------------

    def describe(self) -> dict[str, Any]:
        """Names, presence and provenance. Never values."""
        known = sorted(
            set(CANONICAL_ALIASES)
            | {alias for aliases in CANONICAL_ALIASES.values() for alias in aliases}
        )
        records: list[SecretRecord] = []
        for name in known:
            source = self.source_of(name)
            value = self.get(name) if source != "none" else None
            records.append(
                SecretRecord(
                    name=name,
                    present=bool(value),
                    source=source,
                    length=len(value) if value else 0,
                )
            )
        return {
            "vault": {
                "backend": "dpapi" if self.vault.available else "dotenv-fallback",
                "path": str(self.vault.path),
                "available": self.vault.available,
            },
            "env_file": str(self.dotenv.path),
            "secrets": [record.to_dict() for record in records if record.present],
            "known": [record.to_dict() for record in records],
        }

    def backend_summary(self) -> str:
        if self.vault.available:
            return "Windows DPAPI (per-user encryption)"
        return ".env file (DPAPI is unavailable on this platform)"


_store: SecretStore | None = None


def get_secret_store() -> SecretStore:
    global _store
    if _store is None:
        _store = SecretStore()
    return _store


def get_secret(name: str) -> str | None:
    return get_secret_store().get(name)


def set_secret(name: str, value: str, *, target: str = "vault") -> str:
    return get_secret_store().set(name, value, target=target)


def secret_present(name: str) -> bool:
    return bool(get_secret(name))


__all__ = [
    "SecretStore",
    "SecretRecord",
    "DpapiVault",
    "DotEnvFile",
    "get_secret_store",
    "get_secret",
    "set_secret",
    "secret_present",
    "protect",
    "unprotect",
    "CANONICAL_ALIASES",
]