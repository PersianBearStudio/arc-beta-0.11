"""Approval broker: the human-in-the-loop gate for risky actions.

Contract
--------
* A tool that needs approval calls :meth:`ApprovalBroker.request` and awaits it.
* The request is persisted, published on the event bus and surfaced in the UI.
* Exactly one of: the human decides, the deadline passes, or the mission is
  cancelled. Absent a decision, the answer is **no**.
* Every decision is written to the ``approvals`` table with who/when/why.

This is deliberately a separate object from the policy: the policy says *whether a
human is needed*, the broker says *what the human decided*.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from arc.config import Settings
from arc.errors import ApprovalTimeout, PermissionDenied
from arc.events import EventBus, get_event_bus
from arc.logging_setup import get_logger
from arc.runtime import run_blocking
from arc.security.policy import SecurityPolicy
from arc.types import EventKind, Risk
from arc.util import new_id

log = get_logger(__name__)

#: 10 minutes is long enough for a human to notice, short enough that a stuck
#: mission does not hold resources forever.
DEFAULT_TIMEOUT_S = 600.0

Prompter = Callable[["ApprovalRequest"], Awaitable[tuple[bool, str]]]


@dataclass(slots=True)
class ApprovalRequest:
    id: str
    tool: str
    risk: Risk
    summary: str
    args: dict[str, Any] = field(default_factory=dict)
    mission_id: str | None = None
    task_id: str | None = None
    requested_at: float = 0.0
    expires_at: float | None = None
    context: str = ""
    #: A unified diff (or other preview) of what the action would change.
    preview: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tool": self.tool,
            "risk": self.risk.value,
            "summary": self.summary,
            "args": self.args,
            "mission_id": self.mission_id,
            "task_id": self.task_id,
            "requested_at": self.requested_at,
            "expires_at": self.expires_at,
            "context": self.context,
            "preview": self.preview,
        }


@dataclass(slots=True)
class ApprovalDecision:
    id: str
    granted: bool
    status: str  # approved | denied | timeout | cancelled
    reason: str = ""
    decided_by: str = ""
    decided_at: float = 0.0

    @property
    def denied(self) -> bool:
        return not self.granted

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "granted": self.granted,
            "status": self.status,
            "reason": self.reason,
            "decided_by": self.decided_by,
            "decided_at": self.decided_at,
        }

    def raise_if_denied(self) -> None:
        if self.granted:
            return
        if self.status == "timeout":
            raise ApprovalTimeout(f"no decision within the timeout for {self.id}")
        raise PermissionDenied(f"denied by {self.decided_by or 'policy'}: {self.reason}")


class ApprovalBroker:
    """Coordinates pending questions between tools and humans."""

    def __init__(
        self,
        settings: Settings,
        *,
        store: Any = None,
        bus: EventBus | None = None,
        policy: SecurityPolicy | None = None,
        prompter: Prompter | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.bus = bus or get_event_bus()
        self.policy = policy or SecurityPolicy(settings)
        self.prompter = prompter
        self._waiters: dict[str, asyncio.Future[tuple[str, str, str]]] = {}
        self._requests: dict[str, ApprovalRequest] = {}
        #: Explicit human decisions, remembered per mission so the same question is
        #: never asked twice inside one mission.
        self._decisions: dict[str, tuple[str, str, str]] = {}
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # request path
    # ------------------------------------------------------------------

    async def request(
        self,
        *,
        tool: str,
        risk: Risk,
        summary: str,
        args: dict[str, Any] | None = None,
        mission_id: str | None = None,
        task_id: str | None = None,
        timeout: float | None = None,
        context: str = "",
        preview: str = "",
    ) -> ApprovalDecision:
        if not self.policy.approval_required(risk):
            return ApprovalDecision(
                id="auto", granted=True, status="approved", reason="below approval threshold",
                decided_by="policy", decided_at=time.time(),
            )

        # A mission that replans can propose the identical action again. Asking the
        # same question twice trains the user to click blindly, so an explicit earlier
        # decision (approve or deny) is reused for exactly the same call.
        memory_key = self._memory_key(mission_id, tool, args)
        remembered = self._decisions.get(memory_key)
        if remembered is not None:
            status, reason, by = remembered
            log.info("reusing earlier %s decision for %s in this mission", status, tool)
            return ApprovalDecision(
                id="remembered",
                granted=status == "approved",
                status=status,
                reason=f"{reason} (same action, decided earlier in this mission)",
                decided_by=by,
                decided_at=time.time(),
            )

        request = ApprovalRequest(
            id=new_id("apr_"),
            tool=tool,
            risk=risk,
            summary=summary,
            args=dict(args or {}),
            mission_id=mission_id,
            task_id=task_id,
            requested_at=time.time(),
            context=context,
            preview=preview,
        )
        duration = timeout if timeout is not None else self.settings.security.approval_timeout_s
        request.expires_at = request.requested_at + duration if duration > 0 else None

        async with self._lock:
            self._requests[request.id] = request
            self._waiters[request.id] = asyncio.get_running_loop().create_future()

        await self._persist(request)
        self.bus.publish(
            EventKind.APPROVAL_REQUESTED,
            request.to_dict(),
            mission_id=mission_id,
        )
        log.info("approval requested %s for %s (%s)", request.id, tool, risk.value)

        try:
            if self.prompter is not None:
                try:
                    granted, reason = await self.prompter(request)
                    return await self.decide(
                        request.id, granted, reason=reason or "", by="prompter"
                    )
                except Exception as exc:  # noqa: BLE001 - a broken prompter denies
                    log.warning("prompter failed (%s); denying %s", exc, request.id)
                    return await self.decide(request.id, False, reason=f"prompter error: {exc}", by="system")

            # Do not hang for the full timeout when nobody could possibly answer:
            # a headless run (CLI, tests, cron) has no approval UI attached.
            if not await self._await_approval_channel(request, grace=2.0):
                log.warning(
                    "approval %s requested but no approval channel is connected — denying", request.id
                )
                return await self._finalize(
                    request.id,
                    "denied",
                    "no approval channel is connected (connect the UI or run with a prompter)",
                    "system",
                )
            return await self._await_decision(request, duration)
        finally:
            async with self._lock:
                self._waiters.pop(request.id, None)
                self._requests.pop(request.id, None)

    async def _await_approval_channel(self, request: ApprovalRequest, *, grace: float = 2.0) -> bool:
        """Give a UI a moment to connect before deciding nobody is listening.

        A decision that arrives during the grace window counts as a channel: the
        prompter-free path (an API caller deciding directly) must not be raced out.
        """
        if self.bus.subscriber_count > 0:
            return True
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline:
            waiter = self._waiters.get(request.id)
            if waiter is not None and waiter.done():
                return True
            await asyncio.sleep(0.05)
            if self.bus.subscriber_count > 0:
                return True
        waiter = self._waiters.get(request.id)
        return waiter is not None and waiter.done()

    async def _await_decision(self, request: ApprovalRequest, timeout: float) -> ApprovalDecision:
        waiter = self._waiters[request.id]
        try:
            status, reason, by = await asyncio.wait_for(
                asyncio.shield(waiter), timeout=timeout if timeout and timeout > 0 else None
            )
        except TimeoutError:
            log.warning("approval %s timed out after %.0fs — treated as denied", request.id, timeout)
            return await self._finalize(request.id, "timeout", "no human decision before the deadline", "system")
        except asyncio.CancelledError:
            await self._finalize(request.id, "cancelled", "mission cancelled", "system")
            raise

        # ``decide`` already persisted; a cancellation delivered through
        # ``cancel_mission`` did not, so close the gap here.
        if await self._record_is_pending(request.id):
            await self._finalize(request.id, status, reason, by)

        return ApprovalDecision(
            id=request.id,
            granted=status == "approved",
            status=status,
            reason=reason,
            decided_by=by,
            decided_at=time.time(),
        )

    async def _record_is_pending(self, approval_id: str) -> bool:
        if self.store is None:
            return False
        try:
            record = await run_blocking(self.store.get_approval, approval_id)
        except Exception:  # noqa: BLE001
            return False
        return record is not None and record.status == "pending"

    # ------------------------------------------------------------------
    # decision path (called by the API / UI)
    # ------------------------------------------------------------------

    def _memory_key(self, mission_id: str | None, tool: str, args: dict[str, Any] | None) -> str:
        from arc.util import stable_fingerprint

        return f"{mission_id or '-'}|{tool}|{stable_fingerprint(args or {})}"

    async def decide(
        self,
        approval_id: str,
        granted: bool,
        *,
        reason: str = "",
        by: str = "user",
    ) -> ApprovalDecision:
        status = "approved" if granted else "denied"
        # Persist and publish first: the audit trail must be complete even if the
        # waiting mission has already given up.
        decision = await self._finalize(approval_id, status, reason, by)
        request = self._requests.get(approval_id)
        if request is not None:
            key = self._memory_key(request.mission_id, request.tool, request.args)
            if len(self._decisions) > 500:
                self._decisions.clear()
            self._decisions[key] = (status, reason, by)
        waiter = self._waiters.get(approval_id)
        if waiter is not None and not waiter.done():
            waiter.set_result((status, reason, by))
        return decision

    async def _finalize(self, approval_id: str, status: str, reason: str, by: str) -> ApprovalDecision:
        if self.store is not None:
            try:
                await run_blocking(
                    self.store.decide_approval, approval_id, status, reason=reason, decided_by=by
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("failed to persist approval decision %s: %s", approval_id, exc)
        self.bus.publish(
            EventKind.APPROVAL_DECIDED,
            {"id": approval_id, "status": status, "reason": reason, "decided_by": by},
        )
        return ApprovalDecision(
            id=approval_id,
            granted=status == "approved",
            status=status,
            reason=reason,
            decided_by=by,
            decided_at=time.time(),
        )

    async def _persist(self, request: ApprovalRequest) -> None:
        if self.store is None:
            return
        try:
            await run_blocking(
                self.store.create_approval,
                request.tool,
                request.risk,
                request.summary,
                args=request.args,
                mission_id=request.mission_id,
                task_id=request.task_id,
                expires_at=request.expires_at,
                approval_id=request.id,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("failed to persist approval request %s: %s", request.id, exc)

    # ------------------------------------------------------------------
    # introspection / control
    # ------------------------------------------------------------------

    def pending(self) -> list[ApprovalRequest]:
        return sorted(self._requests.values(), key=lambda item: item.requested_at)

    async def cancel_mission(self, mission_id: str) -> int:
        """Cancel every pending question belonging to a mission."""
        cancelled = 0
        async with self._lock:
            targets = [req for req in self._requests.values() if req.mission_id == mission_id]
        for request in targets:
            waiter = self._waiters.get(request.id)
            if waiter is not None and not waiter.done():
                waiter.set_result(("cancelled", "mission cancelled", "system"))
                cancelled += 1
        return cancelled

    def is_waiting(self, approval_id: str) -> bool:
        waiter = self._waiters.get(approval_id)
        return waiter is not None and not waiter.done()


def auto_deny_prompter(request: ApprovalRequest) -> Awaitable[tuple[bool, str]]:
    """A prompter for headless runs: everything risky is refused, loudly."""

    async def _deny() -> tuple[bool, str]:
        log.warning(
            "headless mode refused a %s action: %s", request.risk.value, request.summary
        )
        return False, "no interactive approver available"

    return _deny()


__all__ = [
    "ApprovalBroker",
    "ApprovalRequest",
    "ApprovalDecision",
    "auto_deny_prompter",
    "DEFAULT_TIMEOUT_S",
]