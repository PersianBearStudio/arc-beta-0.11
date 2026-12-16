"""Browser automation control.

Complements the vision tools: this drives a *browser* through its own automation
protocol, which is precise and scriptable, while ``screen_*``/``ui_*`` handle
arbitrary desktop applications.
"""

from __future__ import annotations

from arc.browser.session import (
    PageSummary,
    available,
    back,
    click,
    close_browser,
    ensure_page,
    evaluate,
    goto,
    install_hint,
    press_key,
    screenshot,
    status,
    summarize,
    type_text,
    wait_for,
)

__all__ = [
    "PageSummary",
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
]