"""Security: policy, approvals, redaction.

The three together enforce "least privilege, human in the loop, no secret leakage".
"""

from __future__ import annotations

from arc.security.approvals import (
    ApprovalBroker,
    ApprovalDecision,
    ApprovalRequest,
    auto_deny_prompter,
)
from arc.security.policy import CAPABILITIES, PolicyDecision, SecurityPolicy, preview_diff, summarize_call
from arc.security.redaction import looks_secret, redact_obj, redact_text, redact_value

__all__ = [
    "SecurityPolicy",
    "PolicyDecision",
    "CAPABILITIES",
    "summarize_call",
    "preview_diff",
    "ApprovalBroker",
    "ApprovalRequest",
    "ApprovalDecision",
    "auto_deny_prompter",
    "redact_text",
    "redact_obj",
    "redact_value",
    "looks_secret",
]