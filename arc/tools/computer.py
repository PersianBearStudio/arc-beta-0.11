"""The ``computer`` tool: genuine mouse and keyboard control of the desktop.

This is the acting half of cursor mode. Where ``ui_click`` / ``ui_type`` act through
UI Automation (clean, no pointer movement, but only for accessible controls), this
tool posts real input events, so it works on anything — a canvas, a game, a custom
widget. The visible virtual pointer flies to the target first, then the action fires.

The user's physical cursor is restored after every pointer action by default, so the
two cursors coexist: the user's mouse stays where they left it.
"""

from __future__ import annotations

from typing import Any

from arc.runtime import run_blocking
from arc.tools.base import (
    Tool,
    ToolContext,
    ToolResult,
    bool_prop,
    int_prop,
    object_schema,
    string_prop,
)
from arc.types import Reversibility, Risk

_ELEMENT_PROP = {
    "type": "object",
    "description": "An element reference returned by ui_find or ui_tree (needs a 'rect').",
    "additionalProperties": True,
}

_ACTIONS = ("move", "click", "double_click", "right_click", "type", "key", "scroll", "drag")


def _point_from(element: dict[str, Any] | None, x: int | None, y: int | None) -> tuple[int, int] | None:
    if element is not None and element.get("rect"):
        rect = element["rect"]
        return (int((rect[0] + rect[2]) / 2), int((rect[1] + rect[3]) / 2))
    if x is not None and y is not None:
        return (int(x), int(y))
    return None


async def _glide(ctx: ToolContext, tx: int, ty: int) -> bool:
    settings = getattr(ctx, "settings", None)
    cursor_settings = getattr(settings, "cursor", None)
    if not (cursor_settings and cursor_settings.enabled):
        return False
    from arc.vision import cursor as cursor_mod

    if not cursor_mod.available():
        return False
    controller = cursor_mod.get_cursor_controller()
    if not controller.enabled:
        return False
    try:
        await run_blocking(controller.move_to, float(tx), float(ty))
        return True
    except Exception:  # noqa: BLE001
        return False


