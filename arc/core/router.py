"""Complexity routing and budget accounting.

Two responsibilities that belong together because both answer "how much is this worth":

* Map a request's complexity to a model role and a budget.
* Track a mission's spend against its ceiling and decide when to degrade or stop.

The router is deliberately conservative: it never upgrades to a *more expensive*
model than the configured default without a reason, and it never lets a mission run
past its wall-clock or cost guard.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from arc.config import LoopSettings
from arc.errors import BudgetExhausted


@dataclass(slots=True)
class Budget:
    """Per-mission ceilings and current spend."""

    max_tool_calls: int = 60
    max_wall_clock_s: float = 1800.0
    max_cost_usd: float = 1.0
    max_total_tokens: int = 400_000
    max_iterations: int = 12

    tool_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    iterations: int = 0
    started_at: float = field(default_factory=time.time)

    @classmethod
    def from_settings(cls, loop: LoopSettings) -> Budget:
        return cls(
            max_tool_calls=loop.max_tool_calls,
            max_wall_clock_s=loop.max_wall_clock_s,
            max_cost_usd=loop.max_cost_usd,
            max_total_tokens=loop.max_total_tokens,
            max_iterations=loop.max_iterations,
        )

    @property
    def tokens_total(self) -> int:
        return self.tokens_in + self.tokens_out

    @property
    def elapsed_s(self) -> float:
        return time.time() - self.started_at

    def spend(self, *, tokens_in: int = 0, tokens_out: int = 0, cost_usd: float = 0.0) -> None:
        self.tokens_in += max(0, tokens_in)
        self.tokens_out += max(0, tokens_out)
        self.cost_usd += max(0.0, cost_usd)

    def spend_tool(self) -> None:
        self.tool_calls += 1

    def check(self) -> None:
        """Raise :class:`BudgetExhausted` when a ceiling is crossed."""
        if self.tool_calls > self.max_tool_calls:
            raise BudgetExhausted("tool calls", self.max_tool_calls)
        if self.elapsed_s > self.max_wall_clock_s:
            raise BudgetExhausted("wall clock", self.max_wall_clock_s)
        if self.cost_usd > self.max_cost_usd:
            raise BudgetExhausted("cost", self.max_cost_usd)
        if self.tokens_total > self.max_total_tokens:
            raise BudgetExhausted("tokens", self.max_total_tokens)

    @property
    def saturated(self) -> bool:
        return (
            self.tool_calls >= self.max_tool_calls
            or self.elapsed_s >= self.max_wall_clock_s
            or self.cost_usd >= self.max_cost_usd
            or self.tokens_total >= self.max_total_tokens
        )

    def remaining_fraction(self) -> float:
        fractions = [
            1.0 - (self.tool_calls / max(1, self.max_tool_calls)),
            1.0 - (self.elapsed_s / max(1.0, self.max_wall_clock_s)),
            1.0 - (self.cost_usd / max(1e-6, self.max_cost_usd)),
            1.0 - (self.tokens_total / max(1, self.max_total_tokens)),
        ]
        return max(0.0, min(fractions))

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_calls": self.tool_calls,
            "max_tool_calls": self.max_tool_calls,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "max_total_tokens": self.max_total_tokens,
            "cost_usd": round(self.cost_usd, 6),
            "max_cost_usd": self.max_cost_usd,
            "elapsed_s": round(self.elapsed_s, 2),
            "max_wall_clock_s": self.max_wall_clock_s,
            "iterations": self.iterations,
            "remaining_fraction": round(self.remaining_fraction(), 3),
        }


#: Complexity -> (role used for planning, plan ceiling, tool ceiling).
COMPLEXITY_PROFILES: dict[str, dict[str, Any]] = {
    "simple": {"plan_role": "fast", "max_tasks": 6, "max_tool_calls": 16, "max_replans": 2},
    "moderate": {"plan_role": "reasoning", "max_tasks": 8, "max_tool_calls": 30, "max_replans": 2},
    "complex": {"plan_role": "reasoning", "max_tasks": 18, "max_tool_calls": 60, "max_replans": 3},
}


def profile_for(complexity: str) -> dict[str, Any]:
    return COMPLEXITY_PROFILES.get(complexity, COMPLEXITY_PROFILES["moderate"])


def plan_role_for(complexity: str) -> str:
    return profile_for(complexity)["plan_role"]


def verify_role_for(complexity: str) -> str:
    return "fast" if complexity == "simple" else "reasoning"


def answer_role_for(complexity: str) -> str:
    return "fast" if complexity == "simple" else "reasoning"


def estimate_cost(usage: Any, model: Any) -> float:
    """USD cost of one call, using the model's per-million-token prices."""
    if model is None or usage is None:
        return 0.0
    cost_in = float(getattr(model, "cost_in", 0.0) or 0.0)
    cost_out = float(getattr(model, "cost_out", 0.0) or 0.0)
    return (usage.prompt_tokens / 1_000_000.0) * cost_in + (
        usage.completion_tokens / 1_000_000.0
    ) * cost_out


__all__ = [
    "Budget",
    "COMPLEXITY_PROFILES",
    "profile_for",
    "plan_role_for",
    "verify_role_for",
    "answer_role_for",
    "estimate_cost",
]