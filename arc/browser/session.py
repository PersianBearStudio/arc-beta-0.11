"""Browser control through Playwright.

One persistent Chromium session per process, driven from the async event loop. The
session is bound to the loop that created it: if the loop changes (a test harness
running ``asyncio.run`` per case), the session is torn down rather than reused
across dead loops.

Element addressing prefers ARIA roles and visible text over CSS selectors, because
that is both more robust and closer to how a person would describe the target.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from typing import Any

from arc.errors import CapabilityMissing
from arc.logging_setup import get_logger
from arc.runtime import try_import

from .steel_browser import steel_session

log = get_logger(__name__)

_playwright = None
_browser = None
_context = None
_page = None
_steel_scope: ExitStack | None = None
_session_loop: asyncio.AbstractEventLoop | None = None
_lock: asyncio.Lock | None = None


def available() -> bool:
    return try_import("playwright.async_api") is not None


def install_hint() -> str:
    return "pip install playwright  &&  python -m playwright install chromium"


def _require():
    module = try_import("playwright.async_api")
    if module is None:
        raise CapabilityMissing("browser.control", install_hint())
    return module


@contextmanager
def _steel_browser_scope():
    """Keep the Steel session (when configured) open for the browser session."""
    with steel_session() as cdp_url:
        yield cdp_url


def _release_steel_scope() -> None:
    """Release the active Steel session, if one was opened."""
    global _steel_scope
    scope, _steel_scope = _steel_scope, None
    if scope is not None:
        try:
            scope.close()
        except Exception:  # noqa: BLE001
            log.info("browser: could not release the Steel session")


async def _shutdown_browser(*, stop_playwright: bool) -> None:
    """Close the browser, stop the driver when asked and release the Steel session."""
    global _playwright, _browser, _context, _page
    browser = _browser
    context = _context
    driver = _playwright if stop_playwright else None
    _browser = _context = _page = None
    if stop_playwright:
        _playwright = None
    try:
        if browser is not None:
            try:
                if context is not None:
                    await context.close()
            finally:
                await browser.close()
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            if driver is not None:
                await driver.stop()
        except Exception:  # noqa: BLE001
            pass
        _release_steel_scope()


@dataclass(slots=True)
class PageSummary:
    url: str
    title: str
    text: str
    links: list[dict[str, str]] = field(default_factory=list)
    inputs: list[dict[str, str]] = field(default_factory=list)
    buttons: list[dict[str, str]] = field(default_factory=list)
    captured_at: float = 0.0
    wait_used: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "text": self.text,
            "links": self.links,
            "inputs": self.inputs,
            "buttons": self.buttons,
            "captured_at": self.captured_at,
            "wait_used": self.wait_used,
        }


async def _get_lock() -> asyncio.Lock:
    global _lock, _session_loop
    loop = asyncio.get_running_loop()
    if _lock is None or _session_loop is not loop:
        _lock = asyncio.Lock()
        _session_loop = loop
    return _lock


async def ensure_page(settings: Any) -> Any:
    """Start Chromium if needed and return the active page."""
    global _playwright, _browser, _context, _page, _session_loop, _steel_scope
    lock = await _get_lock()
    async with lock:
        loop = asyncio.get_running_loop()
        if _session_loop is not loop:
            # A previous event loop is gone; nothing from it is reusable.
            _playwright = _browser = _context = _page = None
            _release_steel_scope()
            _session_loop = loop

        # A browser or context can die while the *page object* still looks open
        # (crash, closed window, killed process). Detect that before using it.
        if _browser is not None and not getattr(_browser, "is_connected", lambda: False)():
            log.info("browser disconnected; rebuilding the session")
            await _reset_session()
        elif _context is not None:
            try:
                _ = _context.pages  # raises once the context is closed
            except Exception:  # noqa: BLE001
                log.info("browser context closed; rebuilding the session")
                await _reset_session()

        if _page is not None and not _page.is_closed():
            return _page

        api = _require()
        if _playwright is None:
            _playwright = await api.async_playwright().start()
        browser_settings = getattr(settings, "browser", None)
        headless = bool(getattr(browser_settings, "headless", False))
        channel = str(getattr(browser_settings, "channel", "") or "")
        launch: dict[str, Any] = {"headless": headless}
        if channel:
            launch["channel"] = channel
        scope = ExitStack()
        cdp_url = scope.enter_context(_steel_browser_scope())
        _steel_scope = scope
        if cdp_url:
            try:
                browser = await _playwright.chromium.connect_over_cdp(cdp_url)
            except Exception:  # noqa: BLE001
                _release_steel_scope()
                raise CapabilityMissing(
                    "browser.control",
                    "Could not connect to the remote browser session",
                ) from None
        else:
            try:
                browser = await _playwright.chromium.launch(**launch)
            except Exception as exc:  # noqa: BLE001
                _release_steel_scope()
                raise CapabilityMissing(
                    "browser.control",
                    f"Chromium could not start ({exc}). Run: {install_hint()}",
                ) from exc
        _browser = browser
        try:
            if cdp_url:
                _context = _browser.contexts[0]
                _context.set_default_timeout(int(getattr(browser_settings, "timeout_ms", 20_000)))
                _page = _context.pages[0] if _context.pages else await _context.new_page()
                log.info("browser: connected to the remote session")
            else:
                width = int(getattr(browser_settings, "viewport_width", 1440))
                height = int(getattr(browser_settings, "viewport_height", 900))
                _context = await _browser.new_context(viewport={"width": width, "height": height})
                _context.set_default_timeout(int(getattr(browser_settings, "timeout_ms", 20_000)))
                _page = await _context.new_page()
                log.info("browser: launched chromium (headless=%s)", headless)
        except Exception:  # noqa: BLE001
            await _shutdown_browser(stop_playwright=False)
            raise
        return _page


async def _reset_session() -> None:
    """Tear down a dead session without touching the Playwright driver itself."""
    await _shutdown_browser(stop_playwright=False)


def _looks_closed(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(
        marker in text
        for marker in ("has been closed", "target page", "target closed", "browser has been closed")
    )


async def _with_recovery(settings: Any, operation: Any) -> Any:
    """Run an operation, rebuilding the browser once if the session died."""
    page = await ensure_page(settings)
    try:
        return await operation(page)
    except Exception as exc:  # noqa: BLE001
        if not _looks_closed(exc):
            raise
        log.info("browser session died mid-action; rebuilding and retrying: %s", exc)
        await _reset_session()
        page = await ensure_page(settings)
        return await operation(page)


async def close_browser() -> None:
    await _shutdown_browser(stop_playwright=True)


async def goto(url: str, settings: Any, *, wait_until: str = "domcontentloaded") -> PageSummary:
    if not url.startswith(("http://", "https://", "file://", "about:")):
        url = "https://" + url
    used = {"wait": wait_until}

    async def navigate(page: Any) -> PageSummary:
        try:
            await page.goto(url, wait_until=wait_until)
        except Exception as exc:  # noqa: BLE001
            # Chat apps, dashboards and video calls never reach `networkidle`, so a
            # request for it would guarantee a timeout. Degrade and say so.
            if wait_until != "domcontentloaded" and "timeout" in str(exc).lower():
                log.info("navigation to %s never reached %r; retrying after DOM load", url, wait_until)
                await page.goto(url, wait_until="domcontentloaded")
                used["wait"] = "domcontentloaded"
            else:
                raise
        return await summarize(page)

    summary = await _with_recovery(settings, navigate)
    summary.wait_used = used["wait"]
    return summary


async def summarize(page: Any, *, max_text: int = 6_000) -> PageSummary:
    url = page.url
    try:
        title = await page.title()
    except Exception:  # noqa: BLE001
        title = ""
    try:
        text = await page.inner_text("body")
    except Exception:  # noqa: BLE001
        try:
            text = await page.content()
        except Exception:  # noqa: BLE001
            text = ""
    text = " ".join(text.split())[:max_text]

    links: list[dict[str, str]] = []
    try:
        for anchor in (await page.query_selector_all("a[href]"))[:40]:
            label = (await anchor.inner_text() or "").strip()
            href = await anchor.get_attribute("href")
            if href:
                links.append({"text": label[:80], "href": href[:300]})
    except Exception:  # noqa: BLE001
        pass

    inputs: list[dict[str, str]] = []
    try:
        for index, element in enumerate((await page.query_selector_all("input, textarea, select"))[:30]):
            inputs.append(
                {
                    "index": str(index),
                    "tag": (await element.evaluate("el => el.tagName.toLowerCase()")) or "",
                    "type": (await element.get_attribute("type")) or "",
                    "name": (await element.get_attribute("name")) or "",
                    "placeholder": (await element.get_attribute("placeholder")) or "",
                    "aria_label": (await element.get_attribute("aria-label")) or "",
                }
            )
    except Exception:  # noqa: BLE001
        pass

    buttons: list[dict[str, str]] = []
    try:
        for element in (await page.query_selector_all("button, [role=button], input[type=submit]"))[:30]:
            label = (await element.inner_text() or "").strip()
            if not label:
                label = (await element.get_attribute("value")) or (await element.get_attribute("aria-label")) or ""
            if label:
                buttons.append({"text": label[:80]})
    except Exception:  # noqa: BLE001
        pass

    return PageSummary(
        url=url, title=title, text=text, links=links, inputs=inputs, buttons=buttons,
        captured_at=time.time(),
    )


async def click(settings: Any, *, selector: str = "", text: str = "", role: str = "", name: str = "") -> str:
    page = await ensure_page(settings)
    if selector:
        await page.click(selector)
        return f"clicked selector {selector!r}"
    if role and name:
        await page.get_by_role(role, name=name).first.click()
        return f"clicked {role} named {name!r}"
    if text:
        await page.get_by_text(text, exact=False).first.click()
        return f"clicked text {text!r}"
    raise ValueError("provide selector, text, or role+name")


async def type_text(
    settings: Any,
    *,
    selector: str = "",
    text: str = "",
    label: str = "",
    value: str = "",
    submit: bool = False,
) -> str:
    page = await ensure_page(settings)
    target = None
    used = ""

    if selector:
        candidate = page.locator(selector).first
        try:
            await candidate.wait_for(state="visible", timeout=4_000)
            target, used = candidate, f"selector {selector!r}"
        except Exception:  # noqa: BLE001
            target = None

    if target is None and label:
        candidate = page.get_by_label(label).first
        try:
            await candidate.wait_for(state="visible", timeout=4_000)
            target, used = candidate, f"label {label!r}"
        except Exception:  # noqa: BLE001
            # The model often guesses a label from a translated UI. Rather than fail
            # the whole step, fall back to the first visible field on the page.
            log.info("no field labelled %r; falling back to the first visible input", label)
            target = None

    if target is None:
        target = page.locator("input:visible, textarea:visible, [contenteditable='true']").first
        used = "the first visible input (label/selector did not match)"

    await target.fill(value)
    if submit:
        await target.press("Enter")
    return f"typed {len(value)} characters into {used}" + (" and pressed Enter" if submit else "")


async def press_key(settings: Any, key: str) -> str:
    page = await ensure_page(settings)
    await page.keyboard.press(key)
    return f"pressed {key}"


async def screenshot(settings: Any, destination: Any, *, full_page: bool = True) -> Any:
    page = await ensure_page(settings)
    destination.parent.mkdir(parents=True, exist_ok=True)
    await page.screenshot(path=str(destination), full_page=full_page)
    return destination


async def evaluate(settings: Any, script: str) -> Any:
    page = await ensure_page(settings)
    return await page.evaluate(script)


async def wait_for(settings: Any, selector: str = "", text: str = "", timeout_ms: int = 15_000) -> str:
    page = await ensure_page(settings)
    if selector:
        await page.wait_for_selector(selector, timeout=timeout_ms)
        return f"selector {selector!r} appeared"
    if text:
        await page.get_by_text(text, exact=False).first.wait_for(timeout=timeout_ms)
        return f"text {text!r} appeared"
    raise ValueError("provide selector or text")


async def back(settings: Any) -> str:
    page = await ensure_page(settings)
    await page.go_back()
    return f"went back to {page.url}"


def status() -> dict[str, Any]:
    return {
        "library": available(),
        "installed_hint": "" if available() else install_hint(),
        "running": _page is not None and not getattr(_page, "is_closed", lambda: True)(),
        "url": getattr(_page, "url", None),
    }


__all__ = [
    "available",
    "install_hint",
    "ensure_page",
    "close_browser",
    "goto",
    "summarize",
    "click",
    "type_text",
    "press_key",
    "screenshot",
    "evaluate",
    "wait_for",
    "back",
    "status",
    "PageSummary",
]