class ComputerTool(Tool):
    name = "computer"
    summary = "Drive the desktop with real mouse and keyboard input"
    description = (
        "Perform real mouse/keyboard actions on the desktop. Actions: move, click, "
        "double_click, right_click, type, key, scroll, drag. The visible virtual pointer "
        "flies to the target first. Locate controls with ui_find and pass the returned "
        "element, or pass x/y for anything without an accessibility element (canvases, "
        "games, custom UIs). Pass window_handle (or an element with an hwnd) to raise the "
        "target window first, so the action lands in the right place. The user's physical "
        "cursor is restored afterwards."
    )
    parameters = object_schema(
        {
            "action": string_prop(
                "One of: move, click, double_click, right_click, type, key, scroll, drag.",
                default="click",
            ),
            "element": _ELEMENT_PROP,
            "window_handle": int_prop(
                "Bring this window (hwnd from ui_windows / ui_find) to the front before acting.",
                minimum=1,
            ),
            "x": int_prop("Screen x of the target.", minimum=0),
            "y": int_prop("Screen y of the target.", minimum=0),
            "text": string_prop("Text to type (action=type)."),
            "keys": string_prop("Key chord for action=key, e.g. 'enter', 'ctrl+s', 'alt+f4'."),
            "button": string_prop("Mouse button: left, right, middle.", default="left"),
            "clicks": int_prop("Click count for action=click.", minimum=1, maximum=3, default=1),
            "amount": int_prop("Scroll notches for action=scroll; positive is up.", default=-3),
            "to_x": int_prop("Drag destination x (action=drag).", minimum=0),
            "to_y": int_prop("Drag destination y (action=drag).", minimum=0),
            "restore_cursor": bool_prop("Return the user's cursor afterwards.", default=True),
            "focus_first": bool_prop("Click the target once before typing.", default=False),
        },
        required=["action"],
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.RECOVERABLE
    requires = ["ui.control"]
    tags = ["computer", "cursor", "interaction"]
    timeout_s = 60

    async def run(
        self,
        ctx: ToolContext,
        action: str = "click",
        element: dict[str, Any] | None = None,
        window_handle: int | None = None,
        x: int | None = None,
        y: int | None = None,
        text: str = "",
        keys: str = "",
        button: str = "left",
        clicks: int = 1,
        amount: int = -3,
        to_x: int | None = None,
        to_y: int | None = None,
        restore_cursor: bool = True,
        focus_first: bool = False,
        **_: Any,
    ) -> ToolResult:
        from arc.vision import input as input_mod

        action = (action or "click").strip().lower()
        if action not in _ACTIONS:
            return ToolResult.failure(f"unknown action {action!r}; expected one of {', '.join(_ACTIONS)}")
        if not input_mod.available():
            return ToolResult.failure("mouse/keyboard control is Windows-only")

        # Raise the intended window first: a real click lands on whatever is on top.
        target_hwnd = window_handle or (element.get("hwnd") if element else None)
        if target_hwnd and action != "move":
            try:
                await run_blocking(input_mod.foreground, int(target_hwnd))
            except Exception:  # noqa: BLE001 - focus is best-effort
                pass

        point = _point_from(element, x, y)
        if point == (0, 0) and element is None and action in {
            "click",
            "double_click",
            "right_click",
            "drag",
        }:
            return ToolResult.failure(
                "refusing to click blindly at (0,0); locate the target (ui_find) or pass real "
                "coordinates"
            )

        try:
            if action == "type":
                if focus_first and point is not None:
                    await _glide(ctx, *point)
                    await run_blocking(input_mod.click, point[0], point[1], restore=restore_cursor)
                elif point is not None:
                    await _glide(ctx, *point)
                count = await run_blocking(input_mod.type_text, text)
                return ToolResult.success(
                    f"typed {count} character(s)", data={"action": action, "characters": count}
                )

            if action == "key":
                await run_blocking(input_mod.press_keys, keys)
                return ToolResult.success(f"pressed {keys}", data={"action": action, "keys": keys})

            if action == "scroll":
                if point is None:
                    return ToolResult.failure("scroll needs x/y or an element")
                await _glide(ctx, *point)
                info = await run_blocking(
                    input_mod.scroll, point[0], point[1], amount=int(amount)
                )
                return ToolResult.success(
                    f"scrolled {amount} notch(es) at ({point[0]}, {point[1]})", data=info
                )

            if action == "drag":
                if point is None or to_x is None or to_y is None:
                    return ToolResult.failure("drag needs a start (element or x/y) and to_x/to_y")
                await _glide(ctx, *point)
                info = await run_blocking(
                    input_mod.drag,
                    point[0],
                    point[1],
                    int(to_x),
                    int(to_y),
                    button=button,
                    restore=restore_cursor,
                )
                return ToolResult.success(
                    f"dragged from ({point[0]}, {point[1]}) to ({to_x}, {to_y})", data=info
                )

            # pointer actions need a target
            if point is None:
                return ToolResult.failure(f"action {action!r} needs an element or x/y")
            await _glide(ctx, *point)

            if action == "move":
                await run_blocking(input_mod.move_to, point[0], point[1])
                return ToolResult.success(
                    f"moved the pointer to ({point[0]}, {point[1]})",
                    data={"action": action, "x": point[0], "y": point[1]},
                )

            click_count = 2 if action == "double_click" else max(1, int(clicks))
            active_button = "right" if action == "right_click" else button
            info = await run_blocking(
                input_mod.click,
                point[0],
                point[1],
                button=active_button,
                clicks=click_count,
                restore=restore_cursor,
            )
            return ToolResult.success(
                f"{active_button} click x{click_count} at ({point[0]}, {point[1]})", data=info
            )
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"{action} failed: {exc}")


def build_computer_tools() -> list[Tool]:
    return [ComputerTool()]


__all__ = ["ComputerTool", "build_computer_tools"]