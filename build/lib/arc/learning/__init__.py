"""Learning: strategy reuse and recurring-error detection."""

from __future__ import annotations

from arc.learning.experience import (
    Strategy,
    derive_lessons,
    describe_strategy,
    goal_signature,
    improvement_suggestions,
    record_mission_experience,
    record_tool_failure,
    render_strategies,
    similar_strategies,
    similarity,
)

__all__ = [
    "Strategy",
    "goal_signature",
    "similarity",
    "similar_strategies",
    "render_strategies",
    "describe_strategy",
    "derive_lessons",
    "record_mission_experience",
    "record_tool_failure",
    "improvement_suggestions",
]