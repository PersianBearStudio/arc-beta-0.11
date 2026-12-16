"""Learning from experience.

What A.R.C actually learns, and what it deliberately does not:

* **Learns** which strategies worked for which kinds of goal, and reuses them as
  hints at planning time.
* **Learns** which errors recur, so the plan can avoid the same dead end and the
  report can suggest a fix.
* **Does not** change its own permissions, safety thresholds or capabilities. That
  would be self-escalation, and it is out of reach by construction.

Matching is token-overlap based, not embedding-based. Two phrasings of "tidy the
downloads folder" overlap heavily; two unrelated tasks do not. It is a real signal
and it is inspectable — you can always see *why* a strategy was suggested.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from arc.logging_setup import get_logger
from arc.memory.models import Experience, Mission
from arc.util import short_hash, tokenize

log = get_logger(__name__)

#: Below this token overlap we do not pretend two missions are similar.
SIMILARITY_FLOOR = 0.34

#: Words that carry no strategy signal.
_STOPWORDS = {
    "the", "a", "an", "my", "me", "in", "of", "to", "for", "and", "or", "is", "are", "please",
    "can", "you", "it", "that", "this", "with", "on", "do", "does", "then", "some", "all",
    "را", "و", "به", "از", "که", "این", "آن", "برای", "با", "در", "یک", "هم", "می", "کن",
}


def goal_signature(goal: str) -> str:
    """A stable key for near-identical goals, tolerant of word order."""
    tokens = sorted({token for token in tokenize(goal) if token not in _STOPWORDS})
    if not tokens:
        tokens = sorted(set(tokenize(goal)))
    digest = hashlib.sha1("\x00".join(tokens).encode("utf-8")).hexdigest()[:16]
    return f"sig:{digest}"


def _keyword_set(text: str) -> set[str]:
    return {token for token in tokenize(text) if token not in _STOPWORDS and len(token) > 2}


def similarity(goal_a: str, goal_b: str) -> float:
    left, right = _keyword_set(goal_a), _keyword_set(goal_b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


@dataclass(slots=True)
class Strategy:
    experience_id: str
    goal: str
    strategy: str
    lessons: str
    score: float
    similarity: float
    tools: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "experience_id": self.experience_id,
            "goal": self.goal,
            "strategy": self.strategy,
            "lessons": self.lessons,
            "score": self.score,
            "similarity": round(self.similarity, 3),
            "tools": self.tools,
        }


def similar_strategies(store: Any, goal: str, *, k: int = 3, pool: int = 200) -> list[Strategy]:
    """Find previously successful strategies for a similar goal."""
    try:
        experiences: list[Experience] = store.successful_experiences(limit=pool)
    except Exception as exc:  # noqa: BLE001
        log.debug("cannot load experiences: %s", exc)
        return []
    scored: list[Strategy] = []
    for experience in experiences:
        if not experience.reusable:
            continue
        overlap = similarity(goal, experience.goal)
        if overlap < SIMILARITY_FLOOR:
            continue
        scored.append(
            Strategy(
                experience_id=experience.id,
                goal=experience.goal,
                strategy=experience.strategy,
                lessons=experience.lessons,
                score=float(experience.score),
                similarity=overlap,
                tools=list(experience.tools),
            )
        )
    scored.sort(key=lambda item: (-item.similarity, -item.score))
    return scored[:k]


def render_strategies(strategies: Sequence[Strategy]) -> str:
    if not strategies:
        return ""
    lines = ["Strategies that worked on similar missions before (use as guidance, not gospel):"]
    for item in strategies:
        line = f"- {item.strategy or item.goal} (similarity {item.similarity:.2f})"
        if item.lessons:
            line += f" — lesson: {item.lessons}"
        if item.tools:
            line += f" [tools: {', '.join(item.tools[:6])}]"
        lines.append(line)
    return "\n".join(lines)


def describe_strategy(plan: Any, outcomes: Sequence[Any]) -> str:
    """A one-line account of what the plan actually did."""
    steps = getattr(plan, "tasks", None) or []
    if not steps:
        return "no plan"
    tools: list[str] = []
    for task in steps:
        label = task.tool or "reasoning"
        if label not in tools:
            tools.append(label)
    succeeded = sum(1 for outcome in outcomes if getattr(outcome, "ok", False))
    return (
        f"{len(steps)} step(s) via {', '.join(tools)}; "
        f"{succeeded}/{len(outcomes) if outcomes else len(steps)} succeeded"
    )


def derive_lessons(outcomes: Sequence[Any], verdict_reason: str = "") -> str:
    """Extract the single most useful lesson from a finished mission."""
    failures = [outcome for outcome in outcomes if not getattr(outcome, "ok", False)]
    if not failures:
        return "straightforward path worked; reuse it"
    first = failures[0]
    error = (getattr(first, "error", "") or "").lower()
    if "approval" in error or "not approved" in error or "blocked" in error:
        return "a step needed permission; ask the user up front before planning that step"
    if "not found" in error or "does not exist" in error:
        return "verify the target exists before acting on it"
    if "timeout" in error or "timed out" in error:
        return "the step needed longer than allowed; split it into smaller steps"
    if "invalid arguments" in error:
        return "tool arguments must match the schema exactly; read the schema first"
    if verdict_reason:
        return f"failed at {getattr(first, 'title', 'a step')}: {verdict_reason[:120]}"
    return f"failed at {getattr(first, 'title', 'a step')}: {getattr(first, 'error', '')[:120]}"


def record_mission_experience(
    store: Any,
    *,
    mission: Mission,
    plan: Any,
    outcomes: Sequence[Any],
    succeeded: bool,
    score: float,
    duration_s: float,
    cost_usd: float,
    tool_calls: int,
    verdict_reason: str = "",
) -> Experience | None:
    """Persist the mission's strategy so a future mission can reuse it."""
    if store is None:
        return None
    try:
        tools: list[str] = []
        for task in getattr(plan, "tasks", []):
            if task.tool and task.tool not in tools:
                tools.append(task.tool)
        failures = [
            {
                "title": getattr(outcome, "title", ""),
                "tool": getattr(outcome, "tool", None),
                "error": getattr(outcome, "error", None),
            }
            for outcome in outcomes
            if not getattr(outcome, "ok", False)
        ]
        return store.add_experience(
            goal_signature(mission.goal),
            mission.goal,
            strategy=describe_strategy(plan, outcomes),
            tools=tools,
            outcome="success" if succeeded else ("partial" if any(getattr(o, "ok", False) for o in outcomes) else "failure"),
            success=succeeded,
            score=max(0.0, min(1.0, score)),
            lessons=derive_lessons(outcomes, verdict_reason),
            failures=failures[:6],
            duration_s=duration_s,
            cost_usd=cost_usd,
            tool_calls=tool_calls,
            mission_id=mission.id,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("could not record the experience: %s", exc)
        return None


def record_tool_failure(store: Any, *, tool: str, error: str, mission_id: str | None = None) -> None:
    """Feed the recurring-error detector."""
    if store is None or not tool:
        return
    symbol = _error_symbol(error)
    signature = f"{tool}|{symbol}"
    try:
        store.record_error(signature, message=error, tool=tool, error_type=symbol)
    except Exception as exc:  # noqa: BLE001
        log.debug("could not record the error pattern: %s", exc)


def _error_symbol(error: str) -> str:
    """Collapse an error message into a stable category."""
    lowered = (error or "").casefold()
    for marker, label in (
        ("timeout", "timeout"),
        ("timed out", "timeout"),
        ("permission", "permission"),
        ("denied", "permission"),
        ("not found", "missing"),
        ("does not exist", "missing"),
        ("invalid arguments", "bad_arguments"),
        ("blocked", "policy"),
        ("not approved", "approval"),
        ("connection", "network"),
        ("rate limit", "rate_limit"),
        ("already exists", "conflict"),
    ):
        if marker in lowered:
            return label
    return f"other:{short_hash(lowered, 6)}"


def improvement_suggestions(store: Any, *, limit: int = 8) -> list[dict[str, Any]]:
    """Concrete, evidence-backed suggestions derived from stored history."""
    suggestions: list[dict[str, Any]] = []
    try:
        recurring = store.recurring_errors(limit=limit, min_occurrences=2)
    except Exception:  # noqa: BLE001
        recurring = []
    for pattern in recurring:
        suggestions.append(
            {
                "kind": "recurring_error",
                "severity": "high" if pattern.occurrences >= 5 else "medium",
                "title": f"{pattern.tool or 'unknown tool'} keeps failing ({pattern.error_type or 'error'})",
                "detail": pattern.message,
                "occurrences": pattern.occurrences,
                "suggested_fix": _fix_hint(pattern.error_type or ""),
            }
        )

    try:
        stats = store.tool_stats()
    except Exception:  # noqa: BLE001
        stats = []
    for row in stats:
        if row["calls"] >= 5 and row["success_rate"] < 0.5:
            suggestions.append(
                {
                    "kind": "unreliable_tool",
                    "severity": "medium",
                    "title": f"{row['tool']} succeeds only {row['success_rate'] * 100:.0f}% of the time",
                    "detail": f"{row['failures']} failures out of {row['calls']} calls",
                    "occurrences": row["failures"],
                    "suggested_fix": "check the tool's argument schema and preconditions, or split the operation",
                }
            )

    try:
        experience_stats = store.experience_stats()
    except Exception:  # noqa: BLE001
        experience_stats = {}
    if experience_stats.get("total", 0) >= 5 and experience_stats.get("success_rate", 0) < 0.4:
        suggestions.append(
            {
                "kind": "strategy",
                "severity": "medium",
                "title": "mission success rate is low",
                "detail": f"{experience_stats['success_rate'] * 100:.0f}% of recorded missions succeeded",
                "occurrences": experience_stats.get("total", 0),
                "suggested_fix": "plan smaller steps and verify state before mutating it",
            }
        )

    suggestions.sort(key=lambda item: (item["severity"] != "high", -item.get("occurrences", 0)))
    return suggestions[:limit]


def _fix_hint(error_type: str) -> str:
    return {
        "timeout": "raise the tool timeout or split the operation into smaller parts",
        "permission": "the action needs approval or a wider sandbox root",
        "missing": "check the path or name exists before acting on it",
        "bad_arguments": "read the tool schema and pass exactly the required arguments",
        "policy": "the security policy forbids this; ask the user to change it deliberately",
        "approval": "ask for approval before planning the step, not in the middle of it",
        "network": "check connectivity or the endpoint URL before retrying",
        "rate_limit": "back off and retry later, or use a different provider",
        "conflict": "inspect the existing target before overwriting",
    }.get(error_type, "inspect the failing step's result and adjust the plan")


__all__ = [
    "goal_signature",
    "similarity",
    "similar_strategies",
    "render_strategies",
    "Strategy",
    "describe_strategy",
    "derive_lessons",
    "record_mission_experience",
    "record_tool_failure",
    "improvement_suggestions",
    "SIMILARITY_FLOOR",
]