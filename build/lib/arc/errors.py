"""Error taxonomy.

A single hierarchy so callers can classify failures without string matching, and
so recovery logic can ask "is this retryable?" instead of guessing.
"""

from __future__ import annotations

from typing import Any


class ArcError(Exception):
    """Base class for every error A.R.C raises deliberately."""

    retryable = False

    def __init__(self, message: str, *, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": type(self).__name__,
            "message": self.message,
            "retryable": self.retryable,
            "detail": self.detail,
        }


# --- configuration / environment -------------------------------------------


class ConfigError(ArcError):
    """Configuration is missing, malformed or contradictory."""


class CapabilityMissing(ArcError):
    """A required optional dependency or OS feature is not available."""

    def __init__(self, capability: str, hint: str = "") -> None:
        msg = f"capability unavailable: {capability}"
        if hint:
            msg += f" — {hint}"
        super().__init__(msg, detail={"capability": capability, "hint": hint})
        self.capability = capability
        self.hint = hint


# --- models / transport -----------------------------------------------------


class ProviderError(ArcError):
    """A model provider returned an error or was unreachable."""


class ProviderUnavailable(ProviderError):
    retryable = True


class ProviderRateLimited(ProviderError):
    retryable = True


class ProviderAuthError(ProviderError):
    """Bad or missing credentials — retrying will not help."""


class ProviderProtocolError(ProviderError):
    """The endpoint responded, but not in the shape we can use."""


class NoModelAvailable(ArcError):
    """Routing could not find a single usable model for the requested role."""


class AllProvidersFailed(ProviderError):
    """Every candidate in the fallback chain failed for this request."""

    def __init__(self, role: str, errors: list[str]) -> None:
        summary = "; ".join(errors[-3:]) if errors else "no candidates"
        super().__init__(
            f"all providers failed for role={role!r}: {summary}",
            detail={"role": role, "errors": errors},
        )
        self.role = role
        self.errors = errors


class ContextOverflow(ArcError):
    """The prompt does not fit the selected model's window, even after trimming."""

    def __init__(self, needed: int, limit: int) -> None:
        super().__init__(
            f"prompt needs {needed} tokens but model window is {limit}",
            detail={"needed": needed, "limit": limit},
        )


class BudgetExhausted(ArcError):
    """A mission hit its token, cost or wall-clock ceiling."""

    def __init__(self, kind: str, limit: float) -> None:
        super().__init__(f"{kind} budget exhausted (limit={limit})", detail={"kind": kind, "limit": limit})


# --- tools ------------------------------------------------------------------


class ToolError(ArcError):
    """A tool failed in a way the caller should know about."""


class ToolTimeout(ToolError):
    retryable = True


class ToolNotFound(ToolError):
    pass


class ToolArgumentsInvalid(ToolError):
    """Arguments failed JSON-Schema validation."""

    def __init__(self, tool: str, problems: list[str]) -> None:
        super().__init__(
            f"invalid arguments for {tool}: " + "; ".join(problems),
            detail={"tool": tool, "problems": problems},
        )


class PermissionDenied(ArcError):
    """Policy or the human denied the action. Never retryable."""


class ApprovalRequired(ArcError):
    """A human decision is needed before the action may proceed."""

    def __init__(self, request_id: str, risk: str, summary: str) -> None:
        super().__init__(
            f"approval required ({risk}): {summary}",
            detail={"request_id": request_id, "risk": risk, "summary": summary},
        )
        self.request_id = request_id
        self.risk = risk
        self.summary = summary


class ApprovalTimeout(ArcError):
    """Nobody answered the approval prompt in time. Default deny."""


# --- mission ----------------------------------------------------------------


class MissionError(ArcError):
    """Mission-level failure, e.g. budget or loop guard."""


class PlanInvalid(MissionError):
    """The planner produced a plan that does not satisfy the schema or guards."""

    def __init__(self, problems: list[str], raw: str = "") -> None:
        super().__init__("planner output rejected: " + "; ".join(problems), detail={"problems": problems})
        self.problems = problems
        self.raw = raw


class UnsafePlan(MissionError):
    """The plan attempts something the policy forbids outright."""


# --- memory -----------------------------------------------------------------


class MemoryStoreError(ArcError):
    """Storage-level problem (corruption, lock contention, schema drift)."""


class SchemaVersionMismatch(MemoryStoreError):
    def __init__(self, found: int, expected: int) -> None:
        super().__init__(
            f"database schema is v{found} but this build expects v{expected}",
            detail={"found": found, "expected": expected},
        )
