"""Verify: judge results on evidence, not on optimism.

Two granularities:

* **step** — did this single action produce a usable result? Cheap, and used only
  when a step failed, to decide whether one corrected retry is worth it.
* **mission** — did the whole mission achieve the user's goal? This is the verdict
  that decides whether the user is told "done" or "here is what went wrong".

Deterministic rules run before the model: an all-failed mission is a failure no
matter how confident the prose is.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from arc.core import prompts
from arc.llm.json_utils import coerce_bool, coerce_int, coerce_list, coerce_str
from arc.llm.types import ChatMessage
from arc.logging_setup import get_logger
from arc.types import VerdictKind

log = get_logger(__name__)


@dataclass(slots=True)
class StepVerdict:
    ok: bool
    reason: str = ""
    fix: str = ""
    reasoning: str = ""
    source: str = "model"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "reason": self.reason,
            "fix": self.fix,
            "reasoning": self.reasoning,
            "source": self.source,
        }


@dataclass(slots=True)
class MissionVerdict:
    kind: VerdictKind
    reason: str = ""
    evidence: list[str] = field(default_factory=list)
    retry_index: int | None = None
    replan_hint: str = ""
    reasoning: str = ""
    source: str = "model"

    @property
    def satisfied(self) -> bool:
        return self.kind == VerdictKind.SATISFIED

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "reason": self.reason,
            "evidence": self.evidence,
            "retry_index": self.retry_index,
            "replan_hint": self.replan_hint,
            "reasoning": self.reasoning,
            "source": self.source,
        }


async def verify_mission(
    llm: Any,
    *,
    goal: str,
    success_criteria: str,
    steps: Sequence[dict[str, Any]],
    observation: dict[str, Any] | None = None,
    role: str = "reasoning",
    use_model: bool = True,
    session_id: str | None = None,
) -> MissionVerdict:
    deterministic = _deterministic_verdict(steps)
    if deterministic is not None:
        return deterministic

    if not use_model or llm is None:
        return MissionVerdict(
            kind=VerdictKind.SATISFIED,
            reason="every step completed without error (no model available for deeper verification)",
            evidence=_evidence_lines(steps),
            source="rule",
        )

    body = [
        f"Mission goal:\n{goal}",
        f"Declared success criteria:\n{success_criteria or '(none declared)'}",
        "Step results:",
        prompts.steps_block(list(steps)),
    ]
    if observation:
        body.append(prompts.observation_block(observation))
    body.append(
        "Return ONLY the JSON object now. You cannot call tools in this step; there are no tools available."
    )
    messages = [ChatMessage.system(prompts.VERIFY_SYSTEM), ChatMessage.user("\n\n".join(body))]
    try:
        parsed, result = await llm.complete_json(
            messages, role=role, temperature=0.0, max_tokens=1_400, session_id=session_id,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("mission verification call failed: %s", exc)
        return MissionVerdict(
            kind=VerdictKind.SATISFIED,
            reason="steps completed but deeper verification was unavailable",
            evidence=_evidence_lines(steps),
            source="fallback",
        )

    if parsed is None:
        return MissionVerdict(
            kind=VerdictKind.SATISFIED,
            reason="steps completed; verifier returned unparseable output",
            evidence=_evidence_lines(steps),
            reasoning=(result.reasoning or "")[:4_000],
            source="fallback",
        )

    kind_raw = coerce_str(parsed.get("verdict") or "satisfied").lower()
    try:
        kind = VerdictKind(kind_raw)
    except ValueError:
        kind = VerdictKind.SATISFIED if _all_done(steps) else VerdictKind.FAILED

    return MissionVerdict(
        kind=kind,
        reason=coerce_str(parsed.get("reason"))[:1_500],
        evidence=[str(item) for item in coerce_list(parsed.get("evidence"))][:12],
        retry_index=coerce_int(parsed["retry_task"], -1) if parsed.get("retry_task") is not None else None,
        replan_hint=coerce_str(parsed.get("replan_hint"))[:800],
        reasoning=(result.reasoning or "")[:4_000],
        source="model",
    )


async def verify_step(
    llm: Any,
    *,
    goal: str,
    step: dict[str, Any],
    role: str = "fast",
    use_model: bool = True,
    session_id: str | None = None,
) -> StepVerdict:
    """Judge a single failed step and suggest a concrete fix."""
    if not use_model or llm is None:
        return StepVerdict(ok=False, reason=step.get("error") or "step failed", source="rule")

    body = [
        f"Mission goal:\n{goal}",
        f"Step title:\n{step.get('title')}",
        f"Step description:\n{step.get('description') or '(none)'}",
        f"Tool used:\n{step.get('tool') or '(reasoning step)'}",
        f"Acceptance criterion:\n{step.get('acceptance') or '(none)'}",
        f"Result:\n{step.get('result') or '(empty)'}",
        f"Error:\n{step.get('error') or '(none)'}",
        "Return ONLY the JSON object now. You cannot call tools in this step; there are no tools available.",
    ]
    messages = [ChatMessage.system(prompts.VERIFY_STEP_SYSTEM), ChatMessage.user("\n\n".join(body))]
    try:
        parsed, result = await llm.complete_json(
            messages, role=role, temperature=0.0, max_tokens=500, session_id=session_id,
        )
    except Exception as exc:  # noqa: BLE001
        log.debug("step verification failed: %s", exc)
        return StepVerdict(ok=False, reason=str(exc), source="fallback")
    if parsed is None:
        return StepVerdict(
            ok=False,
            reason="unparseable verification",
            reasoning=(result.reasoning or "")[:4_000],
            source="fallback",
        )
    return StepVerdict(
        ok=coerce_bool(parsed.get("ok"), default=False),
        reason=coerce_str(parsed.get("reason"))[:600],
        fix=coerce_str(parsed.get("fix"))[:600],
        reasoning=(result.reasoning or "")[:4_000],
        source="model",
    )


# ---------------------------------------------------------------------------
# deterministic rules
# ---------------------------------------------------------------------------


def _deterministic_verdict(steps: Sequence[dict[str, Any]]) -> MissionVerdict | None:
    if not steps:
        return MissionVerdict(
            kind=VerdictKind.FAILED,
            reason="the mission produced no steps, so nothing was attempted",
            source="rule",
        )
    done = [step for step in steps if step.get("status") == "done"]
    failed = [step for step in steps if step.get("status") == "failed"]
    skipped = [step for step in steps if step.get("status") == "skipped"]
    if not done and (failed or skipped):
        return MissionVerdict(
            kind=VerdictKind.FAILED,
            reason=f"no step succeeded ({len(failed)} failed, {len(skipped)} skipped)",
            evidence=_evidence_lines(steps),
            source="rule",
        )
    if failed:
        return MissionVerdict(
            kind=VerdictKind.REPLAN,
            reason=f"{len(failed)} of {len(steps)} steps failed",
            evidence=_evidence_lines(steps),
            replan_hint="the failed step needs a different approach",
            source="rule",
        )
    return None


def _all_done(steps: Sequence[dict[str, Any]]) -> bool:
    return bool(steps) and all(step.get("status") == "done" for step in steps)


def _evidence_lines(steps: Sequence[dict[str, Any]], *, limit: int = 8) -> list[str]:
    lines: list[str] = []
    for step in steps[:limit]:
        status = step.get("status")
        title = step.get("title")
        detail = step.get("result") or step.get("error") or ""
        detail = " ".join(str(detail).split())[:160]
        lines.append(f"{status}: {title} — {detail}")
    return lines


__all__ = ["StepVerdict", "MissionVerdict", "verify_step", "verify_mission"]