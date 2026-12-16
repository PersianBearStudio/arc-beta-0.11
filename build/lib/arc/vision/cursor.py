"""The virtual cursor: a second pointer that works alongside the user's mouse.

This is A.R.C's take on Codex's "background computer use". The pointer is **not** the
system mouse. It is an always-on-top, click-through, never-focused layered window that
glides along a spring-damped path and tilts toward its direction of motion, so a run
reads like a hand moving across the screen. Because it is a separate window, the real
mouse keeps working the whole time — the two cursors coexist.

Actions themselves go through UI Automation (element invoke / value patterns), which
never moves the physical pointer. The cursor is the *visible* half; accessibility is the
*acting* half. Coordinate clicks remain a labelled fallback.

Everything Win32 lives behind ``available()`` and degrades to a no-op elsewhere, so the
rest of A.R.C never has to care whether a display is present.
"""

from __future__ import annotations

import math
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any

from arc.logging_setup import get_logger

log = get_logger(__name__)

IS_WINDOWS = sys.platform == "win32"

#: Number of pre-rendered rotations. 24 is smooth at 60 fps and cheap to build.
ANGLES = 24

#: Sprite canvas and the point inside it that sits on the target coordinate. The tip
#: is centred so rotation about it can never clip.
SPRITE_SIZE = 64
HOTSPOT = SPRITE_SIZE // 2

#: Spring constants chosen for a ~500 ms glide with a gentle, hand-like overshoot.
STIFFNESS = 190.0
DAMPING = 24.0
SETTLE_DISTANCE = 0.8
SETTLE_SPEED = 24.0
TURN_SPEED = 40.0  # below this, the arrow keeps its last heading


# ---------------------------------------------------------------------------
# pure motion model (unit-tested, no Win32)
# ---------------------------------------------------------------------------


@dataclass
class SpringCursor:
    """A damped spring in two dimensions, plus a heading for the sprite."""

    x: float = 0.0
    y: float = 0.0
    vx: float = 0.0
    vy: float = 0.0
    target_x: float = 0.0
    target_y: float = 0.0
    angle: float = 0.0
    stiffness: float = STIFFNESS
    damping: float = DAMPING

    def aim(self, x: float, y: float) -> None:
        self.target_x = float(x)
        self.target_y = float(y)

    def step(self, dt: float) -> float:
        """Advance one frame. Returns the remaining distance to the target."""
        if dt <= 0:
            return self.distance
        dt = min(dt, 0.05)  # a stall must not launch the cursor off-screen
        ax = self.stiffness * (self.target_x - self.x) - self.damping * self.vx
        ay = self.stiffness * (self.target_y - self.y) - self.damping * self.vy
        self.vx += ax * dt
        self.vy += ay * dt
        self.x += self.vx * dt
        self.y += self.vy * dt

        speed = math.hypot(self.vx, self.vy)
        if self.distance < SETTLE_DISTANCE and speed < SETTLE_SPEED:
            self.x = self.target_x
            self.y = self.target_y
            self.vx = 0.0
            self.vy = 0.0
        elif speed > TURN_SPEED:
            self.angle = math.atan2(self.vy, self.vx)
        return self.distance

    @property
    def distance(self) -> float:
        return math.hypot(self.target_x - self.x, self.target_y - self.y)

    @property
    def speed(self) -> float:
        return math.hypot(self.vx, self.vy)

    @property
    def settled(self) -> bool:
        return self.distance < SETTLE_DISTANCE and self.speed < SETTLE_SPEED


def sprite_index(angle_radians: float, count: int = ANGLES) -> int:
    """Map a heading to a rotation index. The sprites were rendered rotating CCW,
    while screen headings are clockwise-positive (y grows downward), so the angle is
    negated before indexing."""
    degrees = math.degrees(angle_radians)
    turn = (-degrees) % 360.0
    step = 360.0 / max(1, count)
    return int(round(turn / step)) % max(1, count)


# ---------------------------------------------------------------------------
# sprite rendering (Pillow)
# ---------------------------------------------------------------------------


