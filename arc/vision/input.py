"""Real mouse and keyboard synthesis.

The virtual cursor is the *visible* hand; this module is the *acting* one. It posts
genuine Windows input events via ``SendInput`` so the agent can operate applications
that expose no accessibility tree at all — canvases, games, custom-drawn UIs. For apps
that *do* expose UI Automation the ``ui_*`` tools are preferred, because they act
without moving the physical pointer.

By default every pointer action restores the user's real cursor position afterwards, so
the physical mouse is left where the user had it while the on-screen virtual pointer
shows what happened. Typing goes to whatever window currently has keyboard focus.
"""

from __future__ import annotations

import re
import sys
import time
from typing import Any

from arc.logging_setup import get_logger

log = get_logger(__name__)

IS_WINDOWS = sys.platform == "win32"

# -- constants --------------------------------------------------------------

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_EXTENDEDKEY = 0x0001

_BUTTONS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}

_MODIFIERS = {
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
    "lwin": 0x5B,
    "cmd": 0x5B,
}

_KEYS = {
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "spacebar": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "ins": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "capslock": 0x14,
    "printscreen": 0x2C,
    "pause": 0x13,
    "apps": 0x5D,
    "menu": 0x5D,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}

#: Keys that need the extended-key flag to be interpreted correctly.
_EXTENDED = {0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x2D, 0x2E, 0x2C, 0x5D}


def available() -> bool:
    return IS_WINDOWS


_dpi_ready = False


def _ensure_dpi() -> None:
    """Match UI Automation and the overlay: physical pixels, not virtualized ones."""
    global _dpi_ready
    if _dpi_ready or not IS_WINDOWS:
        return
    _dpi_ready = True
    try:
        from arc.vision.capture import _ensure_dpi_aware

        _ensure_dpi_aware()
    except Exception:  # noqa: BLE001
        pass


# -- key parsing (pure, unit-tested) ----------------------------------------


_VK_ALIASES = {
    "control": "ctrl",
    "menu": "alt",
    "lwin": "win",
    "rwin": "win",
    "return": "enter",
    "escape": "esc",
    "back": "backspace",
    "prior": "pageup",
    "next": "pagedown",
    "snapshot": "printscreen",
}


def _normalise_key_token(token: str) -> str:
    """Accept 'ctrl', 'VK_CONTROL', 'Control' and friends as the same key."""
    norm = token.strip().lower().replace(" ", "").replace("-", "").replace("_", "")
    if norm.startswith("vk"):
        norm = norm[2:]
    return _VK_ALIASES.get(norm, norm)


def resolve_key(token: str) -> int | None:
    """Map a key name ('enter', 'f5', 'a', '7') to a virtual-key code."""
    norm = _normalise_key_token(token)
    if not norm:
        return None
    if norm in _KEYS:
        return _KEYS[norm]
    if len(norm) == 1:
        char = norm.upper()
        if "A" <= char <= "Z":
            return ord(char)
        if "0" <= char <= "9":
            return ord(char)
    return None


def parse_keys(combo: str) -> tuple[list[int], int | None]:
    """Split "ctrl+shift+s" into (modifier vks, key vk). Pure and testable."""
    tokens = [t for t in re.split(r"\+", combo or "") if t.strip()]
    modifiers: list[int] = []
    key: int | None = None
    for token in tokens:
        norm = _normalise_key_token(token)
        if norm in _MODIFIERS:
            modifiers.append(_MODIFIERS[norm])
        else:
            resolved = resolve_key(norm)
            if resolved is not None:
                key = resolved
    return modifiers, key


# -- Win32 plumbing ---------------------------------------------------------


def _win32() -> Any:
    import ctypes
    from ctypes import wintypes

    _ensure_dpi()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    ulong_ptr = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ulong_ptr),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ulong_ptr),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUTunion(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTunion)]

    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = ctypes.c_int

    return {
        "ctypes": ctypes,
        "wintypes": wintypes,
        "user32": user32,
        "INPUT": INPUT,
    }


