"""Browser control tests against a real Chromium instance.

Local HTML files are served through ``file://`` URLs, so no network is required and
the test exercises the actual Playwright transport, the actual session manager and
the actual tool wrappers.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from arc.browser import session as browser_session

pytestmark = pytest.mark.skipif(
    not browser_session.available(), reason="playwright is not installed"
)


SAMPLE_PAGE = """<!doctype html>
<html><head><title>ARC Test Page</title></head>
<body>
  <h1>Control panel</h1>
  <label for="name">Your name</label>
  <input id="name" name="name" placeholder="type here" aria-label="Your name">
  <button id="go" onclick="document.getElementById('out').textContent='clicked:' + document.getElementById('name').value">Run</button>
  <p id="out">idle</p>
  <a href="https://example.com/">Example</a>
</body></html>
"""


def _write_page(tmp_path: Path) -> Path:
    page = tmp_path / "page.html"
    page.write_text(SAMPLE_PAGE, encoding="utf-8")
    return page


def test_browser_is_reported_installed():
    assert browser_session.available()
    assert browser_session.install_hint()


def test_open_read_click_type_roundtrip(settings, tmp_path):
    page_path = _write_page(tmp_path)
    url = page_path.as_uri()

    async def go():
        try:
            summary = await browser_session.goto(url, settings)
            assert "ARC Test Page" in summary.title
            assert "Control panel" in summary.text
            assert any(link["text"] == "Example" for link in summary.links)
            assert summary.buttons, "the Run button must be discovered"
            assert summary.inputs, "the name input must be discovered"

            await browser_session.type_text(settings, selector="#name", value="Arman")
            await browser_session.click(settings, selector="#go")
            await browser_session.wait_for(settings, selector="#out", timeout_ms=5_000)
            page = await browser_session.ensure_page(settings)
            text = await page.inner_text("#out")
            assert text == "clicked:Arman"

            await browser_session.click(settings, text="Example")
            return True
        finally:
            await browser_session.close_browser()

    assert asyncio.run(go()) is True


def test_click_by_role_and_name(settings, tmp_path):
    page_path = _write_page(tmp_path)

    async def go():
        try:
            await browser_session.goto(page_path.as_uri(), settings)
            message = await browser_session.click(settings, role="button", name="Run")
            assert "clicked" in message
        finally:
            await browser_session.close_browser()

    asyncio.run(go())


def test_browser_tool_reports_unavailable_gracefully(settings, tmp_path):
    """The tool layer must not crash when Playwright is absent."""
    import arc.browser as browser_module

    original = browser_module.available
    browser_module.available = lambda: False  # type: ignore[assignment]
    try:
        from arc.events import EventBus
        from arc.security.policy import SecurityPolicy
        from arc.tools.base import ToolContext
        from arc.tools.browser import BrowserOpenTool

        policy = SecurityPolicy(settings)
        ctx = ToolContext(settings=settings, policy=policy, bus=EventBus())
        result = asyncio.run(BrowserOpenTool().run(ctx, url="https://example.com"))
        assert not result.ok
        assert "playwright" in (result.error or "").lower()
    finally:
        browser_module.available = original  # type: ignore[assignment]


def test_status_reports_state():
    status = browser_session.status()
    assert status["library"] is True
    assert "running" in status

def test_typing_falls_back_when_the_label_does_not_exist(settings, tmp_path):
    """Models guess labels from translated UIs; a miss must not fail the step."""
    page_path = _write_page(tmp_path)

    async def go():
        try:
            await browser_session.goto(page_path.as_uri(), settings)
            message = await browser_session.type_text(
                settings, label="چیزی که وجود ندارد", value="fallback"
            )
            assert "first visible input" in message
            page = await browser_session.ensure_page(settings)
            assert await page.input_value("#name") == "fallback"
        finally:
            await browser_session.close_browser()

    asyncio.run(go())


def test_typing_still_prefers_a_real_label(settings, tmp_path):
    page_path = _write_page(tmp_path)

    async def go():
        try:
            await browser_session.goto(page_path.as_uri(), settings)
            message = await browser_session.type_text(settings, label="Your name", value="Arman")
            assert "label" in message
        finally:
            await browser_session.close_browser()

    asyncio.run(go())


def test_navigation_recovers_after_the_browser_is_killed(settings, tmp_path):
    """A crashed/closed browser must be rebuilt, not surfaced as a dead mission."""
    page_path = _write_page(tmp_path)

    async def go():
        try:
            await browser_session.goto(page_path.as_uri(), settings)
            # Simulate the user closing the window.
            await browser_session.close_browser()
            summary = await browser_session.goto(page_path.as_uri(), settings)
            assert "ARC Test Page" in summary.title
        finally:
            await browser_session.close_browser()

    asyncio.run(go())


def test_networkidle_request_degrades_instead_of_hanging(settings, tmp_path):
    page_path = _write_page(tmp_path)

    async def go():
        try:
            summary = await browser_session.goto(page_path.as_uri(), settings, wait_until="networkidle")
            assert summary.wait_used in {"networkidle", "domcontentloaded"}
            assert "Control panel" in summary.text
        finally:
            await browser_session.close_browser()

    asyncio.run(go())
