"""Proactivity tools: let the agent schedule its own future work and ping the user.

``schedule_create`` is what turns "remind me to tidy Downloads tomorrow" or "check the
build every hour" into something the kernel does by itself. The permission model is
the same as everywhere else: creating background work is reversible and visible, so it
is MEDIUM; deleting a schedule is MEDIUM; nothing here escalates privilege.
"""

from __future__ import annotations

from typing import Any

from arc.tools.base import (
    Tool,
    ToolContext,
    ToolResult,
    object_schema,
    string_prop,
)
from arc.types import Reversibility, Risk
from arc.util import truncate


class ScheduleCreateTool(Tool):
    name = "schedule_create"
    summary = "Schedule a task for later or on a repeat"
    description = (
        "Arrange for A.R.C to run a prompt by itself. `when` accepts human phrases: "
        "'every 30m', 'every 2h', 'daily 09:00', 'in 15m', or 'watch C:\\path\\to\\folder' "
        "to run whenever that folder changes. The scheduled run behaves like a normal "
        "mission, including approvals."
    )
    parameters = object_schema(
        {
            "prompt": string_prop("The instruction to run when the schedule fires."),
            "when": string_prop("When to run, e.g. 'every 30m', 'daily 09:00', 'in 15m'."),
            "name": string_prop("Short label shown in the scheduler."),
            "cwd": string_prop("Working directory for the scheduled run."),
        },
        required=["prompt", "when"],
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.REVERSIBLE
    tags = ["agent", "schedule"]
    timeout_s = 20

    async def run(
        self,
        ctx: ToolContext,
        prompt: str,
        when: str,
        name: str = "",
        cwd: str = "",
        **_: Any,
    ) -> ToolResult:
        from arc.schedule import parse_when

        if ctx.scheduler is None:
            return ToolResult.failure("the scheduler is not available in this context")
        parsed = parse_when(when)
        if parsed is None:
            return ToolResult.failure(
                f"I could not read {when!r} as a time. Try 'every 30m', 'daily 09:00', "
                "'in 15m' or 'watch C:\\path'."
            )
        schedule = ctx.scheduler.create(
            name=name or prompt[:60],
            prompt=prompt,
            kind=parsed.kind,
            spec=parsed.spec,
            cwd=cwd or (str(ctx.cwd) if ctx.cwd else None),
        )
        return ToolResult.success(
            f"scheduled '{schedule.name}' — {schedule.describe_when()}",
            data={"schedule": schedule.to_dict(), "when": schedule.describe_when()},
        )


class ScheduleListTool(Tool):
    name = "schedule_list"
    summary = "List scheduled work"
    description = "Show every schedule with when it runs next and how its last run went."
    parameters = object_schema({})
    risk = Risk.LOW
    tags = ["agent", "schedule"]
    timeout_s = 15

    async def run(self, ctx: ToolContext, **_: Any) -> ToolResult:
        if ctx.scheduler is None:
            return ToolResult.failure("the scheduler is not available in this context")
        schedules = ctx.scheduler.list()
        if not schedules:
            return ToolResult.success("nothing is scheduled")
        lines = [f"{len(schedules)} schedule(s):"]
        for schedule in schedules:
            state = "on" if schedule.enabled else "paused"
            lines.append(
                f"- [{state}] {schedule.name} — {schedule.describe_when()} "
                f"(runs: {schedule.run_count}, last: {schedule.last_status or 'never'})"
            )
        return ToolResult.success(
            "\n".join(lines), data={"schedules": [item.to_dict() for item in schedules]}
        )


class ScheduleDeleteTool(Tool):
    name = "schedule_delete"
    summary = "Delete a scheduled task"
    description = "Remove a schedule by id or by its name."
    parameters = object_schema(
        {"id": string_prop("Schedule id."), "name": string_prop("Schedule name, when the id is unknown.")},
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.REVERSIBLE
    tags = ["agent", "schedule"]
    timeout_s = 15

    async def run(self, ctx: ToolContext, id: str = "", name: str = "", **_: Any) -> ToolResult:
        if ctx.scheduler is None:
            return ToolResult.failure("the scheduler is not available in this context")
        target = id
        if not target and name:
            for schedule in ctx.scheduler.list():
                if schedule.name.lower() == name.lower():
                    target = schedule.id
                    break
        if not target:
            return ToolResult.failure("give me the id or the exact name of the schedule")
        if not ctx.scheduler.remove(target):
            return ToolResult.failure(f"no schedule with id {target}")
        return ToolResult.success(f"deleted schedule {target}")


class NotifyTool(Tool):
    name = "notify"
    summary = "Send the user a notification"
    description = (
        "Raise a notification in the app. Use it for something worth surfacing now: a "
        "blocked task, a finished long job, a deadline. Never spam."
    )
    parameters = object_schema(
        {
            "title": string_prop("Short headline."),
            "body": string_prop("One or two sentences of detail."),
            "urgency": string_prop("How important.", enum=["low", "normal", "high"], default="normal"),
        },
        required=["title"],
    )
    risk = Risk.LOW
    tags = ["agent", "notification"]
    timeout_s = 15

    async def run(
        self, ctx: ToolContext, title: str, body: str = "", urgency: str = "normal", **_: Any
    ) -> ToolResult:
        store = getattr(ctx.memory, "store", ctx.memory)
        if store is None or not hasattr(store, "add_notification"):
            return ToolResult.failure("notifications are unavailable in this context")
        notification = store.add_notification(
            truncate(title, 200),
            body,
            kind="info",
            urgency=urgency,
            mission_id=ctx.mission_id,
            session_id=ctx.session_id,
        )
        from arc.types import EventKind

        ctx.bus.publish(
            EventKind.NOTIFICATION,
            {"notification": notification.to_dict()},
            session_id=ctx.session_id,
            mission_id=ctx.mission_id,
        )
        return ToolResult.success("notification sent", data={"notification": notification.to_dict()})


def build_schedule_tools() -> list[Tool]:
    return [ScheduleCreateTool(), ScheduleListTool(), ScheduleDeleteTool(), NotifyTool()]


__all__ = [
    "ScheduleCreateTool",
    "ScheduleListTool",
    "ScheduleDeleteTool",
    "NotifyTool",
    "build_schedule_tools",
]