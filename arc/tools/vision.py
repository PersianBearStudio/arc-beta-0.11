"""Perception tools: capture, read, act.

Structural first: :class:`UiClickTool` resolves an element through UI Automation and
uses its automation pattern. Coordinate clicking exists but is explicitly labelled as
a fallback in the result, so the transcript shows when the agent had to guess.

OCR is deliberately layered: local Tesseract when installed, otherwise the configured
vision model. The result always names the engine that answered.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from arc.llm.types import ChatMessage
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
from arc.util import truncate

#: A free-form element reference produced by ui_find / ui_tree.
_ELEMENT_PROP = {
    "type": "object",
    "description": "An element reference returned by ui_find or ui_tree.",
    "additionalProperties": True,
}


def _artifact(ctx: ToolContext, kind: str, path: Path, label: str) -> dict[str, Any]:
    return {"kind": kind, "path": str(path), "label": label}


class ScreenCaptureTool(Tool):
    name = "screen_capture"
    summary = "Take a screenshot"
    description = (
        "Capture a monitor, a region, or a specific window to a PNG file and return its "
        "path. Monitor 0 is the union of all displays; 1 is the primary."
    )
    parameters = object_schema(
        {
            "monitor": int_prop("Monitor index (0 = all displays, 1 = primary).", minimum=0, maximum=8, default=1),
            "window_title": string_prop("Capture the first window whose title contains this text."),
            "window_handle": int_prop("Capture this window handle (hwnd).", minimum=1),
            "region": string_prop("Explicit region as 'x,y,width,height'."),
            "label": string_prop("Short label stored with the artifact."),
        }
    )
    risk = Risk.LOW
    requires = ["screen.capture"]
    tags = ["vision", "screen"]
    timeout_s = 30

    async def run(
        self,
        ctx: ToolContext,
        monitor: int = 1,
        window_title: str = "",
        window_handle: int | None = None,
        region: str = "",
        label: str = "",
        **_: Any,
    ) -> ToolResult:
        from arc.vision import capture as cap
        from arc.vision import uia

        ctx.check_cancel()
        destination = ctx.artifact_path(f"screen-{int(time.time())}.png")
        try:
            if region:
                parts = [int(part.strip()) for part in region.split(",")]
                if len(parts) != 4:
                    return ToolResult.failure("region must be 'x,y,width,height'")
                capture = await run_blocking(
                    cap.capture_screen,
                    destination,
                    region=(parts[0], parts[1], parts[2], parts[3]),
                    label=label or "region",
                )
            elif window_handle:
                capture = await run_blocking(
                    cap.capture_window, destination, window_handle, label=label or "window"
                )
            elif window_title:
                windows = await run_blocking(uia.find, name=window_title, control_type="Window", max_results=5)
                if not windows:
                    return ToolResult.failure(f"no window whose title contains {window_title!r}")
                hwnd = int(windows[0].get("hwnd") or 0)
                if not hwnd:
                    return ToolResult.failure("the matched window has no usable handle")
                capture = await run_blocking(
                    cap.capture_window, destination, hwnd, label=label or windows[0].get("name", "")
                )
            else:
                capture = await run_blocking(
                    cap.capture_screen, destination, monitor=monitor, label=label or f"monitor-{monitor}"
                )
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"capture failed: {exc}")

        return ToolResult.success(
            f"screenshot saved to {capture.path} ({capture.width}x{capture.height})",
            data=capture.to_dict(),
            artifacts=[_artifact(ctx, "screenshot", capture.path, capture.label or "screenshot")],
        )


class ScreenOcrTool(Tool):
    name = "screen_ocr"
    summary = "Read text from an image or the screen"
    description = (
        "Extract text from a screenshot using local OCR when available, otherwise the "
        "configured vision model. Reports which engine produced the text."
    )
    parameters = object_schema(
        {
            "image_path": string_prop("Existing image file. Captures the screen when omitted."),
            "monitor": int_prop("Monitor to capture when image_path is omitted.", minimum=0, maximum=8, default=1),
            "language": string_prop("Tesseract language code (e.g. 'eng', 'fas').", default="eng"),
        }
    )
    risk = Risk.LOW
    requires = ["screen.ocr"]
    tags = ["vision", "ocr", "screen"]
    timeout_s = 90

    async def run(
        self,
        ctx: ToolContext,
        image_path: str = "",
        monitor: int = 1,
        language: str = "eng",
        **_: Any,
    ) -> ToolResult:
        from arc.vision import capture as cap
        from arc.vision import ocr as ocr_module

        ctx.check_cancel()
        artifacts: list[dict[str, Any]] = []
        if image_path:
            target = Path(image_path)
            if not target.is_absolute():
                target = ctx.workdir / target
            if not target.exists():
                return ToolResult.failure(f"image not found: {target}")
        else:
            target = ctx.artifact_path(f"ocr-{int(time.time())}.png")
            try:
                capture = await run_blocking(cap.capture_screen, target, monitor=monitor, label="ocr")
                target = capture.path
                artifacts.append(_artifact(ctx, "screenshot", target, "ocr source"))
            except Exception as exc:  # noqa: BLE001
                return ToolResult.failure(f"capture failed: {exc}")

        if ocr_module.local_available():
            try:
                result = await run_blocking(ocr_module.ocr_file, target, language=language)
                if result.text.strip():
                    return ToolResult.success(
                        result.text,
                        data=result.to_dict(),
                        artifacts=artifacts,
                    )
            except Exception as exc:  # noqa: BLE001
                ctx.bus.log("warning", f"local OCR failed, trying the vision model: {exc}")

        # Vision-model fallback.
        if ctx.llm is None:
            return ToolResult.failure(
                "no OCR engine available: install Tesseract + pytesseract, or configure a vision model",
                data={"engines": ocr_module.engines()},
            )
        try:
            text = await _vision_text(ctx, target, "Transcribe all visible text exactly, preserving line breaks.")
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(
                f"no OCR engine could read this image ({exc}). "
                "Install Tesseract or configure a vision-capable model.",
                data={"engines": ocr_module.engines()},
            )
        return ToolResult.success(
            text, data={"engine": "vision-model", "text": text}, artifacts=artifacts
        )


class ScreenDescribeTool(Tool):
    name = "screen_describe"
    summary = "Ask a vision model what is on screen"
    description = (
        "Capture the screen (or use an existing image) and ask a vision-capable model a "
        "question about it. Use for 'what is this dialog', 'where is the save button'. "
        "Remote vision models receive the image, so cloud upload must be enabled."
    )
    parameters = object_schema(
        {
            "question": string_prop("What to ask about the image.", default="Describe the screen and any open dialog."),
            "image_path": string_prop("Existing image file. Captures the screen when omitted."),
            "monitor": int_prop("Monitor to capture.", minimum=0, maximum=8, default=1),
            "max_dimension": int_prop("Downscale the longest edge to this many pixels.", minimum=400, maximum=2400, default=1400),
        }
    )
    risk = Risk.MEDIUM
    requires = ["screen.capture", "network"]
    tags = ["vision", "screen", "model"]
    timeout_s = 120

    async def run(
        self,
        ctx: ToolContext,
        question: str = "Describe the screen and any open dialog.",
        image_path: str = "",
        monitor: int = 1,
        max_dimension: int = 1400,
        **_: Any,
    ) -> ToolResult:
        from arc.vision import capture as cap
        from arc.vision import privacy

        if ctx.llm is None:
            return ToolResult.failure("no model manager is available in this context")

        # Privacy gate: pixels leaving the machine needs explicit permission.
        provider = _vision_provider(ctx.llm)
        allowed, reason = privacy.evaluate(ctx.settings, provider)
        if not allowed:
            return ToolResult.failure(reason, data={"blocked": True, "privacy": True})

        artifacts: list[dict[str, Any]] = []
        if image_path:
            target = Path(image_path) if Path(image_path).is_absolute() else ctx.workdir / image_path
            if not target.exists():
                return ToolResult.failure(f"image not found: {target}")
        else:
            target = ctx.artifact_path(f"vision-{int(time.time())}.png")
            try:
                capture = await run_blocking(cap.capture_screen, target, monitor=monitor, label="vision")
                target = capture.path
                artifacts.append(_artifact(ctx, "screenshot", target, "vision input"))
            except Exception as exc:  # noqa: BLE001
                return ToolResult.failure(f"capture failed: {exc}")

        try:
            url = await run_blocking(cap.data_url, target, max_dim=max_dimension)
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"cannot encode the image: {exc}")

        try:
            message = ChatMessage(role="user", content=question, images=[url])
            result = await ctx.llm.chat(
                [message],
                role="vision",
                temperature=0.1,
                max_tokens=1200,
                session_id=ctx.session_id,
                mission_id=ctx.mission_id,
            )
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(
                f"vision model call failed: {exc}. Configure a vision-capable model "
                "(a model with supports_vision = true in its roles)."
            )
        return ToolResult.success(
            result.text,
            data={"model": result.model, "provider": result.provider, "image": str(target)},
            artifacts=artifacts,
            metrics={"latency_ms": result.latency_ms},
        )


class UiWindowsTool(Tool):
    name = "ui_windows"
    summary = "List open windows"
    description = "List top-level windows with title, handle and geometry. Use before capturing a specific window."
    parameters = object_schema(
        {"include_hidden": bool_prop("Include minimised and offscreen windows.", default=False)}
    )
    risk = Risk.LOW
    requires = ["ui.read"]
    tags = ["vision", "uia"]
    timeout_s = 20

    async def run(self, ctx: ToolContext, include_hidden: bool = False, **_: Any) -> ToolResult:
        from arc.vision import uia

        try:
            windows = await run_blocking(uia.list_windows, include_hidden=include_hidden)
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"UI Automation unavailable: {exc}")
        if not windows:
            return ToolResult.failure(
                "no windows found", data={"windows": [], "health": uia.backend_health()}
            )
        lines = [f"{len(windows)} window(s):"]
        for window in windows:
            rect = window.get("rect") or [0, 0, 0, 0]
            lines.append(
                f"  hwnd={window.get('hwnd')} pid={window.get('pid')} "
                f"{window.get('name')!r} "
                f"@({rect[0]},{rect[1]},{rect[2] - rect[0]}x{rect[3] - rect[1]})"
            )
        return ToolResult.success("\n".join(lines), data={"windows": windows})


class UiTreeTool(Tool):
    name = "ui_tree"
    summary = "Dump the UI Automation tree"
    description = (
        "Return the structural tree of the desktop or one window: controls with names, "
        "types, automation ids, geometry and values. This is how you 'see' an application "
        "without screenshots."
    )
    parameters = object_schema(
        {
            "window_handle": int_prop("Restrict to this window handle.", minimum=1),
            "depth": int_prop("Maximum depth.", minimum=1, maximum=8, default=4),
            "max_nodes": int_prop("Maximum nodes.", minimum=10, maximum=800, default=300),
            "interesting_only": bool_prop("Only interactive/meaningful control types.", default=False),
            "include_offscreen": bool_prop("Include offscreen elements.", default=True),
        }
    )
    risk = Risk.LOW
    requires = ["ui.read"]
    tags = ["vision", "uia"]
    timeout_s = 40

    async def run(
        self,
        ctx: ToolContext,
        window_handle: int | None = None,
        depth: int = 4,
        max_nodes: int = 300,
        interesting_only: bool = False,
        include_offscreen: bool = True,
        **_: Any,
    ) -> ToolResult:
        from arc.vision import uia

        try:
            tree = await run_blocking(
                uia.walk,
                hwnd=window_handle,
                max_depth=depth,
                max_nodes=max_nodes,
                interesting_only=interesting_only,
                include_offscreen=include_offscreen,
            )
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"UI Automation unavailable: {exc}")
        rendered = uia.element_summary(tree["nodes"], limit=max_nodes)
        header = f"{tree['count']} element(s)" + (" (truncated)" if tree["truncated"] else "")
        return ToolResult.success(f"{header}\n{rendered}", data=tree)


class UiFindTool(Tool):
    name = "ui_find"
    summary = "Find UI controls by name or type"
    description = (
        "Search the UI Automation tree for controls. Returns element references that "
        "ui_click / ui_type / ui_focus accept directly."
    )
    parameters = object_schema(
        {
            "name": string_prop("Visible label / text of the control (case-insensitive substring)."),
            "control_type": string_prop("Control type, e.g. ButtonControl, EditControl."),
            "automation_id": string_prop("Exact automation id."),
            "window_handle": int_prop("Restrict to this window.", minimum=1),
            "exact": bool_prop("Require an exact name match.", default=False),
            "interactive_only": bool_prop("Only interactive controls.", default=True),
            "max_results": int_prop("Maximum matches.", minimum=1, maximum=50, default=10),
        }
    )
    risk = Risk.LOW
    requires = ["ui.read"]
    tags = ["vision", "uia"]
    timeout_s = 30

    async def run(
        self,
        ctx: ToolContext,
        name: str = "",
        control_type: str = "",
        automation_id: str = "",
        window_handle: int | None = None,
        exact: bool = False,
        interactive_only: bool = True,
        max_results: int = 10,
        **_: Any,
    ) -> ToolResult:
        from arc.vision import uia

        if not any([name, control_type, automation_id]):
            return ToolResult.failure("provide at least one of name, control_type or automation_id")
        try:
            matches = await run_blocking(
                uia.find,
                name=name,
                control_type=control_type,
                automation_id=automation_id,
                hwnd=window_handle,
                exact=exact,
                interactive_only=interactive_only,
                max_results=max_results,
            )
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"UI Automation unavailable: {exc}")
        if not matches:
            return ToolResult.failure(
                f"no control matched name={name!r} type={control_type!r} id={automation_id!r}",
                data={"matches": []},
            )
        lines = [f"{len(matches)} match(es):"]
        for index, match in enumerate(matches, start=1):
            rect = match.get("rect") or [0, 0, 0, 0]
            lines.append(
                f"{index}. {match['control_type']} {match['name']!r} "
                f"@({rect[0]},{rect[1]},{rect[2] - rect[0]}x{rect[3] - rect[1]}) "
                f"path={match['path']}"
            )
        return ToolResult.success(
            "\n".join(lines), data={"matches": matches, "best": matches[0]}
        )


class UiClickTool(Tool):
    name = "ui_click"
    summary = "Click a UI control"
    description = (
        "Activate a UI control. Prefer passing `name` (e.g. 'Save', 'Five', 'OK') or an "
        "`element` from ui_find — the control is located through UI Automation and activated "
        "structurally (no pointer movement). Only pass x/y when you have real coordinates from "
        "ui_find / ui_tree; guessed coordinates, and (0,0), are refused."
    )
    parameters = object_schema(
        {
            "element": _ELEMENT_PROP,
            "name": string_prop("Control label to locate when no element is given."),
            "control_type": string_prop("Optional control type filter."),
            "window_handle": int_prop("Restrict the search to this window.", minimum=1),
            "x": int_prop("Explicit screen x (fallback only).", minimum=0),
            "y": int_prop("Explicit screen y (fallback only).", minimum=0),
        }
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.RECOVERABLE
    requires = ["ui.control"]
    tags = ["vision", "uia", "interaction"]
    timeout_s = 45

    async def run(
        self,
        ctx: ToolContext,
        element: dict[str, Any] | None = None,
        name: str = "",
        control_type: str = "",
        window_handle: int | None = None,
        x: int | None = None,
        y: int | None = None,
        **_: Any,
    ) -> ToolResult:
        from arc.vision import uia

        target = element
        if target is None and (name or control_type):
            matches = await run_blocking(
                uia.find,
                name=name,
                control_type=control_type,
                hwnd=window_handle,
                max_results=5,
                interactive_only=True,
            )
            if not matches:
                return ToolResult.failure(f"no clickable control matched {name or control_type!r}")
            target = matches[0]

        if target is not None:
            await _glide(ctx, rect=target.get("rect"), press=True)
            outcome = await run_blocking(uia.invoke, target)
            if not outcome.ok and target.get("name"):
                # The element reference went stale. Re-locate by name and try again instead
                # of failing or falling back to a guessed coordinate.
                matches = await run_blocking(
                    uia.find,
                    name=str(target.get("name")),
                    control_type=str(target.get("control_type") or ""),
                    hwnd=window_handle,
                    max_results=5,
                    interactive_only=True,
                )
                if matches:
                    outcome = await run_blocking(uia.invoke, matches[0])
            return _action_result(outcome)

        # Only a coordinate click is left. Guard against a planner that fills x/y with 0
        # placeholders and clicks blindly in the top-left corner.
        if x is None or y is None:
            return ToolResult.failure(
                "provide an element, a name/control_type to locate, or explicit x and y"
            )
        if int(x) == 0 and int(y) == 0:
            return ToolResult.failure(
                "refusing to click blindly at (0,0). Locate the control first (ui_find with a "
                "name) or pass real coordinates from ui_find / ui_tree."
            )
        await _glide(ctx, x=x, y=y, press=True)
        clicker = uia.click_point if _cursor_on(ctx) else uia.click_at
        outcome = await run_blocking(clicker, int(x), int(y))
        return _action_result(outcome, fallback_note="clicked raw coordinates — no element grounding")


class UiTypeTool(Tool):
    name = "ui_type"
    summary = "Type into a control"
    description = (
        "Enter text into a control via its value pattern, falling back to keystrokes. "
        "Pass an element from ui_find or a control name."
    )
    parameters = object_schema(
        {
            "text": string_prop("Text to enter."),
            "element": _ELEMENT_PROP,
            "name": string_prop("Control label to locate when no element is given."),
            "control_type": string_prop("Optional control type filter."),
            "window_handle": int_prop("Restrict the search to this window.", minimum=1),
            "submit": bool_prop("Press Enter afterwards.", default=False),
        },
        required=["text"],
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.RECOVERABLE
    requires = ["ui.control"]
    tags = ["vision", "uia", "interaction"]
    timeout_s = 45

    async def run(
        self,
        ctx: ToolContext,
        text: str,
        element: dict[str, Any] | None = None,
        name: str = "",
        control_type: str = "EditControl",
        window_handle: int | None = None,
        submit: bool = False,
        **_: Any,
    ) -> ToolResult:
        from arc.vision import uia

        target = element
        if target is None:
            matches = await run_blocking(
                uia.find,
                name=name,
                control_type=control_type,
                hwnd=window_handle,
                max_results=5,
                interactive_only=True,
            )
            if not matches:
                return ToolResult.failure(
                    f"no editable control matched name={name!r} type={control_type!r}"
                )
            target = matches[0]

        await _glide(ctx, rect=target.get("rect"))
        outcome = await run_blocking(uia.set_text, target, text)
        if not outcome.ok:
            return _action_result(outcome)
        if submit:
            await run_blocking(uia.set_text, target, "{Enter}")
        return _action_result(outcome)


class UiFocusTool(Tool):
    name = "ui_focus"
    summary = "Bring a control or window into focus"
    description = "Focus a control so subsequent keystrokes reach it."
    parameters = object_schema(
        {
            "element": _ELEMENT_PROP,
            "name": string_prop("Control or window label to focus."),
            "window_handle": int_prop("Restrict the search to this window.", minimum=1),
        }
    )
    risk = Risk.MEDIUM
    reversibility = Reversibility.REVERSIBLE
    requires = ["ui.control"]
    tags = ["vision", "uia", "interaction"]
    timeout_s = 30

    async def run(
        self,
        ctx: ToolContext,
        element: dict[str, Any] | None = None,
        name: str = "",
        window_handle: int | None = None,
        **_: Any,
    ) -> ToolResult:
        from arc.vision import uia

        target = element
        if target is None:
            matches = await run_blocking(
                uia.find, name=name, hwnd=window_handle, max_results=5, interactive_only=False
            )
            if not matches:
                return ToolResult.failure(f"no control matched {name!r}")
            target = matches[0]
        await _glide(ctx, rect=target.get("rect"))
        outcome = await run_blocking(uia.focus, target)
        return _action_result(outcome)


class CursorTool(Tool):
    name = "cursor_move"
    summary = "Move the visible virtual pointer"
    description = (
        "Move the on-screen virtual pointer to a screen position or a UI element, optionally "
        "clicking it. It works alongside the user's real mouse — structural clicks do not move "
        "the physical cursor. Use it in cursor mode to show where you are acting."
    )
    parameters = object_schema(
        {
            "element": _ELEMENT_PROP,
            "x": int_prop("Screen x to point at (used when no element is given).", minimum=0),
            "y": int_prop("Screen y to point at.", minimum=0),
            "click": bool_prop("Click the target after moving there.", default=False),
            "label": string_prop("What the pointer is being moved to, for the transcript."),
        }
    )
    risk = Risk.LOW
    reversibility = Reversibility.REVERSIBLE
    requires = ["ui.control"]
    tags = ["vision", "cursor", "interaction"]
    timeout_s = 30

    async def run(
        self,
        ctx: ToolContext,
        element: dict[str, Any] | None = None,
        x: int | None = None,
        y: int | None = None,
        click: bool = False,
        label: str = "",
        **_: Any,
    ) -> ToolResult:
        from arc.vision import cursor as cursor_mod
        from arc.vision import uia

        controller = cursor_mod.get_cursor_controller()
        if not cursor_mod.available():
            return ToolResult.failure(
                "the virtual cursor is unavailable on this system (needs Windows + Pillow)"
            )
        if not controller.enabled:
            return ToolResult.failure(
                "cursor mode is off — the virtual pointer overlay is disabled. Use the "
                "`computer` tool for real mouse and keyboard control instead, or ask the "
                "user to turn on the virtual pointer toggle in the A.R.C UI."
            )

        if element is not None and element.get("rect"):
            rect = element["rect"]
            tx = (float(rect[0]) + float(rect[2])) / 2.0
            ty = (float(rect[1]) + float(rect[3])) / 2.0
        elif x is not None and y is not None:
            tx, ty = float(x), float(y)
        else:
            return ToolResult.failure("provide an element with a rect, or explicit x and y")

        await run_blocking(controller.move_to, tx, ty)
        controller.press()
        if click:
            outcome = await run_blocking(uia.click_point, int(tx), int(ty))
            return _action_result(outcome, fallback_note="virtual pointer clicked the target")
        return ToolResult.success(
            f"pointer moved to ({int(tx)}, {int(ty)})" + (f" — {label}" if label else ""),
            data={"x": int(tx), "y": int(ty), "clicked": False, "label": label},
        )


class ScreenDiffTool(Tool):
    name = "screen_diff"
    summary = "Compare two screenshots"
    description = (
        "Report what changed between two screenshots: overall change ratio, changed cells "
        "and a bounding box. Use it to confirm that a click or keystroke did something."
    )
    parameters = object_schema(
        {"before": string_prop("Path to the earlier image."), "after": string_prop("Path to the later image.")},
        required=["before", "after"],
    )
    risk = Risk.LOW
    requires = ["screen.capture"]
    tags = ["vision", "diff"]
    timeout_s = 30

    async def run(self, ctx: ToolContext, before: str, after: str, **_: Any) -> ToolResult:
        from arc.vision import diff

        first = Path(before) if Path(before).is_absolute() else ctx.workdir / before
        second = Path(after) if Path(after).is_absolute() else ctx.workdir / after
        for path in (first, second):
            if not path.exists():
                return ToolResult.failure(f"image not found: {path}")
        try:
            result = await run_blocking(diff.compare_images, first, second)
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"diff failed: {exc}")
        return ToolResult.success(result.summary(), data=result.to_dict())


class UiWaitTool(Tool):
    name = "ui_wait_for"
    summary = "Wait for a control to appear"
    description = "Poll the UI Automation tree until a named control exists or the timeout expires."
    parameters = object_schema(
        {
            "name": string_prop("Control label to wait for."),
            "control_type": string_prop("Optional control type filter."),
            "window_handle": int_prop("Restrict to this window.", minimum=1),
            "timeout_s": int_prop("How long to wait.", minimum=1, maximum=60, default=10),
        },
        required=["name"],
    )
    risk = Risk.LOW
    requires = ["ui.read"]
    tags = ["vision", "uia"]
    timeout_s = 70

    async def run(
        self,
        ctx: ToolContext,
        name: str,
        control_type: str = "",
        window_handle: int | None = None,
        timeout_s: int = 10,
        **_: Any,
    ) -> ToolResult:
        from arc.vision import uia

        deadline = time.time() + max(1, min(int(timeout_s), 60))
        attempts = 0
        while time.time() < deadline:
            ctx.check_cancel()
            attempts += 1
            try:
                matches = await run_blocking(
                    uia.find,
                    name=name,
                    control_type=control_type,
                    hwnd=window_handle,
                    max_results=3,
                    interactive_only=False,
                )
            except Exception as exc:  # noqa: BLE001
                return ToolResult.failure(f"UI Automation unavailable: {exc}")
            if matches:
                return ToolResult.success(
                    f"found {matches[0]['control_type']} {matches[0]['name']!r} after {attempts} probe(s)",
                    data={"element": matches[0], "attempts": attempts},
                )
            await _sleep(0.6)
        return ToolResult.failure(
            f"timed out after {timeout_s}s waiting for {name!r}", data={"attempts": attempts}
        )


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _action_result(outcome: Any, *, fallback_note: str = "") -> ToolResult:
    data = outcome.to_dict()
    if fallback_note:
        data["note"] = fallback_note
    if outcome.ok:
        message = f"{outcome.method}: {outcome.detail}"
        if outcome.fallback_used and not fallback_note:
            message += " (coordinate fallback)"
        return ToolResult.success(message, data=data)
    return ToolResult.failure(f"{outcome.method} failed: {outcome.detail}", data=data)


def _cursor_on(ctx: ToolContext) -> bool:
    settings = getattr(ctx, "settings", None)
    cursor_settings = getattr(settings, "cursor", None)
    return bool(cursor_settings and cursor_settings.enabled)


async def _glide(
    ctx: ToolContext,
    *,
    rect: Any = None,
    x: float | None = None,
    y: float | None = None,
    press: bool = False,
) -> bool:
    """Fly the virtual pointer to a target before a structural action.

    Returns True when the pointer actually moved. Any problem (mode off, no display,
    overlay failed) returns False so the action itself still proceeds.
    """
    if not _cursor_on(ctx):
        return False
    from arc.vision import cursor as cursor_mod

    if not cursor_mod.available():
        return False
    controller = cursor_mod.get_cursor_controller()
    if not controller.enabled:
        return False
    if rect:
        tx = (float(rect[0]) + float(rect[2])) / 2.0
        ty = (float(rect[1]) + float(rect[3])) / 2.0
    elif x is not None and y is not None:
        tx, ty = float(x), float(y)
    else:
        return False
    try:
        await run_blocking(controller.move_to, tx, ty)
        if press:
            controller.press()
        return True
    except Exception:  # noqa: BLE001 - the overlay must never break an action
        return False


async def _vision_text(ctx: ToolContext, image_path: Path, prompt: str) -> str:
    from arc.vision import capture as cap
    from arc.vision import privacy

    provider = _vision_provider(ctx.llm)
    allowed, reason = privacy.evaluate(ctx.settings, provider)
    if not allowed:
        raise PermissionError(reason)

    url = await run_blocking(cap.data_url, image_path, max_dim=1600)
    message = ChatMessage(role="user", content=prompt, images=[url])
    result = await ctx.llm.chat(
        [message],
        role="vision",
        temperature=0.0,
        max_tokens=1500,
        session_id=ctx.session_id,
        mission_id=ctx.mission_id,
        reasoning_effort="low",
    )
    return truncate(result.text, 12_000)


def _vision_provider(llm: Any) -> Any:
    """The provider that would answer a vision call, without probing the network."""
    try:
        candidates = llm.candidates("vision", need_vision=True)
        if candidates:
            return candidates[0][0]
    except Exception:  # noqa: BLE001
        pass
    try:
        vision = llm.settings.vision_candidates()
        if vision:
            return vision[0][0]
    except Exception:  # noqa: BLE001
        pass
    return None


async def _sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)



class SendImageTool(Tool):
    name = "send_image"
    summary = "Show an image to the user in the chat"
    description = (
        "Attach an image file to your reply so the user sees it directly in the chat. "
        "Use it after screen_capture or browser_screenshot, or with any PNG/JPG/WebP/GIF "
        "file, whenever the user asks you to send a picture or an image is the answer."
    )
    parameters = object_schema(
        {
            "path": string_prop("Path to the image file to show."),
            "caption": string_prop("Short caption shown with the image."),
        },
        required=["path"],
    )
    risk = Risk.LOW
    tags = ["vision", "image", "chat"]
    timeout_s = 20

    async def run(self, ctx: ToolContext, path: str, caption: str = "", **_: Any) -> ToolResult:
        target = Path(path).expanduser()
        if not target.is_absolute():
            target = ctx.workdir / target
        if not target.exists():
            return ToolResult.failure(f"image not found: {target}")
        if target.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
            return ToolResult.failure(f"not an image file: {target.name}")
        label = (caption or "").strip() or target.name
        return ToolResult.success(
            f"image sent to the user: {target}",
            data={"path": str(target), "caption": label},
            artifacts=[{"kind": "image", "path": str(target), "label": label}],
        )


def build_vision_tools() -> list[Tool]:
    return [
        ScreenCaptureTool(),
        SendImageTool(),
        ScreenOcrTool(),
        ScreenDescribeTool(),
        ScreenDiffTool(),
        UiWindowsTool(),
        UiTreeTool(),
        UiFindTool(),
        UiClickTool(),
        UiTypeTool(),
        UiFocusTool(),
        CursorTool(),
        UiWaitTool(),
    ]


__all__ = [
    "ScreenCaptureTool",
    "SendImageTool",
    "ScreenOcrTool",
    "ScreenDescribeTool",
    "ScreenDiffTool",
    "UiWindowsTool",
    "UiTreeTool",
    "UiFindTool",
    "UiClickTool",
    "UiTypeTool",
    "UiFocusTool",
    "CursorTool",
    "UiWaitTool",
    "build_vision_tools",
]