def _parse_color(text: str, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    text = (text or "").strip().lstrip("#")
    if len(text) == 6:
        try:
            return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
        except ValueError:
            pass
    return fallback


def _build_sprites(
    *, scale: float = 1.0, accent: str = "", count: int = ANGLES
) -> list[bytes]:
    """Render the pointer at every rotation as premultiplied BGRA for GDI.

    The shape is a sleek chevron pointing toward +x (its tip at the canvas centre).
    A soft shadow and a teal→violet gradient give it depth; the tip can be recoloured.
    """
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    ss = 4  # supersample, then downscale once — cheap antialiasing
    big = SPRITE_SIZE * ss
    tip = HOTSPOT * ss
    head = _parse_color(accent, (46, 230, 214))  # teal
    tail = (139, 92, 246)  # violet

    # Right-pointing chevron with a concave back (a cursor / paper-plane hybrid).
    rel = [(0, 0), (-20, -11), (-13, 0), (-20, 11)]
    points = [(tip + x * ss, tip + y * ss) for x, y in rel]

    canvas = Image.new("RGBA", (big, big), (0, 0, 0, 0))

    # Soft drop shadow so it reads on light and dark desktops alike.
    shadow = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).polygon(
        [(x + 2 * ss, y + 3 * ss) for x, y in points], fill=(0, 0, 0, 115)
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(2.2 * ss))
    canvas = Image.alpha_composite(canvas, shadow)

    # Horizontal gradient: accent at the tip, violet at the tail.
    gradient = Image.new("RGBA", (big, big))
    brush = ImageDraw.Draw(gradient)
    for x in range(big):
        f = x / max(1, big - 1)
        colour = (
            int(tail[0] * (1 - f) + head[0] * f),
            int(tail[1] * (1 - f) + head[1] * f),
            int(tail[2] * (1 - f) + head[2] * f),
            255,
        )
        brush.line([(x, 0), (x, big)], fill=colour)

    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).polygon(points, fill=255)
    filled = Image.composite(gradient, Image.new("RGBA", (big, big), (0, 0, 0, 0)), mask)
    canvas = Image.alpha_composite(canvas, filled)

    # A crisp light outline keeps the silhouette legible on a busy screenshot.
    outline = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(outline).line(
        points + [points[0]], fill=(255, 255, 255, 210), width=max(1, int(1.4 * ss)), joint="curve"
    )
    canvas = Image.alpha_composite(canvas, outline)

    canvas = canvas.resize((SPRITE_SIZE, SPRITE_SIZE), Image.LANCZOS)
    if abs(scale - 1.0) > 0.001:
        small = canvas.resize(
            (max(1, int(SPRITE_SIZE * scale)),) * 2, Image.LANCZOS
        )
        shrunk = Image.new("RGBA", (SPRITE_SIZE, SPRITE_SIZE), (0, 0, 0, 0))
        offset = int(round(HOTSPOT - HOTSPOT * scale))
        shrunk.alpha_composite(small, (offset, offset))
        canvas = shrunk

    step = 360.0 / max(1, count)
    sprites: list[bytes] = []
    for index in range(count):
        rotated = canvas.rotate(
            index * step, resample=Image.BICUBIC, center=(HOTSPOT, HOTSPOT)
        )
        red, green, blue, alpha = rotated.split()
        red = ImageChops.multiply(red, alpha)
        green = ImageChops.multiply(green, alpha)
        blue = ImageChops.multiply(blue, alpha)
        sprites.append(Image.merge("RGBA", (red, green, blue, alpha)).tobytes("raw", "BGRA"))
    return sprites


# ---------------------------------------------------------------------------
# Win32 overlay
# ---------------------------------------------------------------------------


def available() -> bool:
    """True when a real virtual cursor can be shown on this machine."""
    if not IS_WINDOWS:
        return False
    try:
        import PIL.Image  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def _win32() -> Any:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    lresult = ctypes.c_ssize_t
    wndproc = ctypes.WINFUNCTYPE(
        lresult, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    )

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", wndproc),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [
            ("BlendOp", ctypes.c_byte),
            ("BlendFlags", ctypes.c_byte),
            ("SourceConstantAlpha", ctypes.c_byte),
            ("AlphaFormat", ctypes.c_byte),
        ]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

    user32.GetDC.restype = wintypes.HDC
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.RegisterClassExW.restype = ctypes.c_ushort
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = lresult
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.DefWindowProcW.restype = lresult
    user32.DefWindowProcW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.UpdateLayeredWindow.argtypes = [
        wintypes.HWND,
        wintypes.HDC,
        ctypes.POINTER(wintypes.POINT),
        ctypes.POINTER(wintypes.SIZE),
        wintypes.HDC,
        ctypes.POINTER(wintypes.POINT),
        wintypes.DWORD,
        ctypes.POINTER(BLENDFUNCTION),
        wintypes.DWORD,
    ]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.POINTER(BITMAPINFO),
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]

    return {
        "ctypes": ctypes,
        "wintypes": wintypes,
        "user32": user32,
        "gdi32": gdi32,
        "kernel32": kernel32,
        "WNDCLASSEXW": WNDCLASSEXW,
        "BLENDFUNCTION": BLENDFUNCTION,
        "BITMAPINFO": BITMAPINFO,
        "BITMAPINFOHEADER": BITMAPINFOHEADER,
        "WNDPROC": wndproc,
        "LRESULT": lresult,
    }


