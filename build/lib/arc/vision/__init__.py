"""Perception subsystem: seeing the screen and reading the interface.

Public surface:

* :mod:`arc.vision.capture` — DPI-aware screen/window grabs
* :mod:`arc.vision.uia`     — UI Automation tree, search and structural actions
* :mod:`arc.vision.ocr`     — local OCR (Tesseract) with an honest capability probe
* :mod:`arc.vision.diff`    — pixel diffing to confirm an action had an effect
"""

from __future__ import annotations

from arc.vision.capture import (
    Capture,
    capture_screen,
    capture_window,
    data_url,
    foreground_window,
    image_bytes,
    list_monitors,
    window_rect,
)
from arc.vision.cursor import (
    CursorController,
    get_cursor_controller,
    reset_cursor_controller,
)
from arc.vision.cursor import available as cursor_available
from arc.vision.diff import ChangedCell, DiffResult, compare_images
from arc.vision.ocr import OcrResult, local_available, ocr_file
from arc.vision.ocr import engines as ocr_engines
from arc.vision.uia import (
    ActionResult,
    ElementRef,
    active_window,
    click_at,
    click_point,
    control_at,
    element_summary,
    find,
    focus,
    list_windows,
    resolve,
    set_text,
    walk,
)
from arc.vision.uia import available as uia_available
from arc.vision.uia import backend_health as uia_health
from arc.vision.uia import invoke as uia_invoke

__all__ = [
    "Capture",
    "capture_screen",
    "capture_window",
    "data_url",
    "image_bytes",
    "list_monitors",
    "window_rect",
    "foreground_window",
    "DiffResult",
    "ChangedCell",
    "compare_images",
    "OcrResult",
    "ocr_file",
    "local_available",
    "ocr_engines",
    "ElementRef",
    "ActionResult",
    "walk",
    "find",
    "resolve",
    "uia_invoke",
    "set_text",
    "focus",
    "click_at",
    "click_point",
    "control_at",
    "list_windows",
    "active_window",
    "element_summary",
    "uia_available",
    "uia_health",
    "CursorController",
    "cursor_available",
    "get_cursor_controller",
    "reset_cursor_controller",
]