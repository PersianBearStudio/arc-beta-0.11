"""Row models.

These dataclasses are both the storage shape *and* the domain shape. Keeping one
representation avoids the classic drift where the database and the in-memory
objects disagree about what a mission is.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Any

from arc.types import MissionStatus, Phase, Risk, TaskStatus


def _loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


class _RowMixin:
    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]):
        data = _row_to_dict(row) if isinstance(row, sqlite3.Row) else dict(row)
        allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in allowed})

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)  # type: ignore[call-overload]


# ---------------------------------------------------------------------------
# conversation
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Session(_RowMixin):
    id: str
    title: str = ""
    summary: str = ""
    active_model: str | None = None
    message_count: int = 0
    archived: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0


@dataclass(slots=True)
class Message(_RowMixin):
    id: str
    session_id: str
    role: str
    content: str = ""
    reasoning: str = ""
    mission_id: str | None = None
    tool_name: str | None = None
    tool_call_id: str | None = None
    model: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    created_at: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> Message:
        msg = super().from_row(row)
        msg.meta = _loads(msg.meta, {})
        return msg


# ---------------------------------------------------------------------------
# missions
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Mission(_RowMixin):
    id: str
    goal: str
    session_id: str | None = None
    parent_id: str | None = None
    intent: str = ""
    kind: str = "mission"
    status: str = MissionStatus.PENDING.value
    phase: str = Phase.OBSERVE.value
    complexity: str = "moderate"
    model_role: str = "reasoning"
    plan: dict[str, Any] = field(default_factory=dict)
    rationale: str = ""
    summary: str = ""
    context: dict[str, Any] = field(default_factory=dict)
    iterations: int = 0
    tool_calls: int = 0
    replans: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    error: str | None = None
    created_at: float = 0.0
    started_at: float | None = None
    finished_at: float | None = None
    updated_at: float = 0.0

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> Mission:
        mission = super().from_row(row)
        mission.plan = _loads(mission.plan, {})
        mission.context = _loads(mission.context, {})
        return mission

    @property
    def status_enum(self) -> MissionStatus:
        try:
            return MissionStatus(self.status)
        except ValueError:
            return MissionStatus.FAILED

    @property
    def is_terminal(self) -> bool:
        return self.status_enum.is_terminal

    @property
    def duration_s(self) -> float:
        if self.started_at is None:
            return 0.0
        end = self.finished_at if self.finished_at is not None else None
        return (end or 0.0) - self.started_at if end else 0.0


@dataclass(slots=True)
class Task(_RowMixin):
    id: str
    mission_id: str
    title: str
    seq: int = 0
    description: str = ""
    tool: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    acceptance: str = ""
    status: str = TaskStatus.PENDING.value
    attempts: int = 0
    result: str | None = None
    evidence: str = ""
    error: str | None = None
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    started_at: float | None = None
    finished_at: float | None = None
    updated_at: float = 0.0

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> Task:
        task = super().from_row(row)
        task.args = _loads(task.args, {})
        task.depends_on = _loads(task.depends_on, [])
        task.artifacts = _loads(task.artifacts, [])
        return task

    @property
    def status_enum(self) -> TaskStatus:
        try:
            return TaskStatus(self.status)
        except ValueError:
            return TaskStatus.FAILED

    @property
    def finished(self) -> bool:
        return self.status_enum in {
            TaskStatus.DONE,
            TaskStatus.FAILED,
            TaskStatus.SKIPPED,
        }


@dataclass(slots=True)
class Observation(_RowMixin):
    id: str
    kind: str
    summary: str
    mission_id: str | None = None
    session_id: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> Observation:
        obs = super().from_row(row)
        obs.data = _loads(obs.data, {})
        return obs


# ---------------------------------------------------------------------------
# long-term memory
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Note(_RowMixin):
    id: str
    content: str
    kind: str = "fact"
    scope: str = "global"
    title: str = ""
    tags: list[str] = field(default_factory=list)
    salience: float = 0.5
    source: str = "agent"
    mission_id: str | None = None
    pinned: int = 0
    archived: int = 0
    use_count: int = 0
    last_used_at: float | None = None
    created_at: float = 0.0
    updated_at: float = 0.0
    fingerprint: str | None = None

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> Note:
        note = super().from_row(row)
        note.tags = _loads(note.tags, [])
        return note

    def text_for_index(self) -> str:
        parts = [self.title, self.content, " ".join(self.tags)]
        return " ".join(p for p in parts if p)


@dataclass(slots=True)
class Preference(_RowMixin):
    key: str
    value: str
    kind: str = "string"
    confidence: float = 0.5
    provenance: str = ""
    updated_at: float = 0.0

    def parsed(self) -> Any:
        if self.kind == "json":
            return _loads(self.value, None)
        if self.kind == "number":
            try:
                return float(self.value)
            except ValueError:
                return None
        if self.kind == "bool":
            return self.value.strip().lower() in {"1", "true", "yes", "on"}
        return self.value


@dataclass(slots=True)
class Experience(_RowMixin):
    id: str
    signature: str
    goal: str
    strategy: str = ""
    tools: list[str] = field(default_factory=list)
    outcome: str = "unknown"
    success: int = 0
    score: float = 0.0
    lessons: str = ""
    failures: list[dict[str, Any]] = field(default_factory=list)
    duration_s: float = 0.0
    cost_usd: float = 0.0
    tool_calls: int = 0
    mission_id: str | None = None
    reusable: int = 1
    use_count: int = 0
    last_used_at: float | None = None
    created_at: float = 0.0

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> Experience:
        exp = super().from_row(row)
        exp.tools = _loads(exp.tools, [])
        exp.failures = _loads(exp.failures, [])
        return exp


@dataclass(slots=True)
class ErrorPattern(_RowMixin):
    id: str
    signature: str
    message: str = ""
    tool: str | None = None
    error_type: str | None = None
    occurrences: int = 1
    resolution: str = ""
    resolved: int = 0
    first_seen: float = 0.0
    last_seen: float = 0.0


# ---------------------------------------------------------------------------
# audit
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class ToolCallRecord(_RowMixin):
    id: str
    tool: str
    mission_id: str | None = None
    task_id: str | None = None
    session_id: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    ok: int = 0
    risk: str = Risk.LOW.value
    output: str = ""
    error: str | None = None
    duration_ms: float = 0.0
    approved: int | None = None
    approval_id: str | None = None
    created_at: float = 0.0

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> ToolCallRecord:
        rec = super().from_row(row)
        rec.args = _loads(rec.args, {})
        return rec


@dataclass(slots=True)
class ApprovalRecord(_RowMixin):
    id: str
    tool: str
    risk: str
    summary: str
    mission_id: str | None = None
    task_id: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    status: str = "pending"
    reason: str = ""
    decided_by: str = ""
    requested_at: float = 0.0
    expires_at: float | None = None
    decided_at: float | None = None

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> ApprovalRecord:
        rec = super().from_row(row)
        rec.args = _loads(rec.args, {})
        return rec


# ---------------------------------------------------------------------------
# projects / artifacts
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Project(_RowMixin):
    id: str
    name: str
    path: str
    kind: str = ""
    stack: list[str] = field(default_factory=list)
    description: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0
    updated_at: float = 0.0
    last_opened: float | None = None

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> Project:
        project = super().from_row(row)
        project.stack = _loads(project.stack, [])
        project.meta = _loads(project.meta, {})
        return project


@dataclass(slots=True)
class Artifact(_RowMixin):
    id: str
    kind: str
    mission_id: str | None = None
    path: str | None = None
    label: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> Artifact:
        artifact = super().from_row(row)
        artifact.meta = _loads(artifact.meta, {})
        return artifact


# ---------------------------------------------------------------------------
# proactivity
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Schedule(_RowMixin):
    id: str
    name: str
    prompt: str
    kind: str = "interval"
    spec: dict[str, Any] = field(default_factory=dict)
    enabled: int = 1
    session_id: str | None = None
    cwd: str | None = None
    run_count: int = 0
    last_run_at: float | None = None
    last_status: str | None = None
    last_error: str | None = None
    next_run_at: float | None = None
    misses: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> Schedule:
        schedule = super().from_row(row)
        schedule.spec = _loads(schedule.spec, {})
        return schedule

    def describe_when(self) -> str:
        if self.kind == "interval":
            seconds = int(self.spec.get("seconds") or 0)
            return f"every {_short_duration(seconds)}"
        if self.kind == "daily":
            return f"daily at {self.spec.get('at', '?')}"
        if self.kind == "once":
            return "once"
        if self.kind == "watch":
            return f"when {self.spec.get('path', '?')} changes"
        return self.kind


@dataclass(slots=True)
class Notification(_RowMixin):
    id: str
    title: str
    body: str = ""
    kind: str = "info"
    mission_id: str | None = None
    session_id: str | None = None
    schedule_id: str | None = None
    urgency: str = "normal"
    read: int = 0
    created_at: float = 0.0


def _short_duration(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86_400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86_400}d"


__all__ = [
    "Session",
    "Message",
    "Mission",
    "Task",
    "Observation",
    "Note",
    "Preference",
    "Experience",
    "ErrorPattern",
    "ToolCallRecord",
    "ApprovalRecord",
    "Project",
    "Artifact",
    "Schedule",
    "Notification",
]
