"""Windows UI Automation: structural access to the interface.

This is the preferred way to *see* and *act on* other applications. A UI Automation
element carries an identity — name, control type, automation id, patterns — which is
far more stable than a pixel coordinate. Clicking a control by identity survives
window moves and theme changes; clicking (740, 312) does not.

Everything here is best-effort: a control's properties can raise at any moment
(the target can close mid-walk), so every read is individually guarded.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from typing import Any

from arc.errors import CapabilityMissing
from arc.logging_setup import get_logger
from arc.runtime import try_import

log = get_logger(__name__)

IS_WINDOWS = sys.platform == "win32"

#: Control types worth advertising to a model. Decorative panes add noise.
INTERESTING_TYPES = {
    "ButtonControl",
    "EditControl",
    "DocumentControl",
    "TextControl",
    "MenuItemControl",
    "MenuControl",
    "MenuBarControl",
    "TabItemControl",
    "TabControl",
    "ListItemControl",
    "ListControl",
    "TreeItemControl",
    "TreeControl",
    "ComboBoxControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "HyperlinkControl",
    "SliderControl",
    "SpinnerControl",
    "WindowControl",
    "ToolBarControl",
    "DataItemControl",
    "DataGridControl",
    "PaneControl",
    "GroupControl",
}

_INTERACTIVE_TYPES = {
    "ButtonControl",
    "EditControl",
    "MenuItemControl",
    "TabItemControl",
    "ListItemControl",
    "TreeItemControl",
    "ComboBoxControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "HyperlinkControl",
    "DocumentControl",
    "DataItemControl",
}

#: Names models routinely confuse: a digit for its word, an operator for its name.
_NUMBER_WORDS = {
    "0": "Zero",
    "1": "One",
    "2": "Two",
    "3": "Three",
    "4": "Four",
    "5": "Five",
    "6": "Six",
    "7": "Seven",
    "8": "Eight",
    "9": "Nine",
}

_SYMBOL_WORDS = {
    "+": "Plus",
    "-": "Minus",
    "*": "Multiply",
    "x": "Multiply",
    "×": "Multiply",
    "/": "Divide",
    "÷": "Divide",
    "=": "Equals",
    ".": "Decimal Separator",
    "%": "Percent",
    "±": "Positive Negative",
    "√": "Square root",
}


def name_aliases(name: str) -> list[str]:
    """Equivalences between what a model writes and what a control is called.

    '5' ↔ 'Five', '+' ↔ 'Plus', '=' ↔ 'Equals'. A model that names a calculator
    button '5' should still find the control the app calls 'Five'.
    """
    text = (name or "").strip()
    if not text:
        return []
    aliases = [text]
    low = text.lower()
    if low in _NUMBER_WORDS:
        aliases.append(_NUMBER_WORDS[low])
    else:
        for digit, word in _NUMBER_WORDS.items():
            if low == word.lower():
                aliases.append(digit)
                break
    if text in _SYMBOL_WORDS:
        aliases.append(_SYMBOL_WORDS[text])
    else:
        for symbol, word in _SYMBOL_WORDS.items():
            if low == word.lower():
                aliases.append(symbol)
                break
    seen: set[str] = set()
    out: list[str] = []
    for alias in aliases:
        if alias.lower() not in seen:
            seen.add(alias.lower())
            out.append(alias)
    return out


def available() -> bool:
    if not IS_WINDOWS:
        return False
    return try_import("uiautomation") is not None


def backend_health() -> dict[str, Any]:
    module = try_import("uiautomation")
    if module is None:
        return {
            "available": False,
            "reason": "the 'uiautomation' package is not installed (pip install uiautomation)",
        }
    try:
        module.SetGlobalSearchTimeout(2.0)
        root = module.GetRootControl()
        name = root.Name
        return {"available": True, "desktop": name, "controls_visible": len(root.GetChildren())}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"UI Automation is not responding: {exc}"}


def _uia():
    if not IS_WINDOWS:
        raise CapabilityMissing("ui.read", "UI Automation is Windows-only")
    module = try_import("uiautomation")
    if module is None:
        raise CapabilityMissing(
            "ui.read", "pip install uiautomation comtypes"
        )
    module.SetGlobalSearchTimeout(2.0)
    return module


@dataclass(slots=True)
class ElementRef:
    """A stable-enough handle for re-resolving a control after a snapshot."""

    path: list[int]
    name: str = ""
    control_type: str = ""
    automation_id: str = ""
    class_name: str = ""
    hwnd: int = 0
    rect: tuple[int, int, int, int] | None = None
    enabled: bool = True
    offscreen: bool = False
    value: str = ""
    depth: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "name": self.name,
            "control_type": self.control_type,
            "automation_id": self.automation_id,
            "class_name": self.class_name,
            "hwnd": self.hwnd,
            "rect": list(self.rect) if self.rect else None,
            "enabled": self.enabled,
            "offscreen": self.offscreen,
            "value": self.value,
            "depth": self.depth,
            "interactive": self.control_type in _INTERACTIVE_TYPES,
        }


def _safe(control: Any, attribute: str, default: Any = None) -> Any:
    try:
        return getattr(control, attribute)
    except Exception:  # noqa: BLE001
        return default


def _rect(control: Any) -> tuple[int, int, int, int] | None:
    box = _safe(control, "BoundingRectangle")
    if box is None:
        return None
    try:
        return (int(box.left), int(box.top), int(box.right), int(box.bottom))
    except (AttributeError, TypeError, ValueError):
        return None


def _ref(control: Any, path: list[int], depth: int) -> ElementRef:
    name = str(_safe(control, "Name", "") or "")
    control_type = str(_safe(control, "ControlTypeName", "") or "")
    value = ""
    try:
        pattern = control.GetValuePattern()
        if pattern is not None:
            value = str(pattern.Value or "")
    except Exception:  # noqa: BLE001
        pass
    if not value:
        try:
            pattern = control.GetTextPattern()
            if pattern is not None:
                value = str(pattern.DocumentRange.GetText(200) or "")
        except Exception:  # noqa: BLE001
            pass
    return ElementRef(
        path=path,
        name=name,
        control_type=control_type,
        automation_id=str(_safe(control, "AutomationId", "") or ""),
        class_name=str(_safe(control, "ClassName", "") or ""),
        hwnd=int(_safe(control, "NativeWindowHandle", 0) or 0),
        rect=_rect(control),
        enabled=bool(_safe(control, "IsEnabled", True)),
        offscreen=bool(_safe(control, "IsOffscreen", False)),
        value=value[:500],
        depth=depth,
    )


def _root(module: Any, hwnd: int | None = None) -> Any:
    if hwnd:
        control = module.ControlFromHandle(int(hwnd))
        if control is None:
            raise ValueError(f"no window with handle {hwnd}")
        return control
    return module.GetRootControl()


def _children(control: Any) -> list[Any]:
    try:
        return list(control.GetChildren())
    except Exception:  # noqa: BLE001
        return []


def walk(
    *,
    hwnd: int | None = None,
    max_depth: int = 4,
    max_nodes: int = 400,
    interesting_only: bool = False,
    include_offscreen: bool = True,
) -> dict[str, Any]:
    """Return a serialisable tree rooted at the desktop or a specific window."""
    module = _uia()
    root = _root(module, hwnd)
    nodes: list[dict[str, Any]] = []
    counter = {"n": 0}

    def visit(control: Any, path: list[int], depth: int) -> None:
        if counter["n"] >= max_nodes:
            return
        ref = _ref(control, path, depth)
        keep = (
            (include_offscreen or not ref.offscreen)
            and (not interesting_only or ref.control_type in INTERESTING_TYPES)
            and (ref.name or ref.control_type in _INTERACTIVE_TYPES or depth == 0)
        )
        if keep:
            nodes.append(ref.to_dict())
            counter["n"] += 1
        if depth >= max_depth:
            return
        for index, child in enumerate(_children(control)):
            if counter["n"] >= max_nodes:
                break
            visit(child, path + [index], depth + 1)

    visit(root, [], 0)
    return {
        "hwnd": hwnd,
        "nodes": nodes,
        "count": len(nodes),
        "truncated": counter["n"] >= max_nodes,
        "captured_at": time.time(),
        "backend": "uiautomation",
    }


def list_windows(*, include_hidden: bool = False) -> list[dict[str, Any]]:
    """Top-level windows with title, handle, rectangle and owning process."""
    module = _uia()
    root = module.GetRootControl()
    windows: list[dict[str, Any]] = []
    for index, child in enumerate(_children(root)):
        control_type = str(_safe(child, "ControlTypeName", "") or "")
        if control_type != "WindowControl":
            continue
        ref = _ref(child, [index], 0)
        if not include_hidden and ref.offscreen:
            continue
        if not ref.name and not include_hidden:
            continue
        item = ref.to_dict()
        item["pid"] = int(_safe(child, "ProcessId", 0) or 0)
        windows.append(item)
    windows.sort(key=lambda window: (window["offscreen"], -bool(window["name"])))
    return windows


def active_window() -> dict[str, Any] | None:
    module = _uia()
    try:
        control = module.GetForegroundControl()
    except Exception:  # noqa: BLE001
        return None
    if control is None:
        return None
    ref = _ref(control, [], 0)
    item = ref.to_dict()
    item["pid"] = int(_safe(control, "ProcessId", 0) or 0)
    return item


def find(
    *,
    name: str = "",
    control_type: str = "",
    automation_id: str = "",
    hwnd: int | None = None,
    max_results: int = 20,
    exact: bool = False,
    interactive_only: bool = False,
    max_depth: int = 8,
) -> list[dict[str, Any]]:
    """Find controls by identity. Case-insensitive substring unless ``exact``.

    Tries the literal name first, then common aliases ('5' → 'Five', '+' → 'Plus'),
    so a model that names a control differently from the app still locates it.
    """
    module = _uia()
    root = _root(module, hwnd)
    limit_visits = 6_000

    def search(needle_name: str) -> list[dict[str, Any]]:
        needle = needle_name.casefold() if needle_name else ""
        found: list[dict[str, Any]] = []
        budget = {"visited": 0}

        def matches(ref: ElementRef) -> bool:
            if control_type and control_type.lower() not in ref.control_type.lower():
                return False
            if automation_id and ref.automation_id != automation_id:
                return False
            if interactive_only and ref.control_type not in _INTERACTIVE_TYPES:
                return False
            if needle:
                candidate = ref.name.casefold()
                if exact:
                    return candidate == needle
                return needle in candidate
            return True

        def visit(control: Any, path: list[int], depth: int) -> None:
            if len(found) >= max_results or budget["visited"] >= limit_visits:
                return
            budget["visited"] += 1
            ref = _ref(control, path, depth)
            if matches(ref):
                found.append(ref.to_dict())
            if depth >= max_depth:
                return
            for index, child in enumerate(_children(control)):
                if len(found) >= max_results or budget["visited"] >= limit_visits:
                    break
                visit(child, path + [index], depth + 1)

        visit(root, [], 0)
        return found

    for candidate in name_aliases(name) or [""]:
        results = search(candidate)
        if results:
            return results
    return []


def resolve(ref: dict[str, Any] | ElementRef) -> Any | None:
    """Turn a snapshot reference back into a live control.

    Tries the recorded path first (cheap and exact when the tree has not changed),
    then falls back to identity matching. Returns ``None`` when the control is gone.
    """
    module = _uia()
    data = ref.to_dict() if isinstance(ref, ElementRef) else ref
    path = data.get("path") or []
    hwnd = int(data.get("hwnd") or 0)

    try:
        root = _root(module, hwnd or None)
        control = root
        for index in path:
            children = _children(control)
            if index >= len(children):
                control = None
                break
            control = children[index]
        if control is not None:
            live = _ref(control, list(path), int(data.get("depth") or 0))
            if _same_identity(live, data):
                return control
    except Exception:  # noqa: BLE001
        pass

    # Identity fallback.
    candidates = find(
        name=str(data.get("name") or ""),
        control_type=str(data.get("control_type") or ""),
        automation_id=str(data.get("automation_id") or ""),
        hwnd=hwnd or None,
        max_results=5,
        exact=True,
    )
    if not candidates:
        candidates = find(
            name=str(data.get("name") or ""),
            control_type=str(data.get("control_type") or ""),
            hwnd=hwnd or None,
            max_results=5,
        )
    if not candidates:
        return None
    try:
        root = _root(module, hwnd or None)
        control = root
        for index in candidates[0].get("path") or []:
            children = _children(control)
            if index >= len(children):
                return None
            control = children[index]
        return control
    except Exception:  # noqa: BLE001
        return None


def _same_identity(live: ElementRef, original: dict[str, Any]) -> bool:
    if original.get("automation_id") and live.automation_id:
        if live.automation_id != original["automation_id"]:
            return False
    if original.get("name") and live.name and live.name != original["name"]:
        return False
    if original.get("control_type") and live.control_type != original["control_type"]:
        return False
    return True


# ---------------------------------------------------------------------------
# actions
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class ActionResult:
    ok: bool
    method: str
    detail: str = ""
    rect: tuple[int, int, int, int] | None = None
    fallback_used: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "method": self.method,
            "detail": self.detail,
            "rect": list(self.rect) if self.rect else None,
            "fallback_used": self.fallback_used,
        }


def invoke(ref: dict[str, Any] | ElementRef) -> ActionResult:
    """Activate a control: Invoke pattern first, then Toggle/Select, then a click."""
    control = resolve(ref)
    if control is None:
        return ActionResult(False, "resolve", "the element could not be re-resolved")
    return _activate(control)


def _activate(control: Any) -> ActionResult:
    """Try every structural activation pattern, then fall back to a library click."""
    rect = _rect(control)

    for pattern_name, call in (
        ("InvokePattern", lambda p: p.Invoke()),
        ("TogglePattern", lambda p: p.Toggle()),
        ("SelectionItemPattern", lambda p: p.Select()),
        ("ExpandCollapsePattern", lambda p: p.Expand()),
    ):
        try:
            pattern = getattr(control, f"Get{pattern_name}")()
        except Exception:  # noqa: BLE001
            pattern = None
        if pattern is None:
            continue
        try:
            call(pattern)
            return ActionResult(True, pattern_name, "activated through the automation pattern", rect)
        except Exception as exc:  # noqa: BLE001
            log.debug("%s failed on %r: %s", pattern_name, _safe(control, "Name"), exc)

    try:
        control.Click()
        return ActionResult(True, "Click", "clicked the element's centre", rect)
    except Exception as exc:  # noqa: BLE001
        return ActionResult(False, "Click", f"click failed: {exc}", rect)


def control_at(x: int, y: int) -> Any | None:
    """The UI Automation control under a screen point, if one can be read."""
    module = _uia()
    try:
        return module.ControlFromPoint(int(x), int(y))
    except Exception:  # noqa: BLE001
        return None


def click_point(x: int, y: int) -> ActionResult:
    """Click at screen coordinates, preferring accessibility over the physical mouse.

    When a control lives at the point, its automation pattern is used — the real
    cursor never moves. Only if nothing structural is found does this fall back to a
    genuine coordinate click, which is recorded as such.
    """
    point = (int(x), int(y))
    control = control_at(*point)
    if control is not None:
        outcome = _activate(control)
        if outcome.ok:
            outcome.detail = f"clicked the control at ({point[0]}, {point[1]}) through accessibility"
            return outcome
    return click_at(*point)


def set_text(ref: dict[str, Any] | ElementRef, text: str) -> ActionResult:
    """Type into a control using ValuePattern when available, else focus + keystrokes."""
    control = resolve(ref)
    if control is None:
        return ActionResult(False, "resolve", "the element could not be re-resolved")
    try:
        pattern = control.GetValuePattern()
        if pattern is not None and not bool(_safe(control, "IsReadOnly", False)):
            pattern.SetValue(text)
            return ActionResult(True, "ValuePattern", f"set {len(text)} characters", _rect(control))
    except Exception as exc:  # noqa: BLE001
        log.debug("ValuePattern failed: %s", exc)

    try:
        control.SetFocus()
    except Exception:  # noqa: BLE001
        pass
    try:
        control.SendKeys(text)
        return ActionResult(True, "SendKeys", f"typed {len(text)} characters", _rect(control))
    except Exception as exc:  # noqa: BLE001
        return ActionResult(False, "SendKeys", f"typing failed: {exc}", _rect(control))


def focus(ref: dict[str, Any] | ElementRef) -> ActionResult:
    control = resolve(ref)
    if control is None:
        return ActionResult(False, "resolve", "the element could not be re-resolved")
    try:
        control.SetFocus()
        return ActionResult(True, "SetFocus", "focused", _rect(control))
    except Exception as exc:  # noqa: BLE001
        return ActionResult(False, "SetFocus", str(exc), _rect(control))


def click_at(x: int, y: int) -> ActionResult:
    """Coordinate click — the last resort, recorded as such."""
    if not IS_WINDOWS:
        return ActionResult(False, "coordinates", "coordinate clicks are Windows-only")
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.SetCursorPos(int(x), int(y))
        time.sleep(0.05)
        user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
        user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
        return ActionResult(True, "coordinates", f"clicked screen position ({x}, {y})", (x, y, x, y), True)
    except Exception as exc:  # noqa: BLE001
        return ActionResult(False, "coordinates", str(exc))


def element_summary(nodes: list[dict[str, Any]], *, limit: int = 60) -> str:
    """Render an element tree as compact indented lines for a model."""
    lines: list[str] = []
    for node in nodes[:limit]:
        if node.get("offscreen"):
            continue
        indent = "  " * int(node.get("depth") or 0)
        name = node.get("name") or ""
        kind = (node.get("control_type") or "").replace("Control", "")
        identifier = node.get("automation_id") or ""
        rendered = f"{indent}- {kind}"
        if name:
            rendered += f" {name!r}"
        if identifier:
            rendered += f" #{identifier}"
        if node.get("value"):
            rendered += f" = {node['value'][:60]!r}"
        if node.get("rect"):
            left, top, right, bottom = node["rect"]
            rendered += f"  @({left},{top},{right - left}x{bottom - top})"
        if not node.get("enabled", True):
            rendered += " [disabled]"
        lines.append(rendered)
    return "\n".join(lines)


__all__ = [
    "ElementRef",
    "ActionResult",
    "available",
    "backend_health",
    "walk",
    "list_windows",
    "active_window",
    "find",
    "resolve",
    "invoke",
    "set_text",
    "focus",
    "click_at",
    "click_point",
    "control_at",
    "element_summary",
    "name_aliases",
]