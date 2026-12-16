"""Browser tools.

Same enforcement path as everything else: capability check, risk grading, approval
when configured, audit trail. A browser is a powerful escape hatch, so
``browser_open``/``browser_click``/``browser_type`` are MEDIUM and
``browser_eval`` (arbitrary JavaScript in the page) is HIGH.
"""

from __future__ import annotations

import time
from typing import Any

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


def _unavailable(reason: str) -> ToolResult:
    from arc.browser import install_hint

    return ToolResult.failure(f"{reason}. Install with: {install_hint()}")


class BrowserOpenTool(Tool):
    name = "browser_open"
    summary = "Open a URL in the controlled browser"
    description = (
        "Navigate the automation browser to a URL and return the page title, visible text, "
        "links, inputs and buttons. Use the returned structure to decide what to click."
    )
    parameters = object_schema(
        {
            "url": string_prop("Absolute URL or a domain to open over https."),
            "wait": string_prop("When to consider navigation done.", enum=["load", "domcontentloaded", "networkidle"], default="domcontentloaded"),
        },
        required=["url"],
    )
    risk = Risk.MEDIUM
    requires = ["browser.control", "network"]
    tags = ["browser", "web"]
    timeout_s = 60

    async def run(self, ctx: ToolContext, url: str, wait: str = "domcontentloaded", **_: Any) -> ToolResult:
        from arc import browser

        if not browser.available():
            return _unavailable("Playwright is not installed")
        try:
            summary = await browser.goto(url, ctx.settings, wait_until=wait)
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"could not open {url}: {exc}")
        lines = [
            f"url: {summary.url}",
            f"title: {summary.title}",
            f"buttons: {', '.join(b['text'] for b in summary.buttons[:10]) or '(none)'}",
            f"inputs: {', '.join(i['placeholder'] or i['name'] or i['type'] for i in summary.inputs[:10]) or '(none)'}",
            "",
            truncate(summary.text, 3000),
        ]
        return ToolResult.success("\n".join(lines), data=summary.to_dict())


class BrowserReadTool(Tool):
    name = "browser_read"
    summary = "Read the current page"
    description = "Return the title, text, links, inputs and buttons of the page currently loaded."
    parameters = object_schema({})
    risk = Risk.LOW
    requires = ["browser.control"]
    tags = ["browser", "web"]
    timeout_s = 40

    async def run(self, ctx: ToolContext, **_: Any) -> ToolResult:
        from arc import browser

        if not browser.available():
            return _unavailable("Playwright is not installed")
        if not browser.status().get("running"):
            return ToolResult.failure("no page is open — call browser_open first")
        page = await browser.ensure_page(ctx.settings)
        summary = await browser.summarize(page)
        return ToolResult.success(truncate(summary.text, 6000), data=summary.to_dict())


class BrowserClickTool(Tool):
    name = "browser_click"
    summary = "Click something on the page"
    description = (
        "Click by CSS selector, by visible text, or by ARIA role + accessible name. "
        "Role+name is the most reliable; prefer it when you know what the control is."
    )
    parameters = object_schema(
        {
            "selector": string_prop("CSS selector to click."),
            "text": string_prop("Visible text of the element to click."),
            "role": string_prop("ARIA role, e.g. 'button', 'link'."),
            "name": string_prop("Accessible name when using role."),
        }
    )
    risk = Risk.MEDIUM
    requires = ["browser.control"]
    tags = ["browser", "interaction"]
    timeout_s = 45

    async def run(
        self,
        ctx: ToolContext,
        selector: str = "",
        text: str = "",
        role: str = "",
        name: str = "",
        **_: Any,
    ) -> ToolResult:
        from arc import browser

        if not browser.available():
            return _unavailable("Playwright is not installed")
        try:
            message = await browser.click(ctx.settings, selector=selector, text=text, role=role, name=name)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"click failed: {exc}")
        return ToolResult.success(message)


class BrowserTypeTool(Tool):
    name = "browser_type"
    summary = "Type into a field"
    description = "Fill an input or textarea, optionally pressing Enter to submit."
    parameters = object_schema(
        {
            "value": string_prop("Text to enter."),
            "selector": string_prop("CSS selector of the field."),
            "label": string_prop("Accessible label of the field."),
            "submit": bool_prop("Press Enter after typing.", default=False),
        },
        required=["value"],
    )
    risk = Risk.MEDIUM
    requires = ["browser.control"]
    tags = ["browser", "interaction"]
    timeout_s = 45

    async def run(
        self,
        ctx: ToolContext,
        value: str,
        selector: str = "",
        label: str = "",
        submit: bool = False,
        **_: Any,
    ) -> ToolResult:
        from arc import browser

        if not browser.available():
            return _unavailable("Playwright is not installed")
        try:
            message = await browser.type_text(
                ctx.settings, selector=selector, label=label, value=value, submit=submit
            )
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"typing failed: {exc}")
        return ToolResult.success(message)


