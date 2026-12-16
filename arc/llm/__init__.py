"""Model routing and transport.

The kernel asks for a *role*, never for a vendor. See
:class:`~arc.llm.manager.ModelManager` for how candidates are chosen and how
failover works.
"""

from __future__ import annotations

from arc.config import ModelConfig, ProviderConfig, Settings, get_settings
from arc.llm.json_utils import extract_json_object
from arc.llm.manager import ModelManager
from arc.llm.types import (
    ChatMessage,
    ChatRequest,
    ChatResult,
    ModelRef,
    ProviderHealth,
    StreamChunk,
    ToolCallRequest,
    ToolSpec,
    Usage,
    estimate_messages_tokens,
    estimate_tokens,
    parse_arguments,
)

__all__ = [
    "ModelManager",
    "get_manager",
    "set_manager",
    "ChatMessage",
    "ChatRequest",
    "ChatResult",
    "ChatResult",
    "StreamChunk",
    "ToolSpec",
    "ToolCallRequest",
    "Usage",
    "ModelRef",
    "ProviderHealth",
    "ModelConfig",
    "ProviderConfig",
    "Settings",
    "estimate_tokens",
    "estimate_messages_tokens",
    "parse_arguments",
    "extract_json_object",
]

_manager: ModelManager | None = None


def get_manager() -> ModelManager:
    """Process-wide manager singleton."""
    global _manager
    if _manager is None:
        _manager = ModelManager(get_settings())
    return _manager


def set_manager(manager: ModelManager | None) -> None:
    global _manager
    _manager = manager