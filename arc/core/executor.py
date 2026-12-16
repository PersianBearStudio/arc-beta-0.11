"""Execute: run the task graph, respecting dependencies, retries and budgets.

Scheduling is deliberate rather than clever: deterministic order, one step at a
time. Parallelism would make UI Automation and filesystem mutations race each
other, and the wall-clock saved is not worth the debugging cost.

Every step transition is persisted before the next step starts, so a crash mid-
mission leaves a truthful record that :meth:`Kernel.resume` can pick up.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from arc.core import prompts
from arc.core.planner import TaskSpec
from arc.core.router import Budget
from arc.errors import BudgetExhausted
from arc.llm.types import ChatMessage
from arc.logging_setup import get_logger
from arc.security.redaction import redact_obj
from arc.tools.base import ToolContext, ToolResult
from arc.types import EventKind, TaskStatus
from arc.util import truncate

log = get_logger(__name__)

#: Tool failures that are worth one blind retry (the cause is transient).
_TRANSIENT_MARKERS = ("timeout", "timed out", "temporarily", "connection", "busy", "locked")

#: Failures that usually mean the arguments were wrong, so one repair attempt can fix them.
_BAD_ARG_MARKERS = (
    "not found",
    "no control",
    "invalid",
    "missing",
    "requires",
    "must be",
    "should be",
    "expected",
    "could not be resolved",
    "does not exist",
    "unknown argument",
    "unrecognized",
    "no such",
)

#: A reference to an earlier step's output, e.g. {{0.result.path}}.
_REFERENCE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


class UnresolvedReference(Exception):
    """A step citation that points at nothing; the step fails with a clear message."""

    def __init__(self, token: str) -> None:
        super().__init__(token)
        self.token = token


def _normalize_ref(token: str) -> str:
    """Accept 0.result.path, step0.path, steps[0].result.path and friends."""
    text = token.strip().replace("[", ".").replace("]", "")
    text = re.sub(r"^(steps?|tasks?)\.", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^(steps?|tasks?)(\d+)", r"\2", text, flags=re.IGNORECASE)
    return text.strip(".")


def _lookup(namespaces: dict[int, dict[str, Any]], path: str) -> tuple[bool, Any]:
    parts = [part for part in _normalize_ref(path).split(".") if part]
    if not parts:
        return False, None
    try:
        index = int(parts[0])
    except ValueError:
        return False, None
    node: Any = namespaces.get(index)
    if node is None:
        return False, None
    for part in parts[1:]:
        if isinstance(node, list):
            if not part.isdigit() or int(part) >= len(node):
                return False, None
            node = node[int(part)]
        elif isinstance(node, dict):
            if part not in node:
                return False, None
            node = node[part]
        else:
            return False, None
    return True, node


def _reference_namespace(
    data: Any, artifacts: list[dict[str, Any]], output: str
) -> dict[str, Any]:
    """What a later step may cite about this one."""
    namespace: dict[str, Any] = dict(data) if isinstance(data, dict) else {}
    namespace["result"] = dict(data) if isinstance(data, dict) else {}
    namespace["data"] = data
    namespace["artifacts"] = list(artifacts or [])
    namespace["output"] = output
    if "path" not in namespace and artifacts:
        first = artifacts[0]
        if isinstance(first, dict) and first.get("path"):
            namespace["path"] = first["path"]
    return namespace


def resolve_refs(value: Any, namespaces: dict[int, dict[str, Any]]) -> Any:
    """Replace ``{{INDEX.field}}`` with a value an earlier step actually produced.

    Examples that now work: ``{{0.result.path}}`` (a screenshot's file), \
    ``{{1.result.best}}`` (an element from ui_find), ``{{2.artifacts.0.path}}``. The
    synonyms ``step0`` / ``steps[0]`` are accepted. A token that cannot be resolved
    raises, so the step fails with an explanation instead of acting on a literal string.
    """
    if isinstance(value, str):
        whole = _REFERENCE.fullmatch(value.strip())
        if whole is not None:
            found, resolved = _lookup(namespaces, whole.group(1))
            if not found:
                raise UnresolvedReference(value.strip())
            return resolved

        def replace(match: re.Match[str]) -> str:
            found, resolved = _lookup(namespaces, match.group(1))
            if not found:
                raise UnresolvedReference(match.group(0))
            return str(resolved)

        return _REFERENCE.sub(replace, value)
    if isinstance(value, dict):
        return {key: resolve_refs(item, namespaces) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_refs(item, namespaces) for item in value]
    return value


@dataclass(slots=True)
class StepOutcome:
    index: int
    task_id: str
    title: str
    tool: str | None
    status: str
    result: str = ""
    error: str | None = None
    duration_ms: float = 0.0
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    attempts: int = 0
    evidence: str = ""
    verified: bool | None = None
    #: The exact arguments the step ran with, so a reloaded transcript still shows
    #: what the agent actually did — not a paraphrase.
    args: dict[str, Any] = field(default_factory=dict)
    description: str = ""

    @property
    def ok(self) -> bool:
        return self.status == TaskStatus.DONE.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "task_id": self.task_id,
            "title": self.title,
            "tool": self.tool,
            "status": self.status,
            "result": self.result,
            "error": self.error,
            "duration_ms": round(self.duration_ms, 1),
            "artifacts": self.artifacts,
            "attempts": self.attempts,
            "evidence": self.evidence,
            "verified": self.verified,
            "args": self.args,
            "description": self.description,
        }

    def for_verifier(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "tool": self.tool,
            "status": self.status,
            "result": self.result,
            "error": self.error,
            "acceptance": "",
        }


@dataclass(slots=True)
class ExecutionResult:
    outcomes: list[StepOutcome] = field(default_factory=list)
    stopped_reason: str = ""
    budget_exhausted: bool = False
    cancelled: bool = False

    @property
    def done_count(self) -> int:
        return sum(1 for outcome in self.outcomes if outcome.status == TaskStatus.DONE.value)

    @property
    def failed_count(self) -> int:
        return sum(1 for outcome in self.outcomes if outcome.status == TaskStatus.FAILED.value)

    @property
    def skipped_count(self) -> int:
        return sum(1 for outcome in self.outcomes if outcome.status == TaskStatus.SKIPPED.value)

    @property
    def all_done(self) -> bool:
        return bool(self.outcomes) and all(outcome.status == TaskStatus.DONE.value for outcome in self.outcomes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcomes": [outcome.to_dict() for outcome in self.outcomes],
            "stopped_reason": self.stopped_reason,
            "budget_exhausted": self.budget_exhausted,
            "cancelled": self.cancelled,
            "done": self.done_count,
            "failed": self.failed_count,
            "skipped": self.skipped_count,
        }


class Executor:
    """Runs a validated plan against the live tool registry."""

    def __init__(
        self,
        *,
        registry: Any,
        ctx: ToolContext,
        llm: Any,
        settings: Any,
        budget: Budget,
        mission_id: str,
        complexity: str = "moderate",
        bus: Any = None,
        persist: Callable[[str, dict[str, Any]], None] | None = None,
        on_usage: Callable[[Any], None] | None = None,
        max_attempts: int = 2,
        verify_steps: bool = True,
    ) -> None:
        self.registry = registry
        self.ctx = ctx
        self.llm = llm
        self.settings = settings
        self.budget = budget
        self.mission_id = mission_id
        self.complexity = complexity
        self.bus = bus
        self.persist = persist
        self.on_usage = on_usage
        self.max_attempts = max(1, max_attempts)
        self.verify_steps = verify_steps
        self._context_log: list[str] = []
        #: What each completed step produced, so later steps can cite it ({{N.field}}).
        self._results: dict[int, dict[str, Any]] = {}

    # ------------------------------------------------------------------

    async def run(
        self,
        specs: Sequence[TaskSpec],
        task_ids: Sequence[str],
        *,
        goal: str,
        existing_statuses: Sequence[str] | None = None,
    ) -> ExecutionResult:
        result = ExecutionResult()
        statuses = list(existing_statuses or ["pending"] * len(specs))
        outcomes: list[StepOutcome] = []

        for index, (spec, task_id, status) in enumerate(zip(specs, task_ids, statuses)):
            if status == TaskStatus.DONE.value:
                outcomes.append(
                    StepOutcome(
                        index=index, task_id=task_id, title=spec.title, tool=spec.tool,
                        status=TaskStatus.DONE.value, result="(completed earlier)",
                    )
                )

        pending = [
            index
            for index, status in enumerate(statuses)
            if status
            in {
                TaskStatus.PENDING.value,
                TaskStatus.READY.value,
                TaskStatus.RUNNING.value,
                TaskStatus.BLOCKED.value,
                TaskStatus.AWAITING_APPROVAL.value,
            }
        ]

        guard = 0
        while pending:
            guard += 1
            if guard > len(specs) * 4 + 8:
                result.stopped_reason = "scheduler made no progress (dependency cycle?)"
                break

            progressed = False
            for index in list(pending):
                spec = specs[index]
                dependency_state = self._dependency_state(spec, statuses)
                if dependency_state == "blocked":
                    continue
                if dependency_state == "unsatisfiable":
                    outcome = StepOutcome(
                        index=index, task_id=task_ids[index], title=spec.title, tool=spec.tool,
                        status=TaskStatus.SKIPPED.value,
                        error="a dependency failed, so this step cannot run",
                    )
                    statuses[index] = TaskStatus.SKIPPED.value
                    outcomes.append(outcome)
                    pending.remove(index)
                    self._emit_task(task_ids[index], spec, TaskStatus.SKIPPED,
                                    error=outcome.error)
                    progressed = True
                    continue

                try:
                    self.budget.check()
                except BudgetExhausted as exc:
                    result.stopped_reason = str(exc)
                    result.budget_exhausted = True
                    for remaining in pending:
                        outcomes.append(
                            StepOutcome(
                                index=remaining, task_id=task_ids[remaining],
                                title=specs[remaining].title, tool=specs[remaining].tool,
                                status=TaskStatus.SKIPPED.value, error="budget exhausted",
                            )
                        )
                    pending.clear()
                    break

                outcome = await self._run_step(index, spec, task_ids[index], goal)
                outcomes.append(outcome)
                statuses[index] = outcome.status
                pending.remove(index)
                progressed = True
                self._remember(outcome)
                if outcome.status == TaskStatus.FAILED.value:
                    # A failure taints everything downstream, but independent
                    # branches must still be allowed to run.
                    log.info("step %s failed: %s", index, outcome.error)

                if getattr(self.ctx, "cancel_event", None) is not None and self.ctx.cancel_event.is_set():
                    result.cancelled = True
                    result.stopped_reason = "cancelled"
                    pending.clear()
                    break

            if not progressed:
                for index in list(pending):
                    outcomes.append(
                        StepOutcome(
                            index=index, task_id=task_ids[index], title=specs[index].title,
                            tool=specs[index].tool, status=TaskStatus.SKIPPED.value,
                            error="could not be scheduled",
                        )
                    )
                    statuses[index] = TaskStatus.SKIPPED.value
                    pending.remove(index)
                break

        outcomes.sort(key=lambda item: item.index)
        result.outcomes = outcomes
        return result

    # ------------------------------------------------------------------

    def _dependency_state(self, spec: TaskSpec, statuses: Sequence[str]) -> str:
        if not spec.depends_on:
            return "ready"
        for dependency in spec.depends_on:
            if dependency < 0 or dependency >= len(statuses):
                return "unsatisfiable"
            status = statuses[dependency]
            if status in {TaskStatus.FAILED.value, TaskStatus.SKIPPED.value, TaskStatus.CANCELLED.value if hasattr(TaskStatus, "CANCELLED") else "cancelled"}:
                return "unsatisfiable"
            if status != TaskStatus.DONE.value:
                return "blocked"
        return "ready"

    async def _run_step(self, index: int, spec: TaskSpec, task_id: str, goal: str) -> StepOutcome:
        # Resolve {{N.field}} citations to real values from earlier steps before running.
        resolved_args: dict[str, Any] = dict(spec.args or {})
        resolve_error: str | None = None
        if not spec.is_reasoning:
            try:
                resolved_args = resolve_refs(spec.args or {}, self._results)
            except UnresolvedReference as exc:
                resolve_error = (
                    f"the step reference {exc.token} could not be resolved. Cite an earlier "
                    "step as {{INDEX.field}}, for example {{0.result.path}}."
                )
        if resolve_error is not None:
            # The model cited the wrong step number; let it repair the arguments from the
            # outputs that actually exist before giving up.
            repaired = await self._repair_args(spec, dict(spec.args or {}), resolve_error)
            if repaired is not None:
                resolved_args = repaired
                resolve_error = None
        self._emit_task(task_id, spec, TaskStatus.RUNNING, args=resolved_args)
        self._persist(task_id, {"status": TaskStatus.RUNNING.value})
        started = __import__("time").perf_counter()
        attempt = 0
        last_error: str | None = resolve_error
        result_text = ""
        artifacts: list[dict[str, Any]] = []
        data: dict[str, Any] = {}

        if resolve_error is None:
            while attempt < self.max_attempts:
                attempt += 1
                self.budget.iterations += 1
                if spec.is_reasoning:
                    result_text, last_error = await self._run_reasoning(spec, goal)
                else:
                    result_text, last_error, artifacts, data = await self._run_tool(
                        spec, task_id, resolved_args
                    )
                if last_error is None:
                    break
                if attempt >= self.max_attempts:
                    break
                if self._is_transient(last_error):
                    log.info("retrying step %s after a transient failure", index)
                    continue
                # Not transient: one bounded attempt to repair the arguments from the real
                # values earlier steps produced (wrong path, wrong field, bad reference).
                repaired = await self._repair_args(spec, resolved_args, last_error)
                if repaired is not None and repaired != resolved_args:
                    log.info("repaired arguments for step %s after: %s", index, last_error[:120])
                    resolved_args = repaired
                    continue
                break

        duration_ms = (__import__("time").perf_counter() - started) * 1000
        status = TaskStatus.DONE if last_error is None else TaskStatus.FAILED
        evidence = ""
        verified: bool | None = None

        if status == TaskStatus.FAILED and self.verify_steps:
            try:
                from arc.core.verifier import verify_step

                verdict = await verify_step(
                    self.llm,
                    goal=goal,
                    step={
                        "title": spec.title,
                        "description": spec.description,
                        "tool": spec.tool,
                        "acceptance": spec.acceptance,
                        "result": result_text,
                        "error": last_error,
                    },
                    role="fast",
                    use_model=self.llm is not None,
                    session_id=self.ctx.session_id,
                )
                verified = verdict.ok
                if verdict.reason:
                    evidence = verdict.reason
                if verdict.fix:
                    evidence += f" | suggested fix: {verdict.fix}"
            except Exception as exc:  # noqa: BLE001
                log.debug("step verification error: %s", exc)

        outcome = StepOutcome(
            index=index,
            task_id=task_id,
            title=spec.title,
            tool=spec.tool,
            status=status.value,
            result=truncate(result_text, 8_000),
            error=last_error,
            duration_ms=duration_ms,
            artifacts=artifacts,
            attempts=attempt,
            evidence=evidence,
            verified=verified,
            args=redact_obj(resolved_args),
            description=spec.description,
        )
        # Remember what this step produced so later steps can cite it.
        self._results[index] = _reference_namespace(data, artifacts, result_text)
        update: dict[str, Any] = {
            "status": status.value,
            "result": truncate(result_text, 8_000),
            "error": last_error,
            "evidence": evidence,
            "artifacts": artifacts,
            "attempts": attempt,
        }
        self._persist(task_id, update)
        self._emit_task(
            task_id, spec, status,
            result=outcome.result, error=last_error, duration_ms=duration_ms,
            args=resolved_args,
        )
        return outcome

    async def _run_tool(
        self, spec: TaskSpec, task_id: str, args: dict[str, Any]
    ) -> tuple[str, str | None, list[dict[str, Any]], dict[str, Any]]:
        self.ctx.task_id = task_id
        self.budget.spend_tool()
        try:
            result: ToolResult = await self.registry.invoke(
                spec.tool or "", args, ctx=self.ctx
            )
        except BudgetExhausted:
            raise
        except Exception as exc:  # noqa: BLE001
            return "", f"{type(exc).__name__}: {exc}", [], {}
        text = result.for_model()
        payload = dict(result.data or {})
        if result.ok:
            return text, None, list(result.artifacts), payload
        blocked = payload.get("blocked")
        if blocked:
            # A policy refusal is not a transient error; say so plainly.
            return text, f"blocked: {result.error}", list(result.artifacts), payload
        return text, result.error or "tool failed", list(result.artifacts), payload

    async def _run_reasoning(self, spec: TaskSpec, goal: str) -> tuple[str, str | None]:
        if self.llm is None:
            return "", "no model is available for a reasoning step"
        body = [
            f"Mission goal:\n{goal}",
            "Completed steps so far:\n" + ("\n".join(self._context_log[-6:]) or "(none)"),
            f"Your step:\n{spec.title}\n{spec.description}",
            f"Expected output:\n{spec.acceptance or 'a concise, concrete result'}",
        ]
        messages = [
            ChatMessage.system(prompts.EXECUTE_STEP_SYSTEM),
            ChatMessage.user("\n\n".join(body)),
        ]
        try:
            result = await self.llm.chat(
                messages,
                role="fast" if self.complexity == "simple" else "reasoning",
                temperature=0.2,
                max_tokens=1_200,
                session_id=self.ctx.session_id,
                mission_id=self.mission_id,
                reasoning_effort="low" if self.complexity == "simple" else "high",
            )
        except Exception as exc:  # noqa: BLE001
            return "", f"reasoning step failed: {exc}"
        if self.on_usage is not None:
            try:
                self.on_usage(result)
            except Exception:  # noqa: BLE001
                pass
        self.budget.spend(
            tokens_in=result.usage.prompt_tokens, tokens_out=result.usage.completion_tokens
        )
        text = result.text.strip()
        if not text:
            return "", "the reasoning step produced no output"
        return text, None

    # ------------------------------------------------------------------

    def _remember(self, outcome: StepOutcome) -> None:
        line = f"- {outcome.title}: {outcome.status}"
        if outcome.result:
            line += f" — {truncate(outcome.result, 300)}"
        if outcome.error:
            line += f" (error: {truncate(outcome.error, 200)})"
        self._context_log.append(line)

    def _is_transient(self, error: str) -> bool:
        lowered = error.casefold()
        return any(marker in lowered for marker in _TRANSIENT_MARKERS)

    def _looks_like_bad_args(self, error: str) -> bool:
        lowered = (error or "").casefold()
        if any(marker in lowered for marker in ("blocked", "not approved", "permission", "timeout")):
            return False
        return any(marker in lowered for marker in _BAD_ARG_MARKERS)

    async def _repair_args(
        self, spec: TaskSpec, args: dict[str, Any], error: str
    ) -> dict[str, Any] | None:
        """One bounded attempt to fix a failed tool call's arguments.

        The model sees the tool schema, the arguments that failed, the error, and the real
        values earlier steps produced, then returns corrected arguments. This turns
        ``image not found: {{0.result.path}}`` or a wrong field name into a working retry
        instead of a dead mission.
        """
        if self.llm is None or not spec.tool or not self._looks_like_bad_args(error):
            return None
        try:
            tool = self.registry.require(spec.tool)
        except Exception:  # noqa: BLE001
            return None
        schema = getattr(tool, "parameters", {}) or {}
        context = {
            "tool": spec.tool,
            "description": str(getattr(tool, "description", ""))[:400],
            "schema": schema,
            "current_arguments": args,
            "error": error,
            "previous_step_outputs": {str(key): value for key, value in self._results.items()},
        }
        messages = [
            ChatMessage.system(
                "You fix one failed tool call. Return ONLY a JSON object of corrected "
                "arguments that match the tool schema. Use data from previous_step_outputs "
                "directly; if you cite a step, use {{INDEX.field}} exactly. No prose."
            ),
            ChatMessage.user(json.dumps(context, ensure_ascii=False, default=str)[:9000]),
        ]
        try:
            parsed, result = await self.llm.complete_json(
                messages,
                role="fast",
                temperature=0.0,
                max_tokens=900,
                session_id=getattr(self.ctx, "session_id", None),
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("argument repair call failed: %s", exc)
            return None
        if not isinstance(parsed, dict) or not parsed:
            return None
        properties = schema.get("properties") if isinstance(schema, dict) else None
        if isinstance(properties, dict) and properties:
            parsed = {key: value for key, value in parsed.items() if key in properties}
        if not parsed:
            return None
        try:
            parsed = resolve_refs(parsed, self._results)
        except UnresolvedReference:
            return None
        if self.on_usage is not None:
            try:
                self.on_usage(result)
            except Exception:  # noqa: BLE001
                pass
        try:
            self.budget.spend(
                tokens_in=result.usage.prompt_tokens,
                tokens_out=result.usage.completion_tokens,
            )
        except Exception:  # noqa: BLE001
            pass
        return parsed

    def _persist(self, task_id: str, fields: dict[str, Any]) -> None:
        if self.persist is None:
            return
        try:
            self.persist(task_id, fields)
        except Exception as exc:  # noqa: BLE001
            log.warning("failed to persist task %s: %s", task_id, exc)

    def _emit_task(
        self,
        task_id: str,
        spec: TaskSpec,
        status: TaskStatus,
        *,
        result: str = "",
        error: str | None = None,
        duration_ms: float = 0.0,
        args: dict[str, Any] | None = None,
    ) -> None:
        if self.bus is None:
            return
        try:
            self.bus.publish(
                EventKind.TASK_UPDATED,
                {
                    "task_id": task_id,
                    "title": spec.title,
                    "description": spec.description,
                    "tool": spec.tool,
                    "args": redact_obj(args if args is not None else (spec.args or {})),
                    "acceptance": spec.acceptance,
                    "status": status.value,
                    "result": truncate(result, 1_200),
                    "error": error,
                    "duration_ms": round(duration_ms, 1),
                },
                mission_id=self.mission_id,
                session_id=self.ctx.session_id,
            )
        except Exception:  # noqa: BLE001
            pass


__all__ = ["Executor", "StepOutcome", "ExecutionResult"]