class _Overlay:
    """The always-on-top layered window and its animation thread."""

    def __init__(self, *, accent: str = "", glide_ms: int = 520) -> None:
        self._accent = accent
        self._glide_ms = glide_ms
        # Scale the spring so the setting maps to a real settle time while keeping the
        # same damping ratio (a faster glide is stiffer, not bouncier).
        ratio = 520.0 / max(120.0, min(float(glide_ms), 2000.0))
        self._cursor = SpringCursor(
            stiffness=STIFFNESS * ratio * ratio, damping=DAMPING * ratio
        )
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._target_event: threading.Event | None = None
        self._wiggle_until = 0.0
        self._press_until = 0.0
        self._thread: threading.Thread | None = None
        self._error = ""
        self._hwnd = 0
        self._ready_state = False
        self._sprites: list[bytes] = []
        self._pressed_sprites: list[bytes] = []
        self._w = None  # lazily bound Win32 surface

    # -- lifecycle --------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None:
            return
        self._sprites = _build_sprites(accent=self._accent)
        self._pressed_sprites = _build_sprites(scale=0.86, accent=self._accent)
        self._thread = threading.Thread(target=self._run, name="arc-cursor", daemon=True)
        self._thread.start()
        self._ready.wait(3.5)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            if self._target_event is not None:
                self._target_event.set()
                self._target_event = None
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
        self._thread = None

    @property
    def error(self) -> str:
        return self._error

    # -- commands ---------------------------------------------------------

    def move_to(
        self, x: float, y: float, *, wait: bool = True, timeout: float = 2.5
    ) -> bool:
        with self._lock:
            self._cursor.aim(x, y)
            event = threading.Event()
            self._target_event = event
        if wait:
            event.wait(timeout)
        return self._cursor.settled

    def wiggle(self, seconds: float = 1.0) -> None:
        with self._lock:
            self._wiggle_until = max(self._wiggle_until, time.perf_counter() + seconds)

    def press(self) -> None:
        with self._lock:
            self._press_until = time.perf_counter() + 0.14

    def position(self) -> tuple[int, int, bool]:
        with self._lock:
            return (round(self._cursor.x), round(self._cursor.y), self._cursor.settled)

    def animating(self) -> bool:
        with self._lock:
            return not self._cursor.settled

    # -- thread -----------------------------------------------------------

    def _run(self) -> None:
        try:
            from arc.vision.capture import _ensure_dpi_aware

            _ensure_dpi_aware()
            self._w = _win32()
            self._create_window()
            self._create_buffers()
            self._seed_from_mouse()
            self._ready_state = True
            self._ready.set()
            self._loop()
        except Exception as exc:  # noqa: BLE001
            self._error = f"{type(exc).__name__}: {exc}"
            log.warning("virtual cursor could not start: %s", self._error)
            self._ready.set()
        finally:
            self._destroy()

    def _seed_from_mouse(self) -> None:
        w = self._w
        point = w["wintypes"].POINT()
        if w["user32"].GetCursorPos(w["ctypes"].byref(point)):
            self._cursor.x = float(point.x)
            self._cursor.y = float(point.y)
        else:
            self._cursor.x = 200.0
            self._cursor.y = 200.0
        self._cursor.target_x = self._cursor.x
        self._cursor.target_y = self._cursor.y

    def _create_window(self) -> None:
        w = self._w
        user32 = w["user32"]
        kernel32 = w["kernel32"]
        ctypes = w["ctypes"]

        self._wndproc = w["WNDPROC"](self._handle_message)
        hinstance = kernel32.GetModuleHandleW(None)
        wc = w["WNDCLASSEXW"]()
        wc.cbSize = ctypes.sizeof(w["WNDCLASSEXW"])
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinstance
        wc.lpszClassName = "ARCVirtualCursor"
        try:
            user32.RegisterClassExW(ctypes.byref(wc))
        except Exception:  # noqa: BLE001 - already registered is fine
            pass

        ex_style = (
            0x00080000  # WS_EX_LAYERED
            | 0x00000020  # WS_EX_TRANSPARENT (click-through)
            | 0x00000008  # WS_EX_TOPMOST
            | 0x00000080  # WS_EX_TOOLWINDOW (no taskbar entry)
            | 0x08000000  # WS_EX_NOACTIVATE (never steals focus)
        )
        self._hwnd = user32.CreateWindowExW(
            ex_style,
            "ARCVirtualCursor",
            "A.R.C cursor",
            0x80000000,  # WS_POPUP
            0,
            0,
            SPRITE_SIZE,
            SPRITE_SIZE,
            None,
            None,
            hinstance,
            None,
        )
        if not self._hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        user32.ShowWindow(self._hwnd, 4)  # SW_SHOWNOACTIVATE

    def _create_buffers(self) -> None:
        w = self._w
        ctypes = w["ctypes"]
        user32 = w["user32"]
        gdi32 = w["gdi32"]

        self._screen_dc = user32.GetDC(None)
        self._mem_dc = gdi32.CreateCompatibleDC(self._screen_dc)
        info = w["BITMAPINFO"]()
        header = info.bmiHeader
        header.biSize = ctypes.sizeof(w["BITMAPINFOHEADER"])
        header.biWidth = SPRITE_SIZE
        header.biHeight = -SPRITE_SIZE  # top-down
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = 0  # BI_RGB
        bits = ctypes.c_void_p()
        self._dib = gdi32.CreateDIBSection(
            self._screen_dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0
        )
        if not self._dib:
            raise ctypes.WinError(ctypes.get_last_error())
        gdi32.SelectObject(self._mem_dc, self._dib)
        self._bits = bits

        self._blend = w["BLENDFUNCTION"](0, 0, 255, 1)  # AC_SRC_OVER, AC_SRC_ALPHA

    def _handle_message(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        w = self._w
        if message == 0x0002:  # WM_DESTROY
            w["user32"].PostQuitMessage(0)
            return 0
        return w["user32"].DefWindowProcW(hwnd, message, wparam, lparam)

    def _loop(self) -> None:
        w = self._w
        ctypes = w["ctypes"]
        user32 = w["user32"]
        wintypes = w["wintypes"]
        message = wintypes.MSG()
        last = time.perf_counter()
        while not self._stop.is_set():
            while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):  # PM_REMOVE
                user32.TranslateMessage(ctypes.byref(message))
                user32.DispatchMessageW(ctypes.byref(message))

            now = time.perf_counter()
            dt = min(0.05, max(0.0, now - last))
            last = now

            with self._lock:
                self._cursor.step(dt)
                x = self._cursor.x
                y = self._cursor.y
                angle = self._cursor.angle
                pressed = now < self._press_until
                wiggling = now < self._wiggle_until
                event = self._target_event
                landed = self._cursor.settled

            if wiggling:
                # A visual-only jitter: the spring still settles, so a queued move
                # completes cleanly even while the pointer looks restless.
                x += math.sin(now * 9.0) * 3.0
                y += math.cos(now * 7.0) * 3.0
                angle += math.sin(now * 5.0) * 0.25

            if landed and event is not None:
                event.set()
                with self._lock:
                    if self._target_event is event:
                        self._target_event = None

            self._paint(x, y, angle, pressed)
            time.sleep(0.006)

    def _paint(self, x: float, y: float, angle: float, pressed: bool) -> None:
        w = self._w
        ctypes = w["ctypes"]
        indices = self._pressed_sprites if pressed else self._sprites
        if not indices:
            return
        sprite = indices[sprite_index(angle, len(indices))]
        bits = self._bits.value if hasattr(self._bits, "value") else self._bits
        ctypes.memmove(bits, sprite, len(sprite))

        offset = 1 if pressed else 0
        destination = w["wintypes"].POINT(
            int(round(x)) - HOTSPOT + offset, int(round(y)) - HOTSPOT + offset
        )
        source = w["wintypes"].POINT(0, 0)
        size = w["wintypes"].SIZE(SPRITE_SIZE, SPRITE_SIZE)
        w["user32"].UpdateLayeredWindow(
            self._hwnd,
            self._screen_dc,
            ctypes.byref(destination),
            ctypes.byref(size),
            self._mem_dc,
            ctypes.byref(source),
            0,
            ctypes.byref(self._blend),
            2,  # ULW_ALPHA
        )

    def _destroy(self) -> None:
        w = self._w
        if w is None:
            return
        try:
            if getattr(self, "_hwnd", 0):
                w["user32"].DestroyWindow(self._hwnd)
        except Exception:  # noqa: BLE001
            pass
        try:
            if getattr(self, "_dib", None):
                w["gdi32"].DeleteObject(self._dib)
        except Exception:  # noqa: BLE001
            pass
        try:
            if getattr(self, "_mem_dc", None):
                w["gdi32"].DeleteDC(self._mem_dc)
        except Exception:  # noqa: BLE001
            pass
        try:
            if getattr(self, "_screen_dc", None):
                w["user32"].ReleaseDC(None, self._screen_dc)
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# controller
# ---------------------------------------------------------------------------


