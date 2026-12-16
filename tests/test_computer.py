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


# ---------------------------------------------------------------------------
# computer tool routing (input monkeypatched; nothing touches the real desktop)
# ---------------------------------------------------------------------------


def _computer(settings):
    from arc.tools import build_all_tools

    registry = ToolRegistry(settings=settings, policy=SecurityPolicy(settings))
    registry.register_all(build_all_tools())
    return registry


def _fake_input(monkeypatch, calls):
    monkeypatch.setattr(input_mod, "available", lambda: True)
    monkeypatch.setattr(
        input_mod, "foreground", lambda hwnd: calls.setdefault("foreground", hwnd) is not None
    )

    def fake_click(x, y, **kwargs):
        calls["click"] = (x, y, kwargs)
        return {"x": x, "y": y}

    def fake_type(text):
        calls["type"] = text
        return len(text)

    monkeypatch.setattr(input_mod, "click", fake_click)
    monkeypatch.setattr(input_mod, "type_text", fake_type)
    monkeypatch.setattr(input_mod, "press_keys", lambda combo: calls.setdefault("keys", combo) or combo)
    monkeypatch.setattr(
        input_mod, "scroll", lambda x, y, **kw: calls.setdefault("scroll", (x, y, kw)) or {"x": x}
    )
    monkeypatch.setattr(
        input_mod, "drag", lambda fx, fy, tx, ty, **kw: calls.setdefault("drag", (fx, fy, tx, ty)) or {}
    )
    monkeypatch.setattr(input_mod, "move_to", lambda x, y: calls.setdefault("move", (x, y)))


def test_computer_click_raises_window_and_uses_element_centre(tmp_path, monkeypatch) -> None:
    calls: dict = {}
    _fake_input(monkeypatch, calls)
    settings = _settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    registry = _computer(settings)
    element = {"rect": [100, 100, 200, 160], "hwnd": 555}
    result = asyncio.run(
        registry.invoke(
            "computer",
            {"action": "click", "element": element},
            ctx=_ctx(settings),
            auto_approve=True,
        )
    )
    assert result.ok, result.error
    assert calls["click"][0] == 150 and calls["click"][1] == 130
    assert calls.get("foreground") == 555


def test_computer_type_and_key(tmp_path, monkeypatch) -> None:
    calls: dict = {}
    _fake_input(monkeypatch, calls)
    settings = _settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    registry = _computer(settings)
    typed = asyncio.run(
        registry.invoke(
            "computer",
            {"action": "type", "text": "hello", "window_handle": 9},
            ctx=_ctx(settings),
            auto_approve=True,
        )
    )
    assert typed.ok and calls.get("type") == "hello" and calls.get("foreground") == 9
    pressed = asyncio.run(
        registry.invoke(
            "computer", {"action": "key", "keys": "ctrl+s"}, ctx=_ctx(settings), auto_approve=True
        )
    )
    assert pressed.ok and calls.get("keys") == "ctrl+s"


def test_computer_rejects_unknown_action_and_blind_click(tmp_path, monkeypatch) -> None:
    _fake_input(monkeypatch, {})
    settings = _settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    registry = _computer(settings)
    unknown = asyncio.run(
        registry.invoke("computer", {"action": "teleport"}, ctx=_ctx(settings), auto_approve=True)
    )
    assert not unknown.ok and "unknown action" in (unknown.error or "")
    blind = asyncio.run(
        registry.invoke(
            "computer", {"action": "click", "x": 0, "y": 0}, ctx=_ctx(settings), auto_approve=True
        )
    )
    assert not blind.ok and "(0,0)" in (blind.error or "")


def test_computer_drag_needs_destination(tmp_path, monkeypatch) -> None:
    calls: dict = {}
    _fake_input(monkeypatch, calls)
    settings = _settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    registry = _computer(settings)
    result = asyncio.run(
        registry.invoke(
            "computer",
            {"action": "drag", "x": 10, "y": 20},
            ctx=_ctx(settings),
            auto_approve=True,
        )
    )
    assert not result.ok and "to_x" in (result.error or "")