def _mouse_input(w: Any, flags: int, data: int = 0) -> Any:
    item = w["INPUT"]()
    item.type = INPUT_MOUSE
    item.u.mi.dx = 0
    item.u.mi.dy = 0
    item.u.mi.mouseData = data & 0xFFFFFFFF
    item.u.mi.dwFlags = flags
    item.u.mi.time = 0
    item.u.mi.dwExtraInfo = 0
    return item


def _key_input(w: Any, vk: int, *, keyup: bool = False, extended: bool = False) -> Any:
    item = w["INPUT"]()
    item.type = INPUT_KEYBOARD
    item.u.ki.wVk = vk & 0xFFFF
    item.u.ki.wScan = 0
    flags = 0
    if keyup:
        flags |= KEYEVENTF_KEYUP
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    item.u.ki.dwFlags = flags
    item.u.ki.time = 0
    item.u.ki.dwExtraInfo = 0
    return item


def _unicode_input(w: Any, code_unit: int, *, keyup: bool) -> Any:
    item = w["INPUT"]()
    item.type = INPUT_KEYBOARD
    item.u.ki.wVk = 0
    item.u.ki.wScan = code_unit & 0xFFFF
    item.u.ki.dwFlags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if keyup else 0)
    item.u.ki.time = 0
    item.u.ki.dwExtraInfo = 0
    return item


def _send(w: Any, inputs: list[Any]) -> int:
    ctypes = w["ctypes"]
    if not inputs:
        return 0
    array = (w["INPUT"] * len(inputs))(*inputs)
    sent = w["user32"].SendInput(len(inputs), array, ctypes.sizeof(w["INPUT"]))
    if sent == 0:
        raise RuntimeError(
            "SendInput was refused (0 events) — the target may be elevated or on a "
            "secured desktop"
        )
    return int(sent)


# -- public actions ---------------------------------------------------------


def cursor_position() -> tuple[int, int]:
    if not IS_WINDOWS:
        return (0, 0)
    w = _win32()
    point = w["wintypes"].POINT()
    w["user32"].GetCursorPos(w["ctypes"].byref(point))
    return (int(point.x), int(point.y))


def move_to(x: int, y: int) -> None:
    if not IS_WINDOWS:
        return
    _win32()["user32"].SetCursorPos(int(x), int(y))


def foreground(hwnd: int) -> bool:
    """Bring a window to the foreground so real keyboard/mouse input lands in it.

    A real click at a coordinate hits whatever window is on top, so before acting the
    agent should raise the target. A synthetic ALT tap is the documented way to let a
    background process take the foreground.
    """
    if not IS_WINDOWS or not hwnd:
        return False
    w = _win32()
    user32 = w["user32"]
    try:
        user32.ShowWindow(int(hwnd), 9)  # SW_RESTORE
    except Exception:  # noqa: BLE001
        pass
    try:
        _send(w, [_key_input(w, 0x12), _key_input(w, 0x12, keyup=True)])  # ALT tap
    except Exception:  # noqa: BLE001
        pass
    try:
        return bool(user32.SetForegroundWindow(int(hwnd)))
    except Exception:  # noqa: BLE001
        return False


def click(
    x: int,
    y: int,
    *,
    button: str = "left",
    clicks: int = 1,
    restore: bool = True,
) -> dict[str, Any]:
    """Click at a screen point with genuine input events.

    The real cursor is moved to the point, the button is pressed, and (unless
    ``restore`` is false) the user's cursor is put back where it was.
    """
    if not IS_WINDOWS:
        raise RuntimeError("mouse input is Windows-only")
    down, up = _BUTTONS.get(button, _BUTTONS["left"])
    w = _win32()
    origin = cursor_position()
    move_to(x, y)
    time.sleep(0.03)
    events: list[Any] = []
    for _ in range(max(1, clicks)):
        events.append(_mouse_input(w, down))
        events.append(_mouse_input(w, up))
    _send(w, events)
    if restore:
        move_to(*origin)
    return {"x": int(x), "y": int(y), "button": button, "clicks": max(1, clicks), "restored": restore}


