"""Computer-use tests: key parsing, the null-argument fix and the `computer` tool.

The actual SendInput calls move the real pointer, so they are not exercised here; the
pure parsing and the registry's argument handling are.
"""

from __future__ import annotations

import asyncio

from arc.config import Settings
from arc.security.policy import SecurityPolicy
from arc.tools.base import Tool, ToolResult, int_prop, object_schema
from arc.tools.registry import ToolRegistry
from arc.types import Risk
from arc.vision import input as input_mod


def _settings(**overrides) -> Settings:
    values = dict(
        providers=[],
        routing={},
        load_dotenv_providers=False,
        load_config_files=False,
        _env_file=None,
    )
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# key parsing (pure)
# ---------------------------------------------------------------------------


def test_parse_single_key() -> None:
    assert input_mod.parse_keys("enter") == ([], 0x0D)
    assert input_mod.parse_keys("tab") == ([], 0x09)


def test_parse_chord() -> None:
    modifiers, key = input_mod.parse_keys("ctrl+s")
    assert modifiers == [0x11]
    assert key == ord("S")

    modifiers, key = input_mod.parse_keys("ctrl+shift+alt+f4")
    assert modifiers == [0x11, 0x10, 0x12]
    assert key == 0x73


def test_key_aliases_are_normalised() -> None:
    assert input_mod.resolve_key("page-down") == 0x22
    assert input_mod.resolve_key("Page Down") == 0x22
    assert input_mod.resolve_key("ESC") == 0x1B
    assert input_mod.resolve_key("7") == ord("7")
    assert input_mod.resolve_key("alt+f4") is None  # not a single key token
    assert input_mod.resolve_key("nonsense") is None


# ---------------------------------------------------------------------------
# registry: null args and the new tool
# ---------------------------------------------------------------------------


class _EchoTool(Tool):
    name = "echo_null"
    summary = "echo for tests"
    description = "echo for tests"
    parameters = object_schema({"value": int_prop("v"), "optional": int_prop("o")})
    risk = Risk.LOW
    requires: list[str] = []

    async def run(self, ctx, value: int = 0, optional: int = 0, **_) -> ToolResult:  # type: ignore[override]
        return ToolResult.success(f"value={value} optional={optional}")


def test_registry_treats_null_as_absent() -> None:
    settings = _settings()
    registry = ToolRegistry(settings=settings, policy=SecurityPolicy(settings))
    registry.register(_EchoTool())
    # An explicit null for an optional integer used to fail validation outright.
    result = asyncio.run(
        registry.invoke("echo_null", {"value": 5, "optional": None}, auto_approve=True)
    )
    assert result.ok, result.error
    assert "value=5" in result.output and "optional=0" in result.output


def test_computer_tool_registered() -> None:
    from arc.tools import build_all_tools

    names = {tool.name for tool in build_all_tools()}
    assert "computer" in names
    assert "cursor_move" in names


def test_name_aliases_bridge_digits_and_words() -> None:
    from arc.vision.uia import name_aliases

    assert "Five" in name_aliases("5")
    assert "5" in name_aliases("Five")
    assert "+" in name_aliases("Plus")
    assert "Equals" in name_aliases("=")
    assert name_aliases("") == []
    assert name_aliases("Save") == ["Save"]


def _ctx(settings):
    from arc.events import get_event_bus
    from arc.tools.base import ToolContext

    return ToolContext(settings=settings, policy=SecurityPolicy(settings), bus=get_event_bus())


def test_ui_click_refuses_blind_zero(tmp_path) -> None:
    """A planner that fills x/y with 0 placeholders must not click the top-left corner."""
    from arc.tools import build_all_tools

    settings = _settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    registry = ToolRegistry(settings=settings, policy=SecurityPolicy(settings))
    registry.register_all(build_all_tools())
    result = asyncio.run(
        registry.invoke("ui_click", {"x": 0, "y": 0}, ctx=_ctx(settings), auto_approve=True)
    )
    assert not result.ok
    assert "(0,0)" in (result.error or "")


def test_ui_click_prefers_name_over_coordinates(tmp_path, monkeypatch) -> None:
    """When a name is given, coordinates must be ignored (no blind click)."""
    from arc.tools import build_all_tools
    from arc.vision import uia

    calls = {"find": 0, "coords": 0}

    def fake_find(**kwargs):
        calls["find"] += 1
        return []

    def forbidden_click(*args, **kwargs):
        calls["coords"] += 1
        raise AssertionError("a coordinate click must not happen when a name is given")

    monkeypatch.setattr(uia, "find", fake_find)
    monkeypatch.setattr(uia, "click_at", forbidden_click)
    monkeypatch.setattr(uia, "click_point", forbidden_click)

    settings = _settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    registry = ToolRegistry(settings=settings, policy=SecurityPolicy(settings))
    registry.register_all(build_all_tools())

    result = asyncio.run(
        registry.invoke(
            "ui_click",
            {"name": "definitely-not-here-xyz", "x": 0, "y": 0},
            ctx=_ctx(settings),
            auto_approve=True,
        )
    )
    assert not result.ok
    assert "no clickable control matched" in (result.error or "")
    assert calls["find"] == 1 and calls["coords"] == 0