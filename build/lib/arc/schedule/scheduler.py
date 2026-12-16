"""The scheduler: what makes A.R.C act instead of wait.

Until now every turn began with a human message. This module gives the kernel its own
clock: recurring work, a daily time, a one-shot delay, and a filesystem watcher. Each
firing runs a normal kernel turn — same observation, planning, tools, approvals and
verification — and leaves a notification behind.

Design notes
------------
* **Durable.** Schedules live in SQLite, so they survive a restart.
* **Catch-up aware.** A schedule missed while the machine was off fires once on
  startup (never a storm): ``misses`` records how many intervals were skipped.
* **Budgeted.** A firing runs with the normal mission budget, so a runaway loop is
  bounded by the same guards as any other mission.
* **Never silently silent.** Every firing writes a notification, including failures.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from arc.events import EventBus, get_event_bus
from arc.logging_setup import get_logger
from arc.memory.models import Schedule
from arc.types import EventKind

log = get_logger(__name__)

#: How often the loop looks for due work.
TICK_S = 5.0
#: Never fire more than this many schedules in one tick.
MAX_PER_TICK = 5


@dataclass(slots=True)
class ScheduleRequest:
    name: str
    prompt: str
    kind: str
    spec: dict[str, Any]
    cwd: str | None = None


def parse_when(text: str) -> ScheduleRequest | None:
    """Turn a human phrase into a schedule.

    Understands the shapes people actually write:

    * ``every 30m`` / ``هر ۳۰ دقیقه`` / ``every 2h``
    * ``daily 09:00`` / ``هر روز ۹:۰۰``
    * ``in 15m`` / ``بعد از ۱۵ دقیقه``
    * ``watch C:\\path\\to\\folder`` / ``when <path> changes``
    """
    import re

    raw = (text or "").strip()
    if not raw:
        return None

    def seconds_from(value: str, unit: str) -> int:
        amount = float(value)
        unit = (unit or "m").lower()
        if unit.startswith(("s", "ث")):
            return int(amount)
        if unit.startswith(("m", "د")):
            return int(amount * 60)
        if unit.startswith(("h", "س")):
            return int(amount * 3600)
        if unit.startswith(("d", "ر")):
            return int(amount * 86_400)
        return int(amount * 60)

    lowered = raw.lower()

    daily = re.search(r"(?:daily|هر\s*روز|روزانه)\s*[^\d]*?(\d{1,2})[:.](\d{2})", lowered)
    if daily:
        hour, minute = int(daily.group(1)), int(daily.group(2))
        return ScheduleRequest("", "", "daily", {"at": f"{hour:02d}:{minute:02d}"})

    every = re.search(r"(?:every|هر)\s*(\d+(?:\.\d+)?)\s*([a-zA-Z\u0600-\u06FF]*)", lowered)
    if every:
        return ScheduleRequest(
            "", "", "interval", {"seconds": seconds_from(every.group(1), every.group(2))}
        )

    delay = re.search(r"(?:in|after|بعد\s*از)\s*(\d+(?:\.\d+)?)\s*([a-zA-Z\u0600-\u06FF]*)", lowered)
    if delay:
        return ScheduleRequest(
            "", "", "once", {"seconds": seconds_from(delay.group(1), delay.group(2))}
        )

    watch = re.search(r"(?:watch|when|وقتی|مانیتور)\s+(.+?)(?:\s+changes?)?$", raw, re.IGNORECASE)
    if watch:
        candidate = watch.group(1).strip().strip('"').strip("'")
        if candidate:
            return ScheduleRequest("", "", "watch", {"path": candidate, "seconds": 60})

    return None


def compute_next(kind: str, spec: dict[str, Any], now: float | None = None) -> float | None:
    """Next fire time for a schedule, or ``None`` when it should not fire again."""
    reference = now if now is not None else time.time()
    if kind == "interval":
        seconds = max(30, int(spec.get("seconds") or 900))
        return reference + seconds
    if kind == "daily":
        at = str(spec.get("at") or "09:00")
        try:
            hour, minute = (int(part) for part in at.split(":")[:2])
        except (ValueError, TypeError):
            hour, minute = 9, 0
        moment = datetime.fromtimestamp(reference).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        if moment.timestamp() <= reference:
            moment = moment + timedelta(days=1)
        return moment.timestamp()
    if kind == "once":
        return reference + max(5, int(spec.get("seconds") or 60))
    if kind == "watch":
        return reference + max(15, int(spec.get("seconds") or 60))
    return None


class Scheduler:
    """Fires due schedules by handing their prompt to the kernel."""

    def __init__(self, kernel: Any, *, bus: EventBus | None = None) -> None:
        self.kernel = kernel
        self.bus = bus or getattr(kernel, "bus", None) or get_event_bus()
        self._task: asyncio.Task[None] | None = None
        self._running: set[str] = set()
        self._snapshots: dict[str, float] = {}
        self._log = log

    @property
    def store(self) -> Any:
        return self.kernel.memory.store

    # -- lifecycle ---------------------------------------------------------

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop(), name="arc-scheduler")
        pending = self.store.list_schedules(enabled_only=True)
        log.info("scheduler started with %s schedule(s)", len(pending))

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        self._task = None

    # -- API used by tools and routes --------------------------------------

    def create(
        self,
        *,
        name: str,
        prompt: str,
        kind: str,
        spec: dict[str, Any],
        cwd: str | None = None,
    ) -> Schedule:
        next_run = compute_next(kind, spec)
        schedule = self.store.add_schedule(
            name=name or prompt[:60],
            prompt=prompt,
            kind=kind,
            spec=spec,
            cwd=cwd,
            next_run_at=next_run,
        )
        self.bus.publish(
            EventKind.SCHEDULE_UPDATED,
            {"schedule": schedule.to_dict(), "action": "created"},
        )
        return schedule

    def remove(self, schedule_id: str) -> bool:
        schedule = self.store.get_schedule(schedule_id)
        if schedule is None:
            return False
        self.store.delete_schedule(schedule_id)
        self.bus.publish(EventKind.SCHEDULE_UPDATED, {"schedule_id": schedule_id, "action": "deleted"})
        return True

    def set_enabled(self, schedule_id: str, enabled: bool) -> Schedule | None:
        schedule = self.store.get_schedule(schedule_id)
        if schedule is None:
            return None
        self.store.update_schedule(
            schedule_id,
            enabled=1 if enabled else 0,
            next_run_at=compute_next(schedule.kind, schedule.spec) if enabled else None,
        )
        refreshed = self.store.get_schedule(schedule_id)
        if refreshed is not None:
            self.bus.publish(
                EventKind.SCHEDULE_UPDATED,
                {"schedule": refreshed.to_dict(), "action": "enabled" if enabled else "disabled"},
            )
        return refreshed

    def list(self, *, enabled_only: bool = False) -> list[Schedule]:
        return self.store.list_schedules(enabled_only=enabled_only)

    async def run_now(self, schedule_id: str) -> dict[str, Any]:
        schedule = self.store.get_schedule(schedule_id)
        if schedule is None:
            return {"ok": False, "error": "schedule not found"}
        return await self._fire(schedule, manual=True)

    # -- loop --------------------------------------------------------------

    async def _loop(self) -> None:
        while True:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - the loop must never die
                log.warning("scheduler tick failed: %s", exc)
            await asyncio.sleep(TICK_S)

    async def _tick(self) -> None:
        due = self.store.due_schedules(limit=MAX_PER_TICK)
        for schedule in due:
            if schedule.id in self._running:
                continue
            if not await self._should_fire(schedule):
                continue
            asyncio.create_task(self._fire(schedule))

    async def _should_fire(self, schedule: Schedule) -> bool:
        """Watchers only fire when their target actually changed."""
        if schedule.kind != "watch":
            return True
        path = Path(str(schedule.spec.get("path") or ""))
        try:
            if not path.exists():
                return False
            if path.is_dir():
                newest = max(
                    (item.stat().st_mtime for item in path.rglob("*") if item.is_file()),
                    default=0.0,
                )
            else:
                newest = path.stat().st_mtime
        except OSError:
            return False
        previous = self._snapshots.get(schedule.id, 0.0)
        self._snapshots[schedule.id] = newest
        if previous == 0.0:
            return False  # first observation only establishes a baseline
        return newest > previous

    # -- firing ------------------------------------------------------------

    async def _fire(self, schedule: Schedule, *, manual: bool = False) -> dict[str, Any]:
        self._running.add(schedule.id)
        started = time.time()
        log.info("firing schedule %s (%s)", schedule.name, "manual" if manual else schedule.kind)
        self.bus.publish(
            EventKind.SCHEDULE_FIRED,
            {"schedule_id": schedule.id, "name": schedule.name, "prompt": schedule.prompt},
        )

        status = "ok"
        error: str | None = None
        session_id = schedule.session_id
        try:
            outcome = await self.kernel.handle(
                schedule.prompt, session_id=session_id, cwd=schedule.cwd
            )
            session_id = outcome.session_id
            status = "ok" if outcome.ok else "failed"
            error = outcome.error
            self.store.add_notification(
                title=schedule.name,
                body=_summarise(outcome.text) or "ran with no output",
                kind="schedule",
                urgency="high" if not outcome.ok else "normal",
                mission_id=outcome.mission.id if outcome.mission else None,
                session_id=session_id,
                schedule_id=schedule.id,
            )
        except Exception as exc:  # noqa: BLE001
            status = "error"
            error = f"{type(exc).__name__}: {exc}"
            log.warning("schedule %s failed: %s", schedule.name, error)
            self.store.add_notification(
                title=f"{schedule.name} failed",
                body=error,
                kind="error",
                urgency="high",
                session_id=session_id,
                schedule_id=schedule.id,
            )
        finally:
            self._running.discard(schedule.id)

        next_run = None if schedule.kind == "once" else compute_next(schedule.kind, schedule.spec)
        self.store.record_schedule_run(
            schedule.id,
            status=status,
            error=error,
            next_run_at=next_run,
            session_id=session_id,
        )
        refreshed = self.store.get_schedule(schedule.id)
        self.bus.publish(
            EventKind.SCHEDULE_UPDATED,
            {
                "schedule": refreshed.to_dict() if refreshed else None,
                "action": "fired",
                "duration_s": round(time.time() - started, 2),
            },
        )
        return {"ok": status == "ok", "status": status, "error": error, "session_id": session_id}


def _summarise(text: str, limit: int = 500) -> str:
    cleaned = " ".join((text or "").split())
    return cleaned[:limit]


__all__ = ["Scheduler", "ScheduleRequest", "parse_when", "compute_next", "TICK_S"]