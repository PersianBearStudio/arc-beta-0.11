"""Shared vocabulary: risk, reversibility, lifecycle states, event kinds.

These enums are the contract between subsystems, so they live in one place and
carry no dependencies.
"""

from __future__ import annotations

from enum import Enum


class Risk(str, Enum):
    """How much damage a tool can do if it goes wrong.

    The security policy uses this to decide what needs a human in the loop.
    """

    LOW = "low"  # read-only observation
    MEDIUM = "medium"  # reversible mutation (create, move, launch)
    HIGH = "high"  # destructive or outward-facing (delete, overwrite, publish)
    CRITICAL = "critical"  # credentials, security settings, money, irreversible loss

    @property
    def rank(self) -> int:
        return {"low": 0, "medium": 1, "high": 2, "critical": 3}[self.value]

    def __lt__(self, other: object) -> bool:  # type: ignore[override]
        if not isinstance(other, Risk):
            return NotImplemented
        return self.rank < other.rank

    def __le__(self, other: object) -> bool:  # type: ignore[override]
        if not isinstance(other, Risk):
            return NotImplemented
        return self.rank <= other.rank


class Reversibility(str, Enum):
    """Whether an action's effect can be undone."""

    REVERSIBLE = "reversible"
    RECOVERABLE = "recoverable"  # undo needs effort or a backup
    IRREVERSIBLE = "irreversible"


class MissionStatus(str, Enum):
    PENDING = "pending"
    PLANNING = "planning"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    PAUSED = "paused"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return self in {
            MissionStatus.COMPLETED,
            MissionStatus.FAILED,
            MissionStatus.CANCELLED,
        }


class TaskStatus(str, Enum):
    PENDING = "pending"
    BLOCKED = "blocked"  # waiting on a dependency
    READY = "ready"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"  # approval denied or dependency failed


class Phase(str, Enum):
    """The six phases of the kernel loop, plus terminal bookkeeping."""

    OBSERVE = "observe"
    UNDERSTAND = "understand"
    PLAN = "plan"
    EXECUTE = "execute"
    VERIFY = "verify"
    LEARN = "learn"
    DONE = "done"


class EventKind(str, Enum):
    """Kinds published on the event bus and forwarded over the WebSocket."""

    # lifecycle
    KERNEL_STARTED = "kernel.started"
    KERNEL_STOPPED = "kernel.stopped"
    # chat
    TURN_STARTED = "turn.started"
    TOKEN = "token"
    REASONING = "reasoning"
    TURN_FINISHED = "turn.finished"
    ASSISTANT_MESSAGE = "assistant.message"
    ASSISTANT_STORED = "assistant.stored"
    # mission / phase
    MISSION_CREATED = "mission.created"
    MISSION_UPDATED = "mission.updated"
    MISSION_FINISHED = "mission.finished"
    PHASE_CHANGED = "phase.changed"
    PLAN_READY = "plan.ready"
    TASK_UPDATED = "task.updated"
    # tools
    TOOL_STARTED = "tool.started"
    TOOL_FINISHED = "tool.finished"
    # security
    APPROVAL_REQUESTED = "approval.requested"
    APPROVAL_DECIDED = "approval.decided"
    # models
    MODEL_SELECTED = "model.selected"
    MODEL_FALLBACK = "model.fallback"
    MODEL_ERROR = "model.error"
    # voice
    VOICE_STATE = "voice.state"
    TRANSCRIPT = "transcript"
    # proactivity
    SCHEDULE_UPDATED = "schedule.updated"
    SCHEDULE_FIRED = "schedule.fired"
    NOTIFICATION = "notification"
    # cursor (background computer use)
    CURSOR_STATE = "cursor.state"
    CURSOR_MOVED = "cursor.moved"
    # misc
    LOG = "log"
    ERROR = "error"
    CAPABILITY_REPORT = "capability.report"
    ARTIFACT = "artifact"


class IntentKind(str, Enum):
    CHAT = "chat"  # conversational, no action needed
    QUESTION = "question"  # answer from knowledge / observation
    MISSION = "mission"  # requires planning and action


class VerdictKind(str, Enum):
    SATISFIED = "satisfied"
    RETRY = "retry"
    REPLAN = "replan"
    FAILED = "failed"
    NEEDS_APPROVAL = "needs_approval"


class CapabilityState(str, Enum):
    """Honest capability reporting used by ``arc doctor`` and the UI."""

    READY = "ready"  # verified working on this machine
    DEGRADED = "degraded"  # works with a fallback path
    UNVERIFIED = "unverified"  # configured, but not probed yet
    MISSING_DEPENDENCY = "missing_dependency"  # package absent
    UNCONFIGURED = "unconfigured"  # needs settings/credentials
    UNSUPPORTED = "unsupported"  # platform cannot do this