class CursorController:
    """Process-wide handle: start/stop the overlay and issue moves to it."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._overlay: _Overlay | None = None
        self._enabled = False
        self._reason = ""
        self._accent = ""

    # -- state ------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self._enabled

    def status(self) -> dict[str, Any]:
        overlay = self._overlay
        position = None
        if overlay is not None:
            px, py, settled = overlay.position()
            position = {"x": px, "y": py, "settled": settled}
        return {
            "enabled": self._enabled,
            "available": available(),
            "reason": self._reason or (overlay.error if overlay else ""),
            "position": position,
            "animating": overlay.animating() if overlay else False,
        }

    # -- lifecycle --------------------------------------------------------

    def enable(
        self, *, accent: str = "", demo: bool = False, glide_ms: int = 520
    ) -> dict[str, Any]:
        if not available():
            self._enabled = False
            self._reason = "the virtual cursor needs Windows and Pillow"
            return self.status()
        with self._lock:
            self._accent = accent or self._accent
            if self._overlay is None:
                overlay = _Overlay(accent=self._accent, glide_ms=glide_ms)
                overlay.start()
                self._overlay = overlay
                if overlay.error:
                    self._reason = overlay.error
            self._enabled = self._overlay.error == ""
        if self._enabled and demo:
            self.demo()
        return self.status()

    def disable(self) -> dict[str, Any]:
        with self._lock:
            overlay = self._overlay
            self._overlay = None
            self._enabled = False
        if overlay is not None:
            overlay.stop()
        return self.status()

    # -- commands ---------------------------------------------------------

    def move_to(
        self, x: float, y: float, *, wait: bool = True, timeout: float = 2.5
    ) -> bool:
        overlay = self._overlay
        if overlay is None:
            return False
        return overlay.move_to(x, y, wait=wait, timeout=timeout)

    def wiggle(self, seconds: float = 1.0) -> None:
        overlay = self._overlay
        if overlay is not None:
            overlay.wiggle(seconds)

    def press(self) -> None:
        overlay = self._overlay
        if overlay is not None:
            overlay.press()

    def demo(self) -> bool:
        """A short visible tour so toggling the mode on feels alive immediately."""
        overlay = self._overlay
        if overlay is None:
            return False
        try:
            w = overlay._w  # noqa: SLF001 - same module
            if w is None:
                return False
            width = w["user32"].GetSystemMetrics(0)
            height = w["user32"].GetSystemMetrics(1)
        except Exception:  # noqa: BLE001
            return False
        if width <= 0 or height <= 0:
            return False
        points = [
            (width * 0.50, height * 0.34),
            (width * 0.63, height * 0.50),
            (width * 0.50, height * 0.64),
            (width * 0.37, height * 0.50),
            (width * 0.50, height * 0.50),
        ]
        for px, py in points:
            overlay.move_to(px, py, wait=True, timeout=1.6)
            overlay.press()
            time.sleep(0.06)
        overlay.wiggle(0.7)
        return True


_controller: CursorController | None = None
_controller_lock = threading.Lock()


def get_cursor_controller() -> CursorController:
    global _controller
    with _controller_lock:
        if _controller is None:
            _controller = CursorController()
        return _controller


def reset_cursor_controller() -> None:
    """Test helper: stop any overlay and drop the singleton."""
    global _controller
    with _controller_lock:
        if _controller is not None:
            _controller.disable()
        _controller = None


__all__ = [
    "SpringCursor",
    "CursorController",
    "available",
    "get_cursor_controller",
    "reset_cursor_controller",
    "sprite_index",
    "ANGLES",
    "SPRITE_SIZE",
    "HOTSPOT",
]