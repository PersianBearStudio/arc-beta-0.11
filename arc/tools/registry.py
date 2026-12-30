"""Tool registry: the single enforcement choke point.

Nothing runs without passing through :meth:`ToolRegistry.invoke`. That is what makes
the guarantees real rather than aspirational:

1. the tool must exist and be registered (a hallucinated tool name is rejected)
2. arguments must satisfy the JSON Schema
3. the policy must grant every declared capability
4. the tool's own precheck must pass (paths, commands, batch sizes)
5. a human must approve if the risk level requires it
6. a hard timeout must not be exceeded
7. the call is written to the audit trail and published on the bus
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from arc.config import Settings
from arc.errors import ToolArgumentsInvalid, ToolNotFound
from arc.events import EventBus, get_event_bus
from arc.llm.types import ToolSpec
from arc.logging_setup import get_logger
from arc.security.approvals import ApprovalBroker, ApprovalDecision
from arc.security.policy import SecurityPolicy, preview_diff, summarize_call
from arc.security.redaction import redact_obj
from arc.tools.base import Tool, ToolContext, ToolResult
from arc.tools.validate import coerce_scalars, validate
from arc.types import EventKind, Risk

log = get_logger(__name__)


@dataclass(slots=True)
class ToolStats:
    calls: int = 0
    successes: int = 0
    failures: int = 0
    blocked: int = 0
    total_ms: float = 0.0

    @property
    def success_rate(self) -> float:
        return self.successes / self.calls if self.calls else 0.0

    @property
    def avg_ms(self) -> float:
        return self.total_ms / self.calls if self.calls else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "successes": self.successes,
            "failures": self.failures,
            "blocked": self.blocked,
            "success_rate": round(self.success_rate, 3),
            "avg_ms": round(self.avg_ms, 1),
        }


@dataclass(slots=True)
class InvocationRecord:
    tool: str
    args: dict[str, Any]
    result: ToolResult
    approval: ApprovalDecision | None
    blocked_reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.result.ok

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "args": redact_obj(self.args),
            "ok": self.result.ok,
            "result": self.result.to_dict(),
            "approval": self.approval.to_dict() if self.approval else None,
            "blocked_reason": self.blocked_reason,
        }


class ToolRegistry:
    def __init__(
        self,
        *,
        settings: Settings,
        policy: SecurityPolicy | None = None,
        bus: EventBus | None = None,
        memory: Any = None,
        approvals: ApprovalBroker | None = None,
        llm: Any = None,
        scheduler: Any = None,
    ) -> None:
        self.settings = settings
        self.policy = policy or SecurityPolicy(settings)
        self.bus = bus or get_event_bus()
        self.memory = memory
        self.approvals = approvals
        self.llm = llm
        self.scheduler = scheduler
        self._tools: dict[str, Tool] = {}
        self._stats: dict[str, ToolStats] = {}

    # ------------------------------------------------------------------
    # registration
    # ------------------------------------------------------------------

    def register(self, tool: Tool) -> Tool:
        if not tool.name:
            raise ValueError(f"{type(tool).__name__} has no name")
        if tool.name in self._tools and type(self._tools[tool.name]) is not type(tool):
            raise ValueError(f"tool name collision: {tool.name}")
        self._tools[tool.name] = tool
        self._stats.setdefault(tool.name, ToolStats())
        return tool

    def register_all(self, tools: Iterable[Tool]) -> None:
        for tool in tools:
            self.register(tool)

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    # ------------------------------------------------------------------
    # lookup
    # ------------------------------------------------------------------

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def require(self, name: str) -> Tool:
        tool = self._tools.get(name)
        if tool is None:
            raise ToolNotFound(f"no such tool: {name}")
        return tool

    @property
    def names(self) -> list[str]:
        return sorted(self._tools)

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)

    def tools(self) -> list[Tool]:
        return [self._tools[name] for name in sorted(self._tools)]

    # ------------------------------------------------------------------
    # advertisement
    # ------------------------------------------------------------------

    def is_available(self, tool: Tool) -> bool:
        """A tool is advertised only when every capability it needs is granted."""
        return all(self.policy.capability_enabled(cap) for cap in tool.requires)

    def specs(self, *, only: Sequence[str] | None = None, include_unavailable: bool = False) -> list[ToolSpec]:
        out: list[ToolSpec] = []
        for tool in self.tools():
            if not tool.model_visible:
                continue
            if only is not None and tool.name not in only:
                continue
            if not include_unavailable and not self.is_available(tool):
                continue
            out.append(tool.spec())
        return out

    def inventory(self) -> list[dict[str, Any]]:
        """Full listing for the UI, including tools policy has disabled."""
        out: list[dict[str, Any]] = []
        for tool in self.tools():
            item = tool.inventory()
            item["available"] = self.is_available(tool)
            item["approval_required"] = self.policy.approval_required(tool.risk)
            item["stats"] = self._stats.get(tool.name, ToolStats()).to_dict()
            out.append(item)
        return out

    def stats(self) -> dict[str, Any]:
        aggregate = ToolStats()
        for stats in self._stats.values():
            aggregate.calls += stats.calls
            aggregate.successes += stats.successes
            aggregate.failures += stats.failures
            aggregate.blocked += stats.blocked
            aggregate.total_ms += stats.total_ms
        return {
            "tools": {name: stats.to_dict() for name, stats in self._stats.items()},
            "aggregate": aggregate.to_dict(),
            "available": sum(1 for tool in self.tools() if self.is_available(tool)),
            "registered": len(self._tools),
        }

    # ------------------------------------------------------------------
    # invocation
    # ------------------------------------------------------------------

    async def invoke(
        self,
        name: str,
        args: dict[str, Any] | None = None,
        *,
        ctx: ToolContext | None = None,
        auto_approve: bool = False,
        dry_run: bool = False,
    ) -> ToolResult:
        args = dict(args or {})
        started = time.perf_counter()
        stats = self._stats.setdefault(name, ToolStats())

        tool = self._tools.get(name)
        if tool is None:
            result = ToolResult.failure(
                f"unknown tool '{name}'. Available tools: {', '.join(self.names[:40])}",
                data={"unknown_tool": name},
            )
            stats.calls += 1
            stats.failures += 1
            return result

        # -- argument validation --------------------------------------
        schema = tool.parameters or {}
        args = coerce_scalars(args, schema)
        # Models routinely emit an explicit null for optional fields they do not use
        # ("window_handle": null). Treat null as "absent" rather than as a type error,
        # which would otherwise fail the entire call for a missing value.
        args = {key: value for key, value in args.items() if value is not None}
        problems = validate(args, schema)
        if problems:
            stats.calls += 1
            stats.failures += 1
            error = ToolArgumentsInvalid(name, problems)
            result = ToolResult.failure(str(error), data={"problems": problems})
            self._audit(tool, args, result, ctx, None)
            return result

        # -- capability policy ----------------------------------------
        decision = self.policy.check_capabilities(tool.requires, risk=tool.risk)
        if not decision.allowed:
            stats.calls += 1
            stats.blocked += 1
            result = ToolResult.failure(
                decision.reason,
                data={"blocked": True, "capability": decision.capability, "policy": decision.to_dict()},
            )
            self._publish_blocked(tool, args, decision.reason, ctx)
            self._audit(tool, args, result, ctx, None)
            return result

        # -- tool-specific precheck -----------------------------------
        if ctx is not None:
            try:
                pre = await tool.precheck(ctx, **args)
            except Exception as exc:  # noqa: BLE001
                result = ToolResult.failure(f"precheck failed: {exc}")
                self._audit(tool, args, result, ctx, None)
                return result
            if not pre.allowed:
                stats.calls += 1
                stats.blocked += 1
                result = ToolResult.failure(
                    pre.reason,
                    data={"blocked": True, "capability": pre.capability, "policy": pre.to_dict()},
                )
                self._publish_blocked(tool, args, pre.reason, ctx)
                self._audit(tool, args, result, ctx, None)
                return result

        # -- risk for this specific call -------------------------------
        try:
            effective_risk = tool.assess_risk(ctx, **args)
        except Exception:  # noqa: BLE001
            effective_risk = tool.risk

        # -- approval gate --------------------------------------------
        approval: ApprovalDecision | None = None
        if dry_run:
            result = ToolResult.success(
                output=f"dry run: {tool.name} would run with the given arguments",
                data={"dry_run": True, "risk": effective_risk.value, "requires": tool.requires},
            )
            stats.calls += 1
            stats.successes += 1
            return result

        if self.policy.approval_required(effective_risk) and not auto_approve:
            approval = await self._request_approval(tool, args, ctx, risk=effective_risk)
            if approval is not None and approval.denied:
                stats.calls += 1
                stats.blocked += 1
                result = ToolResult.failure(
                    f"not approved ({approval.status}): {approval.reason or 'no reason given'}",
                    data={"blocked": True, "approval": approval.to_dict(), "risk": effective_risk.value},
                )
                self._audit(tool, args, result, ctx, approval, risk=effective_risk)
                return result

        # -- execute --------------------------------------------------
        assert ctx is not None or not tool.requires
        exec_ctx = ctx or _ephemeral_context(self)
        timeout = max(1.0, float(tool.timeout_s))
        self.bus.publish(
            EventKind.TOOL_STARTED,
            {"tool": tool.name, "args": redact_obj(args), "risk": tool.risk.value},
            session_id=ctx.session_id if ctx else None,
            mission_id=ctx.mission_id if ctx else None,
        )
        result = await self._execute(tool, exec_ctx, args, timeout)
        elapsed_ms = (time.perf_counter() - started) * 1000
        result.duration_ms = elapsed_ms

        stats.calls += 1
        stats.total_ms += elapsed_ms
        if result.ok:
            stats.successes += 1
        else:
            stats.failures += 1

        artifacts: list[dict[str, Any]] = []
        if result.artifacts:
            for artifact in result.artifacts:
                self._register_artifact(tool, artifact, ctx)
                artifacts.append(dict(artifact))
        self.bus.publish(
            EventKind.TOOL_FINISHED,
            {
                "tool": tool.name,
                "ok": result.ok,
                "duration_ms": round(elapsed_ms, 1),
                "error": result.error,
                "preview": (result.output or "")[:400],
                "artifacts": artifacts,
            },
            session_id=ctx.session_id if ctx else None,
            mission_id=ctx.mission_id if ctx else None,
        )

        for artifact in artifacts:
            self.bus.publish(
                EventKind.ARTIFACT,
                artifact,
                session_id=ctx.session_id if ctx else None,
                mission_id=ctx.mission_id if ctx else None,
            )

        self._audit(tool, args, result, ctx, approval)
        return result

    async def _execute(self, tool: Tool, ctx: ToolContext, args: dict[str, Any], timeout: float) -> ToolResult:
        try:
            return await asyncio.wait_for(tool.run(ctx, **args), timeout=timeout)
        except TimeoutError:
            log.warning("tool %s exceeded its %.0fs timeout", tool.name, timeout)
            return ToolResult.failure(
                f"tool '{tool.name}' exceeded its {timeout:.0f}s timeout",
                data={"timeout": True, "timeout_s": timeout},
            )
        except asyncio.CancelledError:
            raise
        except PermissionError as exc:
            return ToolResult.failure(f"permission denied: {exc}", data={"permission": True})
        except FileNotFoundError as exc:
            return ToolResult.failure(f"not found: {exc}", data={"not_found": True})
        except Exception as exc:  # noqa: BLE001 - classify, never crash the kernel
            log.exception("tool %s raised", tool.name)
            return ToolResult.failure(f"{type(exc).__name__}: {exc}")

    # ------------------------------------------------------------------
    # approval plumbing
    # ------------------------------------------------------------------

    async def _request_approval(
        self, tool: Tool, args: dict[str, Any], ctx: ToolContext | None, *, risk: Risk | None = None
    ) -> ApprovalDecision | None:
        summary = summarize_call(tool.name, args)
        preview = ""
        try:
            preview = preview_diff(
                tool.name, args, cwd=ctx.workdir if ctx is not None else None
            )
        except Exception:  # noqa: BLE001 - a missing preview must never block approval
            preview = ""
        if self.approvals is None:
            # No broker configured: fail closed. This is the correct default for a
            # headless run — silence must never mean consent.
            log.warning("approval needed for %s but no broker is configured — refusing", tool.name)
            return ApprovalDecision(
                id="none",
                granted=False,
                status="denied",
                reason="no approval channel is available",
                decided_by="system",
                decided_at=time.time(),
            )
        return await self.approvals.request(
            tool=tool.name,
            risk=risk or tool.risk,
            summary=summary,
            args=args,
            mission_id=ctx.mission_id if ctx else None,
            task_id=ctx.task_id if ctx else None,
            context=tool.summary,
            preview=preview,
        )

    # ------------------------------------------------------------------
    # audit
    # ------------------------------------------------------------------

    def _audit(
        self,
        tool: Tool,
        args: dict[str, Any],
        result: ToolResult,
        ctx: ToolContext | None,
        approval: ApprovalDecision | None,
        *,
        risk: Risk | None = None,
    ) -> None:
        if self.memory is None:
            return
        store = getattr(self.memory, "store", None) or self.memory
        if store is None or not hasattr(store, "record_tool_call"):
            return
        try:
            store.record_tool_call(
                tool.name,
                ok=result.ok,
                args=redact_obj(args),
                output=result.output,
                error=result.error,
                duration_ms=result.duration_ms,
                risk=(risk or tool.risk).value,
                mission_id=ctx.mission_id if ctx else None,
                task_id=ctx.task_id if ctx else None,
                session_id=ctx.session_id if ctx else None,
                approved=None if approval is None else approval.granted,
                approval_id=approval.id if approval else None,
            )
        except Exception as exc:  # noqa: BLE001 - auditing must not break execution
            log.warning("failed to record tool call %s: %s", tool.name, exc)

    def _register_artifact(self, tool: Tool, artifact: dict[str, Any], ctx: ToolContext | None) -> None:
        """Record a produced file so it can be listed, previewed and served.

        Tools return paths; without a database row nothing in the UI could open them.
        The registry is the one place every tool passes through, so it is the right
        place to do the bookkeeping.
        """
        if self.memory is None:
            return
        store = getattr(self.memory, "store", None) or self.memory
        if store is None or not hasattr(store, "add_artifact"):
            return
        path = str(artifact.get("path") or "")
        if not path:
            return
        try:
            from pathlib import Path

            size = Path(path).stat().st_size if Path(path).exists() else 0
        except OSError:
            size = 0
        try:
            record = store.add_artifact(
                str(artifact.get("kind") or "file"),
                path=path,
                label=str(artifact.get("label") or "")[:200],
                mission_id=ctx.mission_id if ctx else None,
                meta={"tool": tool.name, "size": size, "session_id": ctx.session_id if ctx else None},
            )
            artifact["id"] = record.id
            artifact["size"] = size
        except Exception as exc:  # noqa: BLE001 - bookkeeping must not break a tool
            log.debug("could not register artifact %s: %s", path, exc)

    def _publish_blocked(self, tool: Tool, args: dict[str, Any], reason: str, ctx: ToolContext | None) -> None:
        self.bus.publish(
            EventKind.TOOL_FINISHED,
            {"tool": tool.name, "ok": False, "blocked": True, "error": reason, "args": redact_obj(args)},
            session_id=ctx.session_id if ctx else None,
            mission_id=ctx.mission_id if ctx else None,
        )


def _ephemeral_context(registry: ToolRegistry) -> ToolContext:
    """Context for tools invoked outside a mission (e.g. from the tools panel)."""
    from arc.security.policy import SecurityPolicy as _Policy

    return ToolContext(
        settings=registry.settings,
        policy=registry.policy or _Policy(registry.settings),
        bus=registry.bus,
        memory=registry.memory,
        approvals=registry.approvals,
        llm=registry.llm,
        scheduler=getattr(registry, "scheduler", None),
        artifacts_dir=registry.settings.artifacts_dir,
    )


__all__ = ["ToolRegistry", "InvocationRecord", "ToolStats"]