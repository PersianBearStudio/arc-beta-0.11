"""Mission and report endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from arc.core.kernel import Kernel
from arc.server.deps import get_kernel
from arc.types import MissionStatus

router = APIRouter(tags=["missions"])


@router.get("/missions")
async def list_missions(
    limit: int = 50,
    status: str | None = None,
    session_id: str | None = None,
    include_terminal: bool = True,
    kernel: Kernel = Depends(get_kernel),
) -> dict[str, Any]:
    missions = kernel.memory.store.list_missions(
        limit=max(1, min(limit, 200)),
        status=status,
        session_id=session_id,
        include_terminal=include_terminal,
    )
    return {"missions": [mission.to_dict() for mission in missions]}


@router.get("/missions/active")
async def active_missions(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    missions = kernel.memory.store.unfinished_missions(limit=50)
    return {
        "missions": [
            {
                **mission.to_dict(),
                "progress": kernel.memory.store.task_progress(mission.id),
                "cancellable": mission.id in kernel._cancel_events,
            }
            for mission in missions
        ]
    }


@router.get("/missions/{mission_id}")
async def get_mission(mission_id: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    report = kernel.memory.store.mission_report(mission_id)
    if report is None:
        raise HTTPException(404, "mission not found")
    report["cancellable"] = mission_id in kernel._cancel_events
    return report


@router.post("/missions/{mission_id}/cancel")
async def cancel_mission(mission_id: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    mission = kernel.memory.store.get_mission(mission_id)
    if mission is None:
        raise HTTPException(404, "mission not found")
    cancelled_task = kernel.cancel(mission_id)
    cancelled_approvals = await kernel.approvals.cancel_mission(mission_id)
    if mission.status_enum in {MissionStatus.RUNNING, MissionStatus.PLANNING, MissionStatus.VERIFYING}:
        kernel.memory.store.set_mission_status(mission_id, MissionStatus.CANCELLED, error="cancelled by user")
    return {
        "ok": True,
        "mission_id": mission_id,
        "interrupted": cancelled_task,
        "approvals_cancelled": cancelled_approvals,
    }


@router.post("/missions/{mission_id}/resume")
async def resume_mission(
    mission_id: str, wait: bool = False, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    mission = kernel.memory.store.get_mission(mission_id)
    if mission is None:
        raise HTTPException(404, "mission not found")
    if mission.status_enum.is_terminal:
        raise HTTPException(409, f"mission is already {mission.status}")
    if not wait:
        import asyncio

        asyncio.create_task(kernel.resume(mission_id))
        return {"accepted": True, "mission_id": mission_id, "note": "resumed; updates stream over /ws"}
    outcome = await kernel.resume(mission_id)
    if outcome is None:
        raise HTTPException(409, "nothing to resume")
    return outcome.to_dict()


@router.delete("/missions/{mission_id}")
async def delete_mission(mission_id: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    kernel.memory.store.delete_mission(mission_id)
    return {"deleted": True, "mission_id": mission_id}


# ---------------------------------------------------------------------------
# reports
# ---------------------------------------------------------------------------


@router.get("/reports/overview")
async def overview(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    store = kernel.memory.store
    return {
        "memory": store.overview(),
        "tools": kernel.registry.stats(),
        "experiences": store.experience_stats(),
        "improvements": await _improvements(kernel),
        "models": kernel.llm.stats(),
    }


async def _improvements(kernel: Kernel) -> list[dict[str, Any]]:
    from arc.learning import improvement_suggestions
    from arc.runtime import run_blocking

    try:
        return await run_blocking(improvement_suggestions, kernel.memory.store)
    except Exception:  # noqa: BLE001
        return []


@router.get("/reports/errors")
async def error_report(
    limit: int = 50, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    store = kernel.memory.store
    return {
        "recurring": [pattern.to_dict() for pattern in store.recurring_errors(limit=limit)],
        "recent_failures": [
            record.to_dict() for record in store.tool_history(limit=limit, only_failures=True)
        ],
    }


@router.get("/reports/experience")
async def experience_report(
    limit: int = 50, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    store = kernel.memory.store
    return {
        "stats": store.experience_stats(),
        "successful": [item.to_dict() for item in store.successful_experiences(limit=limit)],
    }