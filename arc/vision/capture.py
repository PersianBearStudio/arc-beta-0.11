"""Screen capture.

``mss`` grabs raw frames fast; Pillow encodes them. Captures are DPI-aware: we ask
Windows for physical pixels so what the model sees matches what a click at those
coordinates will hit.

Every capture is written to the artifacts directory and returned as a path, so a
mission can cite evidence after the fact instead of relying on a transient buffer.
"""

from __future__ import annotations

import ctypes
import io
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arc.errors import CapabilityMissing
from arc.logging_setup import get_logger
from arc.runtime import require_module

log = get_logger(__name__)

IS_WINDOWS = sys.platform == "win32"
_DPI_SET = False


def _ensure_dpi_aware() -> None:
    """Physical-pixel coordinates are what UI Automation reports."""
    global _DPI_SET
    if _DPI_SET or not IS_WINDOWS:
        return
    _DPI_SET = True
    try:
        # PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            try:
                ctypes.windll.user32.SetProcessDPIAware()  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001
                pass


@dataclass(slots=True)
class Capture:
    path: Path
    width: int
    height: int
    monitor: int
    origin: tuple[int, int]
    captured_at: float
    label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "width": self.width,
            "height": self.height,
            "monitor": self.monitor,
            "origin": list(self.origin),
            "captured_at": self.captured_at,
            "label": self.label,
        }


def _mss():
    return require_module("mss", "screen.capture", "pip install mss")


def _mss_class(module: Any) -> Any:
    """mss renamed its class from ``mss`` to ``MSS``; use whichever exists."""
    return getattr(module, "MSS", None) or module.mss


def list_monitors() -> list[dict[str, int]]:
    """``[{'index': 0, 'left':.., 'top':.., 'width':.., 'height':..}]``; index 0 is the union."""
    mss_module = _mss()
    _ensure_dpi_aware()
    with _mss_class(mss_module)() as sct:
        return [
            {
                "index": index,
                "left": int(monitor["left"]),
                "top": int(monitor["top"]),
                "width": int(monitor["width"]),
                "height": int(monitor["height"]),
            }
            for index, monitor in enumerate(sct.monitors)
        ]


def capture_screen(
    destination: Path,
    *,
    monitor: int = 1,
    label: str = "",
    region: tuple[int, int, int, int] | None = None,
) -> Capture:
    """Capture a monitor (or a region) to a PNG file.

    ``monitor=0`` captures the union of all monitors; ``1`` is the primary display.
    """
    mss_module = _mss()
    _ensure_dpi_aware()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with _mss_class(mss_module)() as sct:
        monitors = sct.monitors
        if region is not None:
            left, top, width, height = region
            box = {"left": left, "top": top, "width": width, "height": height}
            origin = (left, top)
        else:
            if monitor < 0 or monitor >= len(monitors):
                raise ValueError(f"monitor {monitor} does not exist (found {len(monitors) - 1})")
            box = monitors[monitor]
            origin = (int(box["left"]), int(box["top"]))
        frame = sct.grab(box)
        png_bytes = mss_module.tools.to_png(frame.rgb, frame.size)
    destination.write_bytes(png_bytes)
    _stamp_virtual_cursor(destination, origin)
    return Capture(
        path=destination,
        width=int(frame.width),
        height=int(frame.height),
        monitor=monitor,
        origin=origin,
        captured_at=time.time(),
        label=label,
    )


def _stamp_virtual_cursor(destination: Path, origin: tuple[int, int]) -> None:
    """Burn the visible virtual pointer into the capture.

    ``BitBlt`` of the screen does not include the mouse cursor or a layered overlay
    window, so a screenshot taken while the agent works shows no pointer at all — the
    agent cannot verify its own movement and ``screen_diff`` reports "no change". We draw
    the pointer at its real position instead: honest, and it makes the movement visible
    in the evidence.
    """
    try:
        from arc.vision import cursor as cursor_mod

        controller = cursor_mod.get_cursor_controller()
        if not controller.enabled:
            return
        position = controller.status().get("position")
        if not position:
            return
        x = int(position["x"]) - int(origin[0])
        y = int(position["y"]) - int(origin[1])
        from PIL import Image, ImageDraw

        with Image.open(destination) as raw:
            image = raw.convert("RGBA")
        if not (0 <= x < image.width and 0 <= y < image.height):
            return
        draw = ImageDraw.Draw(image, "RGBA")
        points = [(x, y), (x - 14, y - 8), (x - 9, y), (x - 14, y + 8)]
        draw.polygon(points, fill=(46, 230, 214, 235), outline=(255, 255, 255, 230))
        draw.line([points[0], points[2]], fill=(255, 255, 255, 200), width=1)
        image.convert("RGB").save(destination)
    except Exception as exc:  # noqa: BLE001 - decoration must never break a capture
        log.debug("could not stamp the virtual cursor: %s", exc)


def capture_window(
    destination: Path, hwnd: int, *, label: str = ""
) -> Capture:
    """Capture a specific top-level window by handle."""
    if not IS_WINDOWS:
        raise CapabilityMissing("screen.capture.window", "window capture is Windows-only")
    rect = window_rect(hwnd)
    if rect is None:
        raise ValueError(f"cannot read the rectangle of window {hwnd}")
    left, top, right, bottom = rect
    if right <= left or bottom <= top:
        raise ValueError(f"window {hwnd} is minimised or has zero size")
    return capture_screen(
        destination,
        region=(left, top, right - left, bottom - top),
        label=label or f"window-{hwnd}",
    )


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if not IS_WINDOWS:
        return None
    try:
        from ctypes import wintypes

        rect = wintypes.RECT()
        if not ctypes.windll.user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):  # type: ignore[attr-defined]
            return None
        return (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:  # noqa: BLE001
        return None


def foreground_window() -> dict[str, Any] | None:
    if not IS_WINDOWS:
        return None
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        length = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        return {"hwnd": int(hwnd), "title": buffer.value, "rect": window_rect(hwnd)}
    except Exception:  # noqa: BLE001
        return None


def image_bytes(path: Path, *, max_dim: int = 1600, fmt: str = "PNG") -> bytes:
    """Load, optionally downscale, and re-encode an image for a vision model."""
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover
        raise CapabilityMissing("screen.image", "pip install Pillow") from exc
    with Image.open(path) as image:
        if max(image.size) > max_dim:
            ratio = max_dim / max(image.size)
            image = image.resize(
                (max(1, int(image.width * ratio)), max(1, int(image.height * ratio))),
                Image.LANCZOS,
            )
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, format=fmt)
        return buffer.getvalue()


def data_url(path: Path, *, max_dim: int = 1600) -> str:
    import base64

    payload = base64.b64encode(image_bytes(path, max_dim=max_dim)).decode("ascii")
    return f"data:image/png;base64,{payload}"


__all__ = [
    "Capture",
    "capture_screen",
    "capture_window",
    "list_monitors",
    "window_rect",
    "foreground_window",
    "image_bytes",
    "data_url",
    "IS_WINDOWS",
]