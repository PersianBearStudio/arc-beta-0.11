"""Tool protocol and shared result/context types.

A tool is a small, self-describing, risk-graded capability. It never talks to the
user directly; it returns a :class:`ToolResult` that the executor and verifier
interpret. Exceptions are captured, not raised — the one place that may raise is
:meth:`Tool.run` when it wants the failure classified by the registry.
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from arc.config import Settings
from arc.events import EventBus
from arc.llm.types import ToolSpec
from arc.security.policy import PolicyDecision, SecurityPolicy
from arc.types import Reversibility, Risk
from arc.util import truncate

#: Tool output sent back to the model is capped. Big payloads go to artifacts.
MAX_MODEL_OUTPUT = 12_000


@dataclass(slots=True)
class ToolResult:
    ok: bool
    output: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)
    duration_ms: float = 0.0
    truncated: bool = False
    needs_approval: bool = False

    @classmethod
    def success(
        cls,
        output: str = "",
        *,
        data: dict[str, Any] | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        metrics: dict[str, float] | None = None,
    ) -> ToolResult:
        return cls(
            ok=True,
            output=output,
            data=data or {},
            artifacts=artifacts or [],
            metrics=metrics or {},
        )

    @classmethod
    def failure(
        cls,
        error: str,
        *,
        output: str = "",
        data: dict[str, Any] | None = None,
        metrics: dict[str, float] | None = None,
    ) -> ToolResult:
        return cls(ok=False, output=output, error=error, data=data or {}, metrics=metrics or {})

    def for_model(self, limit: int = MAX_MODEL_OUTPUT) -> str:
        """The exact text handed back to the model as a tool message."""
        if self.ok:
            body = self.output or ("done" if not self.data else _compact_json(self.data))
        else:
            body = f"ERROR: {self.error}"
            if self.output:
                body += f"\n{self.output}"
        if len(body) > limit:
            self.truncated = True
            return truncate(body, limit) + "\n[output truncated — full data is in the tool artifacts]"
        return body

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "output": self.output,
            "data": self.data,
            "error": self.error,
            "artifacts": self.artifacts,
            "metrics": self.metrics,
            "duration_ms": round(self.duration_ms, 2),
            "truncated": self.truncated,
        }


@dataclass(slots=True)
class ToolContext:
    """Everything a tool may legitimately need, and nothing more."""

    settings: Settings
    policy: SecurityPolicy
    bus: EventBus
    memory: Any = None
    approvals: Any = None
    llm: Any = None
    scheduler: Any = None
    session_id: str | None = None
    mission_id: str | None = None
    task_id: str | None = None
    cwd: Path | None = None
    artifacts_dir: Path | None = None
    cancel_event: asyncio.Event | None = None
    progress: Any = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def workdir(self) -> Path:
        """Working directory for tools. Falls back when a configured cwd vanished."""
        if self.cwd is not None:
            try:
                if self.cwd.exists():
                    return self.cwd
            except OSError:
                pass
        return Path.cwd()

    def artifact_path(self, name: str) -> Path:
        base = self.artifacts_dir or (self.settings.artifacts_dir)
        base.mkdir(parents=True, exist_ok=True)
        safe = "".join(c for c in name if c.isalnum() or c in "._-") or "artifact"
        candidate = base / safe
        if candidate.exists():
            stem, suffix = candidate.stem, candidate.suffix
            for index in range(1, 1000):
                candidate = base / f"{stem}-{index}{suffix}"
                if not candidate.exists():
                    break
        return candidate

    @property
    def cancelled(self) -> bool:
        return self.cancel_event is not None and self.cancel_event.is_set()

    def check_cancel(self) -> None:
        if self.cancelled:
            raise asyncio.CancelledError("mission cancelled")


class Tool(ABC):
    """Base class for every capability."""

    #: Stable identifier used by the model and by the audit trail.
    name: str = ""
    #: One line shown in the tool inventory.
    summary: str = ""
    #: Longer guidance shown to the model.
    description: str = ""
    #: JSON Schema for the arguments object.
    parameters: dict[str, Any] = {"type": "object", "properties": {}}
    risk: Risk = Risk.LOW
    reversibility: Reversibility = Reversibility.REVERSIBLE
    #: Capability keys the policy must grant.
    requires: list[str] = []
    timeout_s: float = 30.0
    tags: list[str] = []
    #: Whether the tool is safe to show to a model at all (some are UI-only).
    model_visible: bool = True

    # -- contract ----------------------------------------------------------

    @abstractmethod
    async def run(self, ctx: ToolContext, **kwargs: Any) -> ToolResult:
        """Perform the action. Must not raise for expected failures."""

    async def precheck(self, ctx: ToolContext, **kwargs: Any) -> PolicyDecision:
        """Tool-specific policy check beyond capability grants (paths, commands...)."""
        return PolicyDecision(True, "", self.requires[0] if self.requires else "", self.risk)

    def assess_risk(self, ctx: ToolContext | None, **kwargs: Any) -> Risk:
        """The risk of *this particular call*.

        Defaults to the tool's static risk. Tools whose danger depends on the
        arguments override it — overwriting an existing file is not the same act as
        creating a new one, and only the arguments know which this is.
        """
        return self.risk

    # -- description -------------------------------------------------------

    def spec(self) -> ToolSpec:
        return ToolSpec(name=self.name, description=self.describe(), parameters=self.parameters)

    def describe(self) -> str:
        risk_note = "" if self.risk <= Risk.LOW else f" [risk: {self.risk.value}]"
        body = self.description or self.summary
        return f"{body}{risk_note}".strip()

    def inventory(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "summary": self.summary,
            "risk": self.risk.value,
            "reversibility": self.reversibility.value,
            "requires": list(self.requires),
            "timeout_s": self.timeout_s,
            "tags": list(self.tags),
            "parameters": self.parameters,
            "model_visible": self.model_visible,
        }

    def __repr__(self) -> str:  # pragma: no cover
        return f"<{type(self).__name__} {self.name} risk={self.risk.value}>"


# ---------------------------------------------------------------------------
# schema helpers — small enough to be readable, strict enough to be useful
# ---------------------------------------------------------------------------


def object_schema(
    properties: dict[str, Any],
    *,
    required: list[str] | None = None,
    description: str = "",
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    if description:
        schema["description"] = description
    return schema


def string_prop(description: str, *, enum: list[str] | None = None, default: str | None = None) -> dict[str, Any]:
    prop: dict[str, Any] = {"type": "string", "description": description}
    if enum:
        prop["enum"] = enum
    if default is not None:
        prop["default"] = default
    return prop


def int_prop(description: str, *, minimum: int | None = None, maximum: int | None = None, default: int | None = None) -> dict[str, Any]:
    prop: dict[str, Any] = {"type": "integer", "description": description}
    if minimum is not None:
        prop["minimum"] = minimum
    if maximum is not None:
        prop["maximum"] = maximum
    if default is not None:
        prop["default"] = default
    return prop


def bool_prop(description: str, *, default: bool | None = None) -> dict[str, Any]:
    prop: dict[str, Any] = {"type": "boolean", "description": description}
    if default is not None:
        prop["default"] = default
    return prop


def array_prop(description: str, *, items: str = "string", max_items: int | None = None) -> dict[str, Any]:
    prop: dict[str, Any] = {"type": "array", "description": description, "items": {"type": items}}
    if max_items is not None:
        prop["maxItems"] = max_items
    return prop


def _compact_json(value: Any, limit: int = 900) -> str:
    import json

    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


__all__ = [
    "Tool",
    "ToolResult",
    "ToolContext",
    "MAX_MODEL_OUTPUT",
    "object_schema",
    "string_prop",
    "int_prop",
    "bool_prop",
    "array_prop",
]