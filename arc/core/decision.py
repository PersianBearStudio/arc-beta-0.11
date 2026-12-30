"""Decide: let the model choose the next action from what actually happened.

Why this exists
---------------
The planner produced a complete task graph *before* anything ran. That is efficient
for work you can predict and fatal for work you cannot: a GUI automation run cannot
know what controls exist until it looks. When step 3 of a ten-step plan guessed a
parameter wrong, the executor skipped steps 4 through 10 as "dependency failed" —
work that would have succeeded had the agent simply looked at the result first.

This module replaces prediction with a loop:

    look at the goal, the tools, and everything done so far
        -> the model picks ONE next action
        -> it runs
        -> its real result is appended to the transcript
        -> repeat

The model still cannot do anything the registry does not expose, and the loop is
still bounded by the mission budget. What changes is who chooses: not a script
written before the first observation, but the model reading the latest evidence.

A decision is always one of:

* ``act``    — call one tool with arguments that satisfy its schema,
* ``finish`` — the goal is met; stop and report,
* ``give_up``— it cannot be done; explain why so the user can unblock it.

Nothing else is accepted, so a confused model cannot invent a third kind of move.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from arc.llm.types import ChatMessage
from arc.logging_setup import get_logger
from arc.util import truncate

log = get_logger(__name__)

#: How many finished actions to describe in full. Older ones are summarised, so the
#: prompt grows with the *shape* of the work, not with an unbounded transcript.
RECENT_FULL = 6

DECIDE_SYSTEM = """You are the acting half of an autonomous agent. You are given a goal, the tools \
you may use, and a transcript of what has already happened. Choose exactly ONE next action.

Reply with a single JSON object and nothing else:

  {"action": "act", "tool": "<tool name>", "args": {...}, "why": "<one short sentence>"}
  {"action": "finish", "answer": "<what you accomplished, for the user>"}
  {"action": "give_up", "reason": "<the concrete blocker>"}

Rules that matter:
- ONE step per reply. After it runs you will see its real result and decide again.
- Arguments MUST satisfy the tool's schema exactly: required keys present, correct types.
- Read the transcript before acting. If a previous action already produced the value
  you need, use it directly rather than repeating the call.
- Never repeat an action that already failed with the same arguments; change something.
- Prefer reading state (list, find, capture, read) before mutating it, when the current
  state is unknown.
- Call "finish" as soon as the goal is met. Do not add polish steps nobody asked for.
- Before calling "finish", check the transcript against the goal: if the goal asks for
  a result you have not actually seen (a file's content, an app's state, a command's
  output), run one read/check step first so the claim is backed by evidence.
- Call "give_up" only for a real blocker (missing permission, absent hardware, a tool
  that does not exist). Never give up merely because something was slow.