def double_click(x: int, y: int, *, button: str = "left", restore: bool = True) -> dict[str, Any]:
    return click(x, y, button=button, clicks=2, restore=restore)


def scroll(x: int, y: int, *, amount: int = -3, horizontal: bool = False) -> dict[str, Any]:
    """Scroll the wheel at a point. ``amount`` positive scrolls up/left."""
    if not IS_WINDOWS:
        raise RuntimeError("mouse input is Windows-only")
    w = _win32()
    move_to(x, y)
    time.sleep(0.03)
    flag = MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL
    delta = int(amount) * 120
    _send(w, [_mouse_input(w, flag, delta & 0xFFFFFFFF)])
    return {"x": int(x), "y": int(y), "amount": int(amount), "horizontal": horizontal}


def drag(
    from_x: int,
    from_y: int,
    to_x: int,
    to_y: int,
    *,
    button: str = "left",
    duration: float = 0.4,
    restore: bool = True,
) -> dict[str, Any]:
    if not IS_WINDOWS:
        raise RuntimeError("mouse input is Windows-only")
    down, up = _BUTTONS.get(button, _BUTTONS["left"])
    w = _win32()
    origin = cursor_position()
    steps = max(4, int(duration / 0.02))
    move_to(from_x, from_y)
    time.sleep(0.05)
    _send(w, [_mouse_input(w, down)])
    for step in range(1, steps + 1):
        t = step / steps
        move_to(int(from_x + (to_x - from_x) * t), int(from_y + (to_y - from_y) * t))
        time.sleep(max(0.004, duration / steps))
    time.sleep(0.03)
    _send(w, [_mouse_input(w, up)])
    if restore:
        move_to(*origin)
    return {
        "from": [int(from_x), int(from_y)],
        "to": [int(to_x), int(to_y)],
        "button": button,
        "restored": restore,
    }


def type_text(text: str) -> int:
    """Type a string into the focused window as Unicode. Returns characters sent."""
    if not IS_WINDOWS:
        raise RuntimeError("keyboard input is Windows-only")
    if not text:
        return 0
    w = _win32()
    sent = 0
    for char in text:
        units = char.encode("utf-16-le")
        for index in range(0, len(units), 2):
            code_unit = units[index] | (units[index + 1] << 8)
            _send(w, [_unicode_input(w, code_unit, keyup=False), _unicode_input(w, code_unit, keyup=True)])
            sent += 1
    return sent


def press_keys(combo: str) -> str:
    """Press a key or chord such as 'enter', 'tab', 'ctrl+s', 'alt+f4'."""
    if not IS_WINDOWS:
        raise RuntimeError("keyboard input is Windows-only")
    modifiers, key = parse_keys(combo)
    if key is None and not modifiers:
        raise ValueError(
            f"could not understand the key chord {combo!r}; use names like "
            "'enter', 'ctrl+s', 'alt+f4' or 'ctrl+shift+f10'"
        )
    w = _win32()
    events: list[Any] = []
    for vk in modifiers:
        events.append(_key_input(w, vk))
    if key is not None:
        extended = key in _EXTENDED
        events.append(_key_input(w, key, extended=extended))
        events.append(_key_input(w, key, keyup=True, extended=extended))
    for vk in reversed(modifiers):
        events.append(_key_input(w, vk, keyup=True))
    _send(w, events)
    return combo


__all__ = [
    "available",
    "cursor_position",
    "move_to",
    "foreground",
    "click",
    "double_click",
    "scroll",
    "drag",
    "type_text",
    "press_keys",
    "parse_keys",
    "resolve_key",
]