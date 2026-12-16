"""A.R.C — Autonomous Reasoning Core.

A local-first autonomous agent kernel for Windows 11.

The public surface of this package is intentionally small: obtain a
:class:`~arc.config.Settings` with :func:`get_settings`, build a
:class:`~arc.core.kernel.Kernel` with :func:`build_kernel`, and drive it.
Everything else is a subsystem you can reach into when you need to.
"""

from __future__ import annotations

__all__ = ["__version__", "get_settings", "build_kernel", "PROJECT_ROOT", "Settings"]

__version__ = "0.11.0b1"

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

from arc.config import Settings, get_settings  # noqa: E402


def build_kernel(*args, **kwargs):  # pragma: no cover - thin lazy import
    """Build the agent kernel. Imported lazily to keep ``arc`` cheap to import."""
    from arc.core.kernel import Kernel

    return Kernel(*args, **kwargs)