"""


@dataclass(slots=True)
class Action:
    """One thing the model decided to do."""

    kind: str = "act"  # act | finish | give_up
    tool: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    why: str = ""
    answer: str = ""
    reason: str = ""
    #: True when the reply could not be parsed and this is a defensive default.
    invalid: bool = False

    @property
    def is_action(self) -> bool:
        return self.kind == "act" and bool(self.tool)

    def signature(self) -> str:
        """Identity used to detect the model repeating itself."""
        return f"{self.tool}:{json.dumps(self.args, sort_keys=True, default=str)}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "tool": self.tool,
            "args": self.args,
            "why": self.why,
            "answer": self.answer,
            "reason": self.reason,
        }


def parse_action(payload: Any) -> Action:
    """Build an :class:`Action` from whatever the model returned.

    Tolerant on purpose: models wrap JSON in prose, use ``step``/``tool_name``, or
    answer with a bare tool name. A wrong guess here costs a whole mission, so we
    normalise rather than reject.
    """
    if not isinstance(payload, dict):
        return Action(kind="finish", answer=str(payload or ""), invalid=True)

    raw_kind = str(payload.get("action") or payload.get("kind") or "").strip().lower()
    tool = payload.get("tool") or payload.get("tool_name") or payload.get("name")
    args = payload.get("args") or payload.get("arguments") or payload.get("parameters") or {}

    if not raw_kind:
        # No explicit action: a tool name means "act", any prose means "finish".
        raw_kind = "act" if isinstance(tool, str) and tool.strip() else "finish"

    if raw_kind in {"finish", "done", "answer", "complete"}:
        return Action(
            kind="finish",
            answer=str(payload.get("answer") or payload.get("summary") or payload.get("text") or ""),
        )
    if raw_kind in {"give_up", "giveup", "fail", "blocked", "stop"}:
        return Action(
            kind="give_up",
            reason=str(payload.get("reason") or payload.get("error") or "the agent gave up"),
        )

    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except json.JSONDecodeError:
            args = {}
    if not isinstance(args, dict):
        args = {}

    return Action(
        kind="act",
        tool=str(tool).strip() if tool else None,
        args=args,
        why=str(payload.get("why") or payload.get("reason") or "")[:300],
    )


def render_transcript(steps: list[dict[str, Any]], limit: int = RECENT_FULL) -> str:
    """Compact, honest history: recent steps in full, older ones as one-liners."""
    if not steps:
        return "(nothing done yet)"
    lines: list[str] = []
    cut = max(0, len(steps) - limit)
    for index, step in enumerate(steps):
        if index < cut:
            lines.append(f"#{index} {step.get('tool') or 'answer'}: {step.get('status')}")
            continue
        head = f"#{index} {step.get('tool') or 'answer'} -> {step.get('status')}"
        args = step.get("args")
        if args:
            head += f"\n    args: {truncate(json.dumps(args, ensure_ascii=False, default=str), 400)}"
        result = step.get("result")
        if result:
            head += f"\n    result: {truncate(str(result), 700)}"
        error = step.get("error")
        if error:
            head += f"\n    error: {truncate(str(error), 400)}"
        lines.append(head)
    return "\n".join(lines)


def render_tools(catalog: list[dict[str, Any]], limit: int = 60) -> str:
    """Tool catalogue with just enough schema detail to build a correct call."""
    lines: list[str] = []
    for spec in catalog[:limit]:
        schema = spec.get("schema") or {}
        properties = (schema.get("properties") or {}) if isinstance(schema, dict) else {}
        required = set(schema.get("required") or []) if isinstance(schema, dict) else set()
        rendered = []
        for name, prop in properties.items():
            kind = prop.get("type", "any") if isinstance(prop, dict) else "any"
            if isinstance(prop, dict) and "enum" in prop:
                kind = "|".join(str(item) for item in prop["enum"])
            rendered.append(f"{name}{'*' if name in required else ''}:{kind}")
        args_text = ", ".join(rendered) if rendered else "no arguments"
        description = str(spec.get("description") or "")[:140]
        lines.append(f"- {spec.get('name')}({args_text}) — {description}")
    return "\n".join(lines)


def build_messages(
    *,
    goal: str,
    tools: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    observation: str = "",
    memory: str = "",
    constraints: list[str] | None = None,
    failure: str = "",
) -> list[ChatMessage]:
    """The decision prompt. Everything the model needs, nothing it does not."""
    sections: list[str] = [f"Goal:\n{goal}"]
    if constraints:
        sections.append("The user's constraints:\n" + "\n".join(f"- {item}" for item in constraints))
    if observation:
        sections.append(f"What the screen looks like right now:\n{truncate(observation, 2_000)}")
    if memory:
        sections.append(f"Relevant memory:\n{truncate(memory, 1_500)}")
    sections.append("Tools you may call:\n" + render_tools(tools))
    sections.append("What has happened so far:\n" + render_transcript(steps))
    if failure:
        sections.append(
            "Important — read this before choosing your next action:\n" + failure
        )
    sections.append("Reply with ONE JSON object as specified.")
    return [ChatMessage.system(DECIDE_SYSTEM), ChatMessage.user("\n\n".join(sections))]


async def decide(
    llm: Any,
    *,
    goal: str,
    tools: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    observation: str = "",
    memory: str = "",
    constraints: list[str] | None = None,
    failure: str = "",
    role: str = "reasoning",
    session_id: str | None = None,
) -> tuple[Action, Any]:
    """Ask the model for the next action. Returns the action and the raw result."""
    messages = build_messages(
        goal=goal,
        tools=tools,
        steps=steps,
        observation=observation,
        memory=memory,
        constraints=constraints,
        failure=failure,
    )
    parsed, result = await llm.complete_json(
        messages,
        role=role,
        temperature=0.1,
        max_tokens=1_200,
        session_id=session_id,
    )
    if parsed is None:
        log.debug("decision call returned no JSON; raw: %s", truncate(result.text or "", 200))
        return Action(kind="finish", answer="", invalid=True), result
    action = parse_action(parsed)
    log.debug("decided %s (tool=%s)", action.kind, action.tool)
    return action, result


__all__ = [
    "Action",
    "DECIDE_SYSTEM",
    "build_messages",
    "decide",
    "parse_action",
    "render_tools",
    "render_transcript",
]