class BrowserScreenshotTool(Tool):
    name = "browser_screenshot"
    summary = "Screenshot the page"
    description = "Capture the current page to a PNG artifact."
    parameters = object_schema({"full_page": bool_prop("Capture the whole page.", default=True)})
    risk = Risk.LOW
    requires = ["browser.control", "screen.capture"]
    tags = ["browser", "vision"]
    timeout_s = 45

    async def run(self, ctx: ToolContext, full_page: bool = True, **_: Any) -> ToolResult:
        from arc import browser

        if not browser.available():
            return _unavailable("Playwright is not installed")
        destination = ctx.artifact_path(f"page-{int(time.time())}.png")
        try:
            await browser.screenshot(ctx.settings, destination, full_page=full_page)
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"screenshot failed: {exc}")
        return ToolResult.success(
            f"page screenshot saved to {destination}",
            data={"path": str(destination)},
            artifacts=[{"kind": "screenshot", "path": str(destination), "label": "page"}],
        )


class BrowserEvalTool(Tool):
    name = "browser_eval"
    summary = "Run JavaScript in the page"
    description = (
        "Evaluate JavaScript in the page context and return the result. High risk: this "
        "can read and change anything the page can. Avoid unless no better tool fits."
    )
    parameters = object_schema({"script": string_prop("JavaScript expression to evaluate.")}, required=["script"])
    risk = Risk.HIGH
    reversibility = Reversibility.RECOVERABLE
    requires = ["browser.control"]
    tags = ["browser", "advanced"]
    timeout_s = 45

    async def run(self, ctx: ToolContext, script: str, **_: Any) -> ToolResult:
        from arc import browser

        if not browser.available():
            return _unavailable("Playwright is not installed")
        try:
            value = await browser.evaluate(ctx.settings, script)
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"evaluation failed: {exc}")
        import json

        rendered = json.dumps(value, ensure_ascii=False, default=str) if not isinstance(value, str) else value
        return ToolResult.success(truncate(rendered, 8000), data={"result": value})


class BrowserWaitTool(Tool):
    name = "browser_wait"
    summary = "Wait for content"
    description = "Wait for a selector or some visible text to appear on the page."
    parameters = object_schema(
        {
            "selector": string_prop("CSS selector to wait for."),
            "text": string_prop("Visible text to wait for."),
            "timeout_ms": int_prop("Timeout in milliseconds.", minimum=500, maximum=60_000, default=15_000),
        }
    )
    risk = Risk.LOW
    requires = ["browser.control"]
    tags = ["browser"]
    timeout_s = 70

    async def run(
        self,
        ctx: ToolContext,
        selector: str = "",
        text: str = "",
        timeout_ms: int = 15_000,
        **_: Any,
    ) -> ToolResult:
        from arc import browser

        if not browser.available():
            return _unavailable("Playwright is not installed")
        try:
            message = await browser.wait_for(ctx.settings, selector=selector, text=text, timeout_ms=timeout_ms)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"wait failed: {exc}")
        return ToolResult.success(message)


class BrowserCloseTool(Tool):
    name = "browser_close"
    summary = "Close the controlled browser"
    description = "Shut down the automation browser and release its resources."
    parameters = object_schema({})
    risk = Risk.LOW
    requires = ["browser.control"]
    tags = ["browser"]

    async def run(self, ctx: ToolContext, **_: Any) -> ToolResult:
        from arc import browser

        await browser.close_browser()
        return ToolResult.success("browser closed")


def build_browser_tools() -> list[Tool]:
    return [
        BrowserOpenTool(),
        BrowserReadTool(),
        BrowserClickTool(),
        BrowserTypeTool(),
        BrowserScreenshotTool(),
        BrowserEvalTool(),
        BrowserWaitTool(),
        BrowserCloseTool(),
    ]


__all__ = [
    "BrowserOpenTool",
    "BrowserReadTool",
    "BrowserClickTool",
    "BrowserTypeTool",
    "BrowserScreenshotTool",
    "BrowserEvalTool",
    "BrowserWaitTool",
    "BrowserCloseTool",
    "build_browser_tools",
]