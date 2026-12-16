"""Shared FastAPI dependencies and process-wide services."""

from __future__ import annotations

from typing import Any

from fastapi import Request

from arc.config import get_settings
from arc.core.kernel import Kernel
from arc.logging_setup import get_logger

log = get_logger(__name__)


def get_kernel(request: Request) -> Kernel:
    kernel = getattr(request.app.state, "kernel", None)
    if kernel is None:
        raise RuntimeError("the kernel is not initialised")
    return kernel


def get_voice(request: Request) -> Any:
    return getattr(request.app.state, "voice", None)


def get_turns(request: Request) -> dict[str, Any]:
    turns = getattr(request.app.state, "turns", None)
    if turns is None:
        turns = {}
        request.app.state.turns = turns
    return turns


__all__ = ["get_kernel", "get_voice", "get_turns", "get_settings"]