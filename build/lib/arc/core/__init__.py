"""The kernel loop and its phases."""

from __future__ import annotations

from arc.core.executor import ExecutionResult, Executor, StepOutcome
from arc.core.kernel import Kernel, MissionOutcome
from arc.core.observer import Snapshot, observe
from arc.core.planner import Plan, TaskSpec, build_tool_catalog, parse_plan, validate_plan
from arc.core.router import (
    Budget,
    answer_role_for,
    estimate_cost,
    plan_role_for,
    profile_for,
    verify_role_for,
)
from arc.core.understand import Intent, understand
from arc.core.verifier import MissionVerdict, StepVerdict, verify_mission, verify_step

__all__ = [
    "Kernel",
    "MissionOutcome",
    "Executor",
    "ExecutionResult",
    "StepOutcome",
    "Snapshot",
    "observe",
    "Plan",
    "TaskSpec",
    "build_tool_catalog",
    "parse_plan",
    "validate_plan",
    "Intent",
    "understand",
    "MissionVerdict",
    "StepVerdict",
    "verify_mission",
    "verify_step",
    "Budget",
    "profile_for",
    "plan_role_for",
    "verify_role_for",
    "answer_role_for",
    "estimate_cost",
]