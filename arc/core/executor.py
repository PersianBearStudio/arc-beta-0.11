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
import time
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
    #: How the run ended when the model drove it: "finish" | "give_up" | "budget" | "".
    stop_kind: str = ""
    #: The model's own closing words, when it chose to finish.
    answer: str = ""
    #: Reasoning produced while driving the run (decide / verify), in order.
    reasoning: list[dict[str, str]] = field(default_factory=list)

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
            "stop_kind": self.stop_kind,
            "answer": self.answer,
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
        self._pending_reasoning: list[dict[str, str]] = []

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

    async def execute_adaptive(
        self,
        *,
        goal: str,
        tool_catalog: list[dict[str, Any]],
        constraints: Sequence[str] = (),
        observation: str = "",
        memory: str = "",
        role: str = "reasoning",
        next_task_id: Callable[[int, "TaskSpec"], str] | None = None,
        max_steps: int | None = None,
    ) -> ExecutionResult:
        """Run the goal as a loop the model drives, one real step at a time.

        This is the alternative to :meth:`run`. Instead of executing a graph drawn
        before the first observation, the model is asked what to do next using the
        *actual* results so far. A step that fails informs the next decision rather
        than cancelling work that had not been attempted yet.

        The loop still cannot exceed the mission budget, and it stops immediately on
        cancellation. Every decision is persisted as a task row, so the transcript
        stays a truthful record even though the plan was never known in advance.
        """
        from arc.core import decision as dec
        from arc.core.planner import TaskSpec  # local: avoids a cycle at import time

        result = ExecutionResult()
        if self.llm is None:
            result.stopped_reason = "no model is available to decide what to do"
            result.stop_kind = "give_up"
            return result

        limit = max_steps or max(1, self.budget.max_tool_calls)
        steps: list[dict[str, Any]] = []
        repeated = 0
        failure = ""

        while len(steps) < limit:
            if getattr(self.ctx, "cancel_event", None) is not None and self.ctx.cancel_event.is_set():
                result.cancelled = True
                result.stopped_reason = "cancelled"
                result.stop_kind = "cancelled"
                break
            try:
                self.budget.check()
            except BudgetExhausted as exc:
                result.budget_exhausted = True
                result.stopped_reason = str(exc)
                result.stop_kind = "budget"
                break

            action, raw = await dec.decide(
                self.llm,
                goal=goal,
                tools=tool_catalog,
                steps=steps,
                observation=observation,
                memory=memory,
                constraints=list(constraints),
                failure=failure,
                role=role,
                session_id=getattr(self.ctx, "session_id", None),
            )
            self._account(raw)
            if getattr(raw, "reasoning", ""):
                self._emit_reasoning(raw.reasoning, "decide", step=len(result.outcomes))
                result.reasoning.append(
                    {"phase": "decide", "text": raw.reasoning[:4_000], "step": len(result.outcomes)}
                )

            if action.kind == "finish":
                result.stop_kind = "finish"
                result.answer = action.answer
                break
            if action.kind == "give_up":
                result.stop_kind = "give_up"
                result.stopped_reason = action.reason or "the agent could not complete the goal"
                break
            if not action.is_action:
                # Unparseable reply: one retry, then a truthful stop rather than a
                # silent hang or an invented step.
                if action.invalid and repeated < 1:
                    repeated += 1
                    continue
                result.stop_kind = "give_up"
                result.stopped_reason = "the model did not choose a usable next action"
                break

            # A model that repeats the same call is stuck — whether it failed or
            # already succeeded. Make it aware of that before it burns the budget.
            signature = action.signature()
            history = [step.get("signature") for step in steps]
            repeats = history.count(signature)
            if repeats:
                self.budget.iterations += 1  # count the nudge against the loop guard
                failed_before = any(
                    step.get("signature") == signature and step.get("status") != TaskStatus.DONE.value
                    for step in steps
                )
                if failed_before:
                    failure = (
                        "You already tried exactly this action and it did not succeed. "
                        "Look at the error and change something about the approach."
                    )
                    if repeats >= 2:
                        result.stop_kind = "give_up"
                        result.stopped_reason = "the agent kept repeating a failing action"
                        break
                else:
                    failure = (
                        "You already ran exactly this action and it succeeded. Repeating it "
                        "changes nothing. Take a different step, or call finish if the goal is met."
                    )
                    if repeats >= 2:
                        result.stop_kind = "give_up"
                        result.stopped_reason = "the agent kept repeating an action that already succeeded"
                        break
                continue

            spec = TaskSpec(
                title=action.why or f"{action.tool}",
                description=action.why,
                tool=action.tool,
                args=dict(action.args),
            )
            index = len(steps)
            task_id = next_task_id(index, spec) if next_task_id else f"arc-{self.mission_id}-{index}"
            self._emit_task(task_id, spec, TaskStatus.RUNNING, args=spec.args)
            self._persist(task_id, {"status": TaskStatus.RUNNING.value})

            outcome = await self._run_step(index, spec, task_id, goal)
            result.outcomes.append(outcome)
            if self._pending_reasoning:
                result.reasoning.extend(self._pending_reasoning)
                self._pending_reasoning.clear()
            self._remember(outcome)

            steps.append(
                {
                    "tool": spec.tool,
                    "args": spec.args,
                    "status": outcome.status,
                    "result": outcome.result,
                    "error": outcome.error,
                    "signature": signature,
                }
            )
            failure = (
                f"{spec.tool} failed: {outcome.error}"
                if outcome.error
                else ""
            )

        if not result.stop_kind:
            result.stop_kind = "budget"
            if not result.stopped_reason:
                result.stopped_reason = "the step limit was reached"
        return result

    async def execute_native(
        self,
        *,
        goal: str,
        tool_specs: Sequence[Any],
        constraints: Sequence[str] = (),
        observation: str = "",
        memory: str = "",
        role: str = "reasoning",
        next_task_id: Callable[[int, TaskSpec], str] | None = None,
        max_steps: int | None = None,
        plan: Any = None,
    ) -> ExecutionResult:
        """Run the goal as a native tool-calling conversation (OpenCode style).

        The model sees the goal, the tools as real function schemas and the plan as a
        todo list. It calls tools directly; each real result is appended to the
        conversation and the model decides what to do next. There is no JSON-in-text
        protocol and no per-step verifier call: one model call per step, and the model
        stops by answering without a tool call.
        """
        from arc.llm.types import ChatResult

        result = ExecutionResult()
        if self.llm is None:
            result.stopped_reason = "no model is available to decide what to do"
            result.stop_kind = "give_up"
            return result

        limit = max_steps or max(1, self.budget.max_tool_calls)
        todo: list[dict[str, Any]] = []
        for task in getattr(plan, "tasks", None) or []:
            todo.append({"title": task.title, "tool": task.tool, "status": "pending"})

        messages: list[ChatMessage] = [
            ChatMessage.system(
                prompts.native_agent_system(
                    goal=goal,
                    constraints=constraints,
                    observation=observation,
                    memory=memory,
                    plan=plan,
                    todo=todo,
                )
            ),
            ChatMessage.user(f"Goal:\n{goal}"),
        ]
        steps: list[dict[str, Any]] = []
        signatures: list[str] = []
        todo_dirty = False

        while len(steps) < limit:
            if getattr(self.ctx, "cancel_event", None) is not None and self.ctx.cancel_event.is_set():
                result.cancelled = True
                result.stopped_reason = "cancelled"
                result.stop_kind = "cancelled"
                break
            try:
                self.budget.check()
            except BudgetExhausted as exc:
                result.budget_exhausted = True
                result.stopped_reason = str(exc)
                result.stop_kind = "budget"
                break

            text_parts: list[str] = []
            reasoning_parts: list[str] = []
            calls: list[Any] = []
            usage = None
            model_name = ""
            provider_name = ""
            try:
                async for chunk in self.llm.stream(
                    messages,
                    role=role,
                    tools=list(tool_specs),
                    temperature=0.2,
                    max_tokens=4_000,
                    reasoning_effort="high",
                    session_id=getattr(self.ctx, "session_id", None),
                    mission_id=self.mission_id,
                ):
                    if chunk.reasoning:
                        reasoning_parts.append(chunk.reasoning)
                        self._emit_reasoning(chunk.reasoning, "decide", step=len(steps))
                    if chunk.text:
                        text_parts.append(chunk.text)
                    if chunk.tool_call_delta is not None:
                        calls.append(chunk.tool_call_delta)
                    if chunk.usage is not None:
                        usage = chunk.usage
                    model_name = chunk.model or model_name
                    provider_name = chunk.provider or provider_name
                    if chunk.done:
                        break
            except Exception as exc:  # noqa: BLE001
                result.stopped_reason = f"the model call failed: {exc}"
                result.stop_kind = "give_up"
                break

            if usage is not None:
                self._spend_usage(
                    ChatResult(text="", usage=usage, model=model_name, provider=provider_name)
                )
            if reasoning_parts:
                result.reasoning.append(
                    {"phase": "decide", "text": "".join(reasoning_parts)[:4_000], "step": len(steps)}
                )

            text = "".join(text_parts).strip()
            if not calls:
                if text:
                    result.answer = text
                    result.stop_kind = "finish"
                else:
                    result.stop_kind = "give_up"
                    result.stopped_reason = "the model returned no action and no answer"
                break

            messages.append(ChatMessage.assistant(text, tool_calls=list(calls)))
            stop = False
            for call in calls:
                name = (call.name or "").strip()
                args = dict(call.arguments or {})
                signature = f"{name}:{json.dumps(args, sort_keys=True, default=str)}"
                repeats = signatures.count(signature)
                if repeats:
                    failed_before = any(
                        item.get("signature") == signature and item.get("status") != TaskStatus.DONE.value
                        for item in steps
                    )
                    if failed_before:
                        note = (
                            "You already tried exactly this action and it did not succeed. "
                            "Change the arguments or the approach."
                        )
                    else:
                        note = (
                            "You already ran exactly this action and it succeeded. Repeating it "
                            "changes nothing — take a different step or finish with your report."
                        )
                    messages.append(ChatMessage.tool(call.id, f"NOT RUN: {note}", name=name))
                    if repeats >= 2:
                        result.stop_kind = "give_up"
                        result.stopped_reason = "the agent kept repeating an action that already ran"
                        stop = True
                        break
                    continue

                index = len(steps)
                title = self._native_title(text, name, args, todo)
                description = text[:400] or f"{name} {json.dumps(args, ensure_ascii=False)[:200]}"
                spec = TaskSpec(title=title, description=description, tool=name, args=args)
                task_id = next_task_id(index, spec) if next_task_id else f"arc-{self.mission_id}-{index}"
                self._emit_task(task_id, spec, TaskStatus.RUNNING, args=args)
                self._persist(task_id, {"status": TaskStatus.RUNNING.value})
                started = time.perf_counter()
                self.budget.iterations += 1
                try:
                    text_out, error, artifacts, data = await self._run_tool(spec, task_id, args)
                except BudgetExhausted as exc:
                    result.budget_exhausted = True
                    result.stopped_reason = str(exc)
                    result.stop_kind = "budget"
                    stop = True
                    break
                duration_ms = (time.perf_counter() - started) * 1000
                status = TaskStatus.DONE if error is None else TaskStatus.FAILED
                outcome = StepOutcome(
                    index=index,
                    task_id=task_id,
                    title=title,
                    tool=name,
                    status=status.value,
                    result=truncate(text_out, 8_000),
                    error=error,
                    duration_ms=duration_ms,
                    artifacts=artifacts,
                    attempts=1,
                    args=redact_obj(args),
                    description=description,
                )
                result.outcomes.append(outcome)
                self._results[index] = _reference_namespace(data, artifacts, text_out)
                self._persist(
                    task_id,
                    {
                        "status": status.value,
                        "result": truncate(text_out, 8_000),
                        "error": error,
                        "artifacts": artifacts,
                        "attempts": 1,
                    },
                )
                self._emit_task(
                    task_id, spec, status, result=outcome.result, error=error,
                    duration_ms=duration_ms, args=args,
                )
                self._remember(outcome)
                signatures.append(signature)
                steps.append(
                    {
                        "tool": name,
                        "args": args,
                        "status": status.value,
                        "result": outcome.result,
                        "error": error,
                        "signature": signature,
                    }
                )
                if self._advance_todo(todo, name, title, status):
                    todo_dirty = True
                tool_content = outcome.result if error is None else f"ERROR: {error}\n{outcome.result}"
                messages.append(ChatMessage.tool(call.id, truncate(tool_content, 8_000), name=name))
            if stop:
                break
            if todo_dirty and todo:
                messages.append(ChatMessage.user(self._todo_block(todo)))
                todo_dirty = False

        if not result.stop_kind:
            result.stop_kind = "budget"
            if not result.stopped_reason:
                result.stopped_reason = "the step limit was reached"
        return result

    def _spend_usage(self, result: Any) -> None:
        usage = getattr(result, "usage", None)
        if usage is None:
            return
        if self.on_usage is not None:
            try:
                self.on_usage(result)
                return
            except Exception:  # noqa: BLE001
                pass
        try:
            self.budget.spend(tokens_in=usage.prompt_tokens, tokens_out=usage.completion_tokens)
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _native_title(text: str, name: str, args: dict[str, Any], todo: list[dict[str, Any]]) -> str:
        for item in todo:
            if item.get("status") == "pending" and item.get("tool") == name:
                return str(item.get("title") or name)
        first = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
        if first:
            return truncate(first, 90)
        short = json.dumps(args, ensure_ascii=False, default=str)
        return truncate(f"{name} {short}", 90)

    @staticmethod
    def _advance_todo(todo: list[dict[str, Any]], name: str, title: str, status: TaskStatus) -> bool:
        for item in todo:
            if item.get("status") != "pending":
                continue
            if item.get("title") == title or item.get("tool") == name:
                item["status"] = "done" if status == TaskStatus.DONE else "failed"
                return True
        return False

    @staticmethod
    def _todo_block(todo: list[dict[str, Any]]) -> str:
        lines = ["Plan progress (todo list):"]
        for index, item in enumerate(todo):
            lines.append(f"{index + 1}. [{item.get('status', 'pending')}] {item.get('title', '')}")
        return "\n".join(lines)


    def _account(self, raw: Any) -> None:
        """Charge one model call against the budget and the caller's meter."""
        usage = getattr(raw, "usage", None)
        if usage is None:
            return
        if self.on_usage is not None:
            try:
                self.on_usage(raw)
                return
            except Exception:  # noqa: BLE001
                pass
        try:
            self.budget.spend(
                tokens_in=usage.prompt_tokens, tokens_out=usage.completion_tokens
            )
        except Exception:  # noqa: BLE001
            pass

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
                if verdict.reasoning:
                    self._emit_reasoning(verdict.reasoning, "verify", step=index)
                    self._pending_reasoning.append(
                        {"phase": "verify", "text": verdict.reasoning[:4_000], "step": index}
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
            )
        except Exception as exc:  # noqa: BLE001
            return "", f"reasoning step failed: {exc}"
        if self.on_usage is not None:
            try:
                self.on_usage(result)
            except Exception:  # noqa: BLE001
                pass
        else:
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

    def _emit_reasoning(self, text: str, phase: str, step: int | None = None) -> None:
        if self.bus is None or not text:
            return
        try:
            payload: dict[str, Any] = {"text": text, "phase": phase}
            if step is not None:
                payload["step"] = step
            self.bus.publish(
                EventKind.REASONING,
                payload,
                mission_id=self.mission_id,
                session_id=self.ctx.session_id,
            )
        except Exception:  # noqa: BLE001
            pass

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
