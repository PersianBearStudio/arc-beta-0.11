"""Tool system: framework, validation, registry and the built-in tool inventory.

``build_all_tools()`` is the single place the built-in capability set is assembled.
Adding a tool means implementing it and appending it here — nothing else needs to
know it exists.
"""

from __future__ import annotations

from typing import Any

from arc.config import Settings
from arc.security.approvals import ApprovalBroker
from arc.security.policy import SecurityPolicy
from arc.tools.base import (
    Tool,
    ToolContext,
    ToolResult,
    array_prop,
    bool_prop,
    int_prop,
    object_schema,
    string_prop,
)
from arc.tools.filesystem import (
    FsDeleteTool,
    FsListTool,
    FsMkdirTool,
    FsMoveTool,
    FsReadTool,
    FsSearchTool,
    FsWriteTool,
)
from arc.tools.registry import InvocationRecord, ToolRegistry, ToolStats
from arc.tools.shell import (
    AppLaunchTool,
    ProcessKillTool,
    ProcessListTool,
    ShellCmdTool,
    ShellRunTool,
    ShellSessionTool,
)
from arc.tools.system import ClipboardGetTool, ClipboardSetTool, SystemInfoTool, WorkspaceSetTool
from arc.tools.validate import coerce_scalars, validate
from arc.tools.web import WebFetchTool, WebSearchTool

__all__ = [
    "Tool",
    "ToolContext",
    "ToolResult",
    "ToolRegistry",
    "ToolStats",
    "InvocationRecord",
    "default_registry",
    "build_all_tools",
    "object_schema",
    "string_prop",
    "int_prop",
    "bool_prop",
    "array_prop",
    "validate",
    "coerce_scalars",
]


def build_all_tools() -> list[Tool]:
    """Instantiate every built-in tool.

    Tools whose optional dependency is missing still register — they report the gap
    honestly at call time instead of vanishing from the inventory.
    """
    tools: list[Tool] = [
        # filesystem
        FsListTool(),
        FsReadTool(),
        FsWriteTool(),
        FsMkdirTool(),
        FsMoveTool(),
        FsDeleteTool(),
        FsSearchTool(),
        # shell / process / apps
        ShellRunTool(),
        ShellSessionTool(),
        ShellCmdTool(),
        ProcessListTool(),
        ProcessKillTool(),
        AppLaunchTool(),
        # system
        SystemInfoTool(),
        WorkspaceSetTool(),
        ClipboardGetTool(),
        ClipboardSetTool(),
        # web
        WebFetchTool(),
        WebSearchTool(),
    ]

    # Optional capability groups register lazily so a missing dependency never
    # prevents the core from starting.
    try:
        from arc.tools.vision import build_vision_tools

        tools.extend(build_vision_tools())
    except Exception:  # noqa: BLE001 - pragma: no cover
        pass
    try:
        from arc.tools.browser import build_browser_tools

        tools.extend(build_browser_tools())
    except Exception:  # noqa: BLE001 - pragma: no cover
        pass
    try:
        from arc.tools.development import build_development_tools

        tools.extend(build_development_tools())
    except Exception:  # noqa: BLE001 - pragma: no cover
        pass
    try:
        from arc.tools.coding import build_coding_tools

        tools.extend(build_coding_tools())
    except Exception:  # noqa: BLE001 - pragma: no cover
        pass
    try:
        from arc.tools.memory_tools import build_memory_tools

        tools.extend(build_memory_tools())
    except Exception:  # noqa: BLE001 - pragma: no cover
        pass
    try:
        from arc.tools.schedule_tools import build_schedule_tools

        tools.extend(build_schedule_tools())
    except Exception:  # noqa: BLE001 - pragma: no cover
        pass
    try:
        from arc.tools.computer import build_computer_tools

        tools.extend(build_computer_tools())
    except Exception:  # noqa: BLE001 - pragma: no cover
        pass
    return tools


def default_registry(
    *,
    settings: Settings,
    policy: SecurityPolicy | None = None,
    bus: Any = None,
    memory: Any = None,
    approvals: ApprovalBroker | None = None,
    llm: Any = None,
    scheduler: Any = None,
) -> ToolRegistry:
    registry = ToolRegistry(
        settings=settings,
        policy=policy,
        bus=bus,
        memory=memory,
        approvals=approvals,
        llm=llm,
        scheduler=scheduler,
    )
    registry.register_all(build_all_tools())
    return registry