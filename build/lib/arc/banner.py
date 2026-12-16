"""Terminal cosmetics: a gradient wordmark and small status helpers.

Deliberately dependency-free (no rich import at module load) so the same output works
in the packaged CLI, the install scripts and a bare ``python -m arc``. Colour is
dropped automatically when stdout is not a terminal or ``NO_COLOR`` is set.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterable

# Teal → violet, the same gradient the desktop UI uses.
_GRADIENT = ((46, 230, 214), (139, 92, 246))
_RESET = "\x1b[0m"
_BOLD = "\x1b[1m"
_DIM = "\x1b[2m"

_WORDMARK = r"""
    _    ____   ____
   / \  |  _ \ / ___|
  / _ \ | |_) | |
 / ___ \|  _ <| |___
/_/   \_\_| \_\\____|
"""


def _enable_windows_ansi() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        for handle in (-11, -12):  # stdout, stderr
            kernel32.SetConsoleMode(kernel32.GetStdHandle(handle), 7)
    except Exception:  # noqa: BLE001
        pass


def supports_color(stream: object) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    return bool(getattr(stream, "isatty", lambda: False)())


def _lerp(a: int, b: int, t: float) -> int:
    return int(a + (b - a) * t)


def _rgb(t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        _lerp(_GRADIENT[0][0], _GRADIENT[1][0], t),
        _lerp(_GRADIENT[0][1], _GRADIENT[1][1], t),
        _lerp(_GRADIENT[0][2], _GRADIENT[1][2], t),
    )


def fg(text: str, rgb: tuple[int, int, int], *, bold: bool = False, dim: bool = False) -> str:
    prefix = ("\x1b[1m" if bold else "") + ("\x1b[2m" if dim else "")
    return f"{prefix}\x1b[38;2;{rgb[0]};{rgb[1]};{rgb[2]}m{text}{_RESET}"


def gradient_line(text: str, *, offset: float = 0.0, spread: float = 1.0) -> str:
    """Colour each character along the teal→violet ramp.

    ``offset``/``spread`` let several lines continue one continuous gradient across the
    whole wordmark instead of each line restarting.
    """
    out: list[str] = []
    n = max(1, len(text) - 1)
    for index, char in enumerate(text):
        if char == " ":
            out.append(char)
            continue
        t = offset + spread * (index / n)
        out.append(fg(char, _rgb(t), bold=True))
    return "".join(out)


def wordmark() -> str:
    lines = [line for line in _WORDMARK.strip("\n").split("\n")]
    parts: list[str] = []
    for row, line in enumerate(lines):
        parts.append(gradient_line(line, offset=row / (len(lines) * 1.6), spread=0.8))
    return "\n".join(parts)


def banner(*, tagline: str = "Autonomous Reasoning Core", version: str = "") -> str:
    _enable_windows_ansi()
    stamp = f"  v{version}" if version else ""
    tail = f"{_DIM}   {tagline}{stamp}{_RESET}"
    return f"\n{wordmark()}{tail}\n"


def print_banner(**kwargs: object) -> None:
    text = banner(**kwargs)  # type: ignore[arg-type]
    if not supports_color(sys.stdout):
        text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    sys.stdout.write(text)


# ---------------------------------------------------------------------------
# status helpers
# ---------------------------------------------------------------------------

_TICK = "✓"
_CROSS = "✗"
_ARROW = "▸"
_WARN = "!"


def step(message: str) -> None:
    _emit(f"  {fg(_ARROW, (46, 230, 214), bold=True)} {message}")


def ok(message: str) -> None:
    _emit(f"    {fg(_TICK, (126, 231, 135))} {message}")


def warn(message: str) -> None:
    _emit(f"    {fg(_WARN, (250, 204, 21))} {message}")


def fail(message: str) -> None:
    _emit(f"    {fg(_CROSS, (251, 92, 125))} {message}")


def info(message: str) -> None:
    _emit(f"    {_DIM}{message}{_RESET}")


def rule(width: int = 54) -> None:
    _emit(f"  {_DIM}{'─' * width}{_RESET}")


def panel(title: str, rows: Iterable[tuple[str, str]], *, accent: tuple[int, int, int] = (46, 230, 214)) -> None:
    rows = [(str(k), str(v)) for k, v in rows]
    label_width = max((len(k) for k, _ in rows), default=0)
    inner = max(len(title) + 4, max((label_width + len(v) + 4 for k, v in rows), default=0)) + 2
    border = f"{fg('╭─ ' + title + ' ', accent)}{fg('─' * max(0, inner - len(title) - 3), accent)}{fg('╮', accent)}"
    _emit("  " + border)
    for key, value in rows:
        pad = " " * (label_width - len(key))
        _emit(f"  {fg('│', accent)}  {_BOLD}{key}{_RESET}{pad}  {value}")
    _emit("  " + f"{fg('╰' + '─' * (inner - 1) + '╯', accent)}")


def _emit(text: str) -> None:
    stream = sys.stdout
    if not supports_color(stream):
        # Strip ANSI so a redirected log stays readable.
        text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode("ascii", "replace").decode("ascii"))


__all__ = [
    "banner",
    "print_banner",
    "wordmark",
    "gradient_line",
    "fg",
    "step",
    "ok",
    "warn",
    "fail",
    "info",
    "rule",
    "panel",
    "supports_color",
]
