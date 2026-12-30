"""Plan: turn a goal into a validated, executable task graph.

The planner's job is not to be creative — it is to be **correct**. A plan is only
accepted when every step names a real tool, every argument satisfies that tool's
schema, and every dependency points at an earlier step. Anything else is rejected
with the specific problems, and the kernel gets one chance to replan with that
feedback. Guessing is not an option the kernel has.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from arc.core import prompts
from arc.llm.json_utils import coerce_list, coerce_str, extract_json_object
from arc.llm.types import ChatMessage
from arc.logging_setup import get_logger
from arc.tools.validate import coerce_scalars, validate

log = get_logger(__name__)

MAX_ARGS_CHARS = 4_000

#: A thinking model can trickle reasoning for minutes on a long planning prompt.
#: Cap the streamed plan attempt; past this the planner switches to the fast
#: no-thinking path so the mission never stalls in "planning" for the user.
PLAN_STREAM_TIMEOUT_S = 60.0


@dataclass(slots=True)
class TaskSpec:
    title: str
    description: str = ""
    tool: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    depends_on: list[int] = field(default_factory=list)
    acceptance: str = ""

    @property
    def is_reasoning(self) -> bool:
        return not self.tool

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "description": self.description,
            "tool": self.tool,
            "args": self.args,
            "depends_on": self.depends_on,
            "acceptance": self.acceptance,
        }


@dataclass(slots=True)
class Plan:
    tasks: list[TaskSpec] = field(default_factory=list)
    rationale: str = ""
    success_criteria: str = ""
    raw: dict[str, Any] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    #: The model's own reasoning, when the deployment exposes it.
    reasoning: str = ""

    @property
    def is_empty(self) -> bool:
        return not self.tasks

    def to_dict(self) -> dict[str, Any]:
        return {
            "rationale": self.rationale,
            "success_criteria": self.success_criteria,
            "tasks": [task.to_dict() for task in self.tasks],
        }


async def plan(
    llm: Any,
    *,
    goal: str,
    constraints: Sequence[str] = (),
    observation: dict[str, Any] | None = None,
    tools: list[dict[str, str]] | None = None,
    memory_text: str = "",
    strategies: str = "",
    max_tasks: int = 8,
    role: str = "reasoning",
    conversation: list[tuple[str, str]] | None = None,
    problems: Sequence[str] = (),
    session_id: str | None = None,
    cursor_mode: bool = False,
    on_reasoning: Callable[[str], None] | None = None,
    skip_stream: bool = False,
) -> Plan:
    """Ask the model for a plan and validate it. Raises on unusable output.

    The plan call streams first so the model's thinking is forwarded live while it
    designs the steps; the collected text is parsed as JSON. When streaming yields
    nothing usable, the escalating JSON call is used as a fallback.
    """
    from arc.errors import PlanInvalid

    if llm is None:
        raise PlanInvalid(["no model is available to plan with"])

    tool_list = tools or []
    system = prompts.PLAN_SYSTEM.replace("{max_tasks}", str(max(1, max_tasks)))
    if cursor_mode:
        system = system + prompts.CURSOR_MODE
    sections: list[str] = [system]
    if observation:
        sections.append(prompts.observation_block(observation))
    if memory_text:
        sections.append(prompts.memory_block(memory_text))
    if strategies:
        sections.append(strategies)
    if conversation:
        sections.append(prompts.conversation_block(conversation))
    sections.append(f"Mission goal:\n{goal}")
    if constraints:
        sections.append("Constraints the user stated:\n" + "\n".join(f"- {item}" for item in constraints))
    sections.append("Available tools (schema summaries):\n" + _render_tools(tool_list))
    if problems:
        sections.append(
            "Your previous plan was rejected for these reasons. Fix them:\n"
            + "\n".join(f"- {problem}" for problem in problems)
        )

    messages = [ChatMessage.system(sections[0]), ChatMessage.user("\n\n".join(sections[1:]))]

    streamed_reasoning = False

    def _forward(chunk: str) -> None:
        nonlocal streamed_reasoning
        streamed_reasoning = True
        if on_reasoning is not None:
            on_reasoning(chunk)

    # _skip_stream: the kernel's retry after a rejected plan goes straight to the
    # fast path — a second slow thinking attempt has already proven not worth it.
    async def _collect_stream() -> tuple[str, str]:
        collected: list[str] = []
        reasoning_parts: list[str] = []
        async for chunk in llm.stream(
            messages, role=role, temperature=0.1, max_tokens=3_000, session_id=session_id
        ):
            if chunk.done:
                break
            if chunk.reasoning:
                reasoning_parts.append(chunk.reasoning)
                _forward(chunk.reasoning)
            if chunk.text:
                collected.append(chunk.text)
        return "".join(collected), "".join(reasoning_parts)

    try:
        if skip_stream:
            raise TimeoutError("skipping the streamed attempt for this retry")
        raw_text, streamed_reason_text = await asyncio.wait_for(
            _collect_stream(), timeout=PLAN_STREAM_TIMEOUT_S
        )
        parsed = extract_json_object(raw_text)
        if parsed is not None:
            plan_obj = parse_plan(parsed, raw=raw_text)
            plan_obj.reasoning = streamed_reason_text[:4_000]
            validate_plan(plan_obj, tool_list, max_tasks=max_tasks)
            return plan_obj
        log.debug("streaming plan produced no JSON (%s chars); falling back", len(raw_text))
    except PlanInvalid:
        raise
    except (asyncio.TimeoutError, TimeoutError):
        log.warning(
            "planning stream exceeded %.0fs; retrying without hidden reasoning", PLAN_STREAM_TIMEOUT_S
        )
    except Exception as exc:  # noqa: BLE001
        log.debug("streaming plan failed (%s); falling back to the fast path", exc)

    # Fast path: no hidden reasoning, a direct JSON answer. On NVIDIA NIM this
    # switches the model's thinking off, so it returns in seconds instead of
    # spending the whole budget on invisible thought.
    try:
        result = await llm.chat(
            messages,
            role=role,
            temperature=0.1,
            max_tokens=2_400,
            reasoning_effort="none",
            session_id=session_id,
        )
    except Exception as exc:  # noqa: BLE001
        raise PlanInvalid(["the planner model is unreachable"], raw=str(exc)) from exc

    parsed = extract_json_object(result.text or "")
    if parsed is None:
        raise PlanInvalid(["the model did not return a JSON plan"], raw=result.text or "")

    plan_obj = parse_plan(parsed, raw=result.text or "")
    plan_obj.reasoning = (result.reasoning or "")[:4_000]
    if not streamed_reasoning and result.reasoning:
        _forward(result.reasoning)
    validate_plan(plan_obj, tool_list, max_tasks=max_tasks)
    return plan_obj


def parse_plan(payload: dict[str, Any], *, raw: str = "") -> Plan:
    tasks_raw = payload.get("tasks")
    if tasks_raw is None:
        tasks_raw = payload.get("steps")
    if not isinstance(tasks_raw, list):
        from arc.errors import PlanInvalid

        raise PlanInvalid(["plan has no 'tasks' array"], raw=raw)

    tasks: list[TaskSpec] = []
    for item in tasks_raw:
        if not isinstance(item, dict):
            continue
        title = coerce_str(item.get("title") or item.get("step") or "").strip()
        if not title:
            continue
        tool = coerce_str(item.get("tool") or "").strip()
        args = item.get("args") or item.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except json.JSONDecodeError:
                args = {"__raw__": args}
        if not isinstance(args, dict):
            args = {}
        depends = []
        for dependency in coerce_list(item.get("depends_on") or item.get("depends") or []):
            try:
                depends.append(int(dependency))
            except (TypeError, ValueError):
                continue
        tasks.append(
            TaskSpec(
                title=title[:200],
                description=coerce_str(item.get("description") or "")[:1_200],
                tool=tool or None,
                args={key: value for key, value in args.items() if key != "__raw__"},
                depends_on=depends,
                acceptance=coerce_str(item.get("acceptance") or "")[:400],
            )
        )

    return Plan(
        tasks=tasks,
        rationale=coerce_str(payload.get("rationale") or "")[:2_000],
        success_criteria=coerce_str(payload.get("success_criteria") or "")[:800],
        raw=payload,
    )


def validate_plan(plan_obj: Plan, tools: list[dict[str, str]], *, max_tasks: int = 24) -> None:
    """Raise :class:`PlanInvalid` if the plan cannot be executed as written."""
    from arc.errors import PlanInvalid

    problems: list[str] = []
    if not plan_obj.tasks:
        problems.append("the plan contains no tasks")
    if len(plan_obj.tasks) > max_tasks:
        problems.append(f"the plan has {len(plan_obj.tasks)} tasks but the limit is {max_tasks}")

    specs_by_name = {tool["name"]: tool for tool in tools}

    for index, task in enumerate(plan_obj.tasks):
        if task.tool:
            spec = specs_by_name.get(task.tool)
            if spec is None:
                problems.append(
                    f"task {index} ({task.title!r}) uses unknown tool {task.tool!r}; "
                    f"available: {', '.join(sorted(specs_by_name)[:25])}"
                )
                continue
            schema = spec.get("schema") or spec.get("parameters") or {}
            if isinstance(schema, dict) and schema:
                coerced = coerce_scalars(task.args, schema)
                task.args = coerced
                argument_problems = validate(coerced, schema, path=f"task[{index}].args")
                for problem in argument_problems:
                    problems.append(f"task {index} ({task.title!r}): {problem}")
            if len(json.dumps(task.args, ensure_ascii=False)) > MAX_ARGS_CHARS:
                problems.append(f"task {index} has oversized arguments")
        for dependency in task.depends_on:
            if dependency < 0 or dependency >= index:
                problems.append(
                    f"task {index} depends on task {dependency}, which is not an earlier task"
                )

    if problems:
        plan_obj.problems = problems
        raise PlanInvalid(problems)


def _render_tools(tools: list[dict[str, str]]) -> str:
    lines: list[str] = []
    for tool in tools:
        schema = tool.get("schema") or {}
        properties = (schema.get("properties") or {}) if isinstance(schema, dict) else {}
        required = schema.get("required") or [] if isinstance(schema, dict) else []
        rendered_args = []
        for name, prop in properties.items():
            marker = "*" if name in required else ""
            kind = prop.get("type", "any")
            if "enum" in prop:
                kind = "|".join(str(item) for item in prop["enum"])
            rendered_args.append(f"{name}{marker}:{kind}")
        args_text = ", ".join(rendered_args) if rendered_args else "no arguments"
        lines.append(f"- {tool['name']}({args_text}) — {tool.get('description', '')[:64]}")
    return "\n".join(lines)


def build_tool_catalog(registry: Any) -> list[dict[str, Any]]:
    """Compact, schema-bearing tool catalogue for prompts."""
    catalog: list[dict[str, Any]] = []
    for spec in registry.specs():
        catalog.append(
            {
                "name": spec.name,
                "description": spec.description,
                "schema": spec.parameters,
            }
        )
    return catalog


__all__ = [
    "TaskSpec",
    "Plan",
    "plan",
    "parse_plan",
    "validate_plan",
    "build_tool_catalog",
    "MAX_ARGS_CHARS",
]