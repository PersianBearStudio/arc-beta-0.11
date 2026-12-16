"""Virtual-cursor control surface (Codex-style background computer use).

The pointer is a separate, click-through overlay window that works alongside the real
mouse. Toggling it on/off is a runtime setting; moves and demos are blocking Win32 work
and therefore run off the event loop.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from arc.core.kernel import Kernel
from arc.runtime import run_blocking
from arc.server.deps import get_kernel
from arc.vision import cursor as cursor_mod

router = APIRouter(tags=["cursor"])


class ToggleBody(BaseModel):
    enabled: bool
    color: str | None = None


class PointBody(BaseModel):
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    click: bool = False
    label: str = ""


def _controller() -> cursor_mod.CursorController:
    return cursor_mod.get_cursor_controller()


@router.get("/cursor")
async def cursor_status() -> dict[str, Any]:
    return _controller().status()


@router.post("/cursor/toggle")
async def cursor_toggle(body: ToggleBody, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    if body.color is not None:
        kernel.settings.cursor.color = body.color
    status = await run_blocking(kernel.apply_cursor_mode, body.enabled)
    return status


@router.post("/cursor/demo")
async def cursor_demo(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    controller = _controller()
    if not controller.enabled:
        raise HTTPException(409, "cursor mode is off")
    ok = await run_blocking(controller.demo)
    return {"ok": ok, **controller.status()}


@router.post("/cursor/point")
async def cursor_point(body: PointBody, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    controller = _controller()
    if not controller.enabled:
        raise HTTPException(409, "cursor mode is off")
    moved = await run_blocking(controller.move_to, float(body.x), float(body.y))
    if body.click:
        from arc.vision import uia

        outcome = await run_blocking(uia.click_point, int(body.x), int(body.y))
        return {"moved": moved, "clicked": outcome.ok, "method": outcome.method, **controller.status()}
    return {"moved": moved, **controller.status()}


@router.post("/cursor/wiggle")
async def cursor_wiggle(seconds: float = 0.8) -> dict[str, Any]:
    controller = _controller()
    if controller.enabled:
        controller.wiggle(max(0.1, min(seconds, 5.0)))
    return controller.status()