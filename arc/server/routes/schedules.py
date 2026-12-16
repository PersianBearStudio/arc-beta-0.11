"""Scheduled work and notifications.

This is the surface that makes the agent proactive: what it will do on its own, and
what it wants to tell you about. Everything here is also reachable by the agent
through the ``schedule_*`` and ``notify`` tools.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from arc.core.kernel import Kernel
from arc.schedule import parse_when
from arc.server.deps import get_kernel

router = APIRouter(tags=["schedules"])


class ScheduleCreate(BaseModel):
    prompt: str = Field(min_length=1, max_length=8_000)
    when: str = Field(min_length=1, max_length=200)
    name: str = ""
    cwd: str | None = None


@router.get("/schedules")
async def list_schedules(
    enabled_only: bool = False, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    schedules = kernel.scheduler.list(enabled_only=enabled_only)
    return {
        "schedules": [
            {**schedule.to_dict(), "when": schedule.describe_when()} for schedule in schedules
        ]
    }


@router.post("/schedules")
async def create_schedule(
    payload: ScheduleCreate, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    parsed = parse_when(payload.when)
    if parsed is None:
        raise HTTPException(
            400,
            "could not read that time. Try 'every 30m', 'daily 09:00', 'in 15m' or "
            "'watch C:\\path\\to\\folder'.",
        )
    schedule = kernel.scheduler.create(
        name=payload.name or payload.prompt[:60],
        prompt=payload.prompt,
        kind=parsed.kind,
        spec=parsed.spec,
        cwd=payload.cwd,
    )
    return {**schedule.to_dict(), "when": schedule.describe_when()}


class ScheduleUpdate(BaseModel):
    enabled: bool | None = None
    name: str | None = None


@router.patch("/schedules/{schedule_id}")
async def update_schedule(
    schedule_id: str, payload: ScheduleUpdate, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    if kernel.memory.store.get_schedule(schedule_id) is None:
        raise HTTPException(404, "schedule not found")
    if payload.name:
        kernel.memory.store.update_schedule(schedule_id, name=payload.name)
    if payload.enabled is not None:
        updated = kernel.scheduler.set_enabled(schedule_id, payload.enabled)
        if updated is None:
            raise HTTPException(404, "schedule not found")
        return {**updated.to_dict(), "when": updated.describe_when()}
    schedule = kernel.memory.store.get_schedule(schedule_id)
    assert schedule is not None
    return {**schedule.to_dict(), "when": schedule.describe_when()}


@router.delete("/schedules/{schedule_id}")
async def delete_schedule(schedule_id: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    if not kernel.scheduler.remove(schedule_id):
        raise HTTPException(404, "schedule not found")
    return {"deleted": True, "schedule_id": schedule_id}


@router.post("/schedules/{schedule_id}/run")
async def run_schedule(schedule_id: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    schedule = kernel.memory.store.get_schedule(schedule_id)
    if schedule is None:
        raise HTTPException(404, "schedule not found")
    return await kernel.scheduler.run_now(schedule_id)


# ---------------------------------------------------------------------------
# notifications
# ---------------------------------------------------------------------------


@router.get("/notifications")
async def list_notifications(
    limit: int = 50, unread_only: bool = False, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    store = kernel.memory.store
    notifications = store.list_notifications(
        limit=max(1, min(limit, 200)), unread_only=unread_only
    )
    return {
        "notifications": [item.to_dict() for item in notifications],
        "unread": store.unread_notification_count(),
    }


@router.post("/notifications/read-all")
async def read_all(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    return {"marked": kernel.memory.store.mark_all_notifications_read()}


@router.post("/notifications/{notification_id}/read")
async def mark_read(
    notification_id: str, read: bool = True, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    kernel.memory.store.mark_notification_read(notification_id, read)
    return {"ok": True, "unread": kernel.memory.store.unread_notification_count()}


@router.delete("/notifications/{notification_id}")
async def delete_notification(
    notification_id: str, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    kernel.memory.store.delete_notification(notification_id)
    return {"deleted": True, "notification_id": notification_id}