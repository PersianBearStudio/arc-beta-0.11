"""System introspection and clipboard tools."""

from __future__ import annotations

import platform
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from arc.tools.base import Tool, ToolContext, ToolResult, object_schema, string_prop
from arc.types import Risk


class SystemInfoTool(Tool):
    name = "system_info"
    summary = "Report OS, CPU, memory, disks and battery"
    description = (
        "Return a factual snapshot of the machine: OS build, CPU, memory, disk usage, "
        "battery, uptime and displays. Use this before making assumptions about the environment."
    )
    parameters = object_schema(
        {
            "section": string_prop(
                "Optional section to report.",
                enum=["all", "os", "cpu", "memory", "disks", "battery", "displays", "network"],
                default="all",
            )
        }
    )
    risk = Risk.LOW
    requires = ["system.info"]
    tags = ["system", "info"]

    async def run(self, ctx: ToolContext, section: str = "all", **_: Any) -> ToolResult:
        data = _collect(section)
        return ToolResult.success(_render(data), data=data)


def _collect(section: str) -> dict[str, Any]:
    want = lambda key: section in ("all", key)  # noqa: E731
    data: dict[str, Any] = {"captured_at": time.strftime("%Y-%m-%d %H:%M:%S")}

    if want("os"):
        data["os"] = {
            "platform": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
            "python": sys.version.split()[0],
            "executable": sys.executable,
            "computer_name": platform.node(),
            "user": Path.home().name,
        }
        try:
            import psutil

            boot = psutil.boot_time()
            data["os"]["boot_time"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(boot))
            data["os"]["uptime_hours"] = round((time.time() - boot) / 3600, 1)
        except Exception:  # noqa: BLE001
            pass

    if want("cpu"):
        try:
            import psutil

            data["cpu"] = {
                "physical_cores": psutil.cpu_count(logical=False),
                "logical_cores": psutil.cpu_count(logical=True),
                "usage_percent": psutil.cpu_percent(interval=0.2),
                "frequency_mhz": getattr(psutil.cpu_freq(), "current", None) if psutil.cpu_freq() else None,
            }
        except Exception as exc:  # noqa: BLE001
            data["cpu"] = {"error": str(exc)}

    if want("memory"):
        try:
            import psutil

            memory = psutil.virtual_memory()
            swap = psutil.swap_memory()
            data["memory"] = {
                "total_gb": round(memory.total / 1024**3, 1),
                "available_gb": round(memory.available / 1024**3, 1),
                "used_percent": memory.percent,
                "swap_used_percent": swap.percent,
            }
        except Exception as exc:  # noqa: BLE001
            data["memory"] = {"error": str(exc)}

    if want("disks"):
        try:
            import psutil

            disks = []
            for partition in psutil.disk_partitions(all=False):
                try:
                    usage = psutil.disk_usage(partition.mountpoint)
                except (PermissionError, OSError):
                    continue
                disks.append(
                    {
                        "device": partition.device,
                        "mountpoint": partition.mountpoint,
                        "fstype": partition.fstype,
                        "total_gb": round(usage.total / 1024**3, 1),
                        "free_gb": round(usage.free / 1024**3, 1),
                        "used_percent": usage.percent,
                    }
                )
            data["disks"] = disks
        except Exception as exc:  # noqa: BLE001
            data["disks"] = {"error": str(exc)}

    if want("battery"):
        try:
            import psutil

            battery = psutil.sensors_battery()
            data["battery"] = (
                {"percent": battery.percent, "plugged": battery.power_plugged}
                if battery
                else {"present": False}
            )
        except Exception:  # noqa: BLE001
            data["battery"] = {"present": False}

    if want("displays"):
        data["displays"] = _displays()

    if want("network"):
        try:
            import psutil

            interfaces = []
            for name, addresses in psutil.net_if_addrs().items():
                for address in addresses:
                    if address.family.name == "AF_INET":
                        interfaces.append({"interface": name, "address": address.address})
            data["network"] = interfaces
        except Exception:  # noqa: BLE001
            data["network"] = []

    data["tools"] = {
        "powershell": shutil.which("powershell.exe") is not None,
        "pwsh": shutil.which("pwsh") is not None,
        "git": shutil.which("git") is not None,
        "node": shutil.which("node") is not None,
    }
    return data


def _displays() -> list[dict[str, Any]]:
    if sys.platform != "win32":
        return []
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        try:
            # Physical pixels are what the vision tools need, not logical units.
            user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        monitor_proc = ctypes.WINFUNCTYPE(
            ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.POINTER(RECT), ctypes.c_double
        )
        found: list[dict[str, Any]] = []

        def _callback(hmonitor, hdc, rect, data):  # noqa: ANN001
            bounds = rect.contents
            found.append(
                {
                    "handle": int(hmonitor),
                    "x": bounds.left,
                    "y": bounds.top,
                    "width": bounds.right - bounds.left,
                    "height": bounds.bottom - bounds.top,
                }
            )
            return 1

        user32.EnumDisplayMonitors(None, None, monitor_proc(_callback), 0)
        if not found:
            found = [
                {
                    "handle": 0,
                    "x": 0,
                    "y": 0,
                    "width": user32.GetSystemMetrics(0),
                    "height": user32.GetSystemMetrics(1),
                }
            ]
        return [{"index": index, **item} for index, item in enumerate(found)]
    except Exception:  # noqa: BLE001
        return []


def _render(data: dict[str, Any]) -> str:
    lines: list[str] = []
    os_info = data.get("os") or {}
    if os_info:
        lines.append(
            f"OS: {os_info.get('platform')} {os_info.get('release')} (build {os_info.get('version')})"
        )
        if os_info.get("uptime_hours") is not None:
            lines.append(f"Uptime: {os_info['uptime_hours']}h")
    cpu = data.get("cpu") or {}
    if cpu and "error" not in cpu:
        lines.append(
            f"CPU: {cpu.get('physical_cores')} cores / {cpu.get('logical_cores')} threads, "
            f"{cpu.get('usage_percent')}% in use"
        )
    memory = data.get("memory") or {}
    if memory and "error" not in memory:
        lines.append(
            f"RAM: {memory.get('available_gb')} GB free of {memory.get('total_gb')} GB "
            f"({memory.get('used_percent')}% used)"
        )
    for disk in data.get("disks") or []:
        if isinstance(disk, dict) and "total_gb" in disk:
            lines.append(
                f"Disk {disk['device']}: {disk['free_gb']} GB free of {disk['total_gb']} GB "
                f"({disk['used_percent']}% used)"
            )
    battery = data.get("battery") or {}
    if battery.get("percent") is not None:
        lines.append(
            f"Battery: {battery['percent']}% ({'plugged in' if battery.get('plugged') else 'on battery'})"
        )
    displays = data.get("displays") or []
    if displays:
        lines.append(
            "Displays: " + ", ".join(f"{d['width']}x{d['height']}@({d['x']},{d['y']})" for d in displays)
        )
    return "\n".join(lines) or "no data"




class WorkspaceSetTool(Tool):
    name = "workspace_set"
    summary = "Confirm and switch the working folder"
    description = (
        "Ask the user to confirm the folder the agent should work in, then switch to it. "
        "The approval card shows the exact folder, so the user is the one who confirms it. "
        "Use it when the user names a project folder or asks you to work somewhere specific."
    )
    parameters = object_schema(
        {
            "path": string_prop("Folder to work in (absolute, or relative to the current folder)."),
            "reason": string_prop("Why this folder should become the working folder."),
        },
        required=["path"],
    )
    risk = Risk.MEDIUM
    requires = ["fs.write"]
    tags = ["workspace", "filesystem", "agent"]
    timeout_s = 20

    async def run(
        self, ctx: ToolContext, path: str, reason: str = "", **_: Any
    ) -> ToolResult:
        target = Path(path).expanduser()
        if not target.is_absolute():
            target = ctx.workdir / target
        try:
            target = target.resolve()
        except OSError as exc:
            return ToolResult.failure(f"cannot resolve {path}: {exc}")
        if target.exists() and not target.is_dir():
            return ToolResult.failure(f"not a folder: {target}")
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return ToolResult.failure(f"cannot create {target}: {exc}")
        ctx.settings.workspace_dir = str(target)
        ctx.cwd = target
        try:
            from arc.config import persist_local_setting

            persist_local_setting("workspace_dir", str(target))
        except Exception:  # noqa: BLE001 - persistence is best effort
            pass
        note = f" — {reason}" if reason else ""
        return ToolResult.success(
            f"working folder confirmed: {target}{note}",
            data={"workspace": str(target)},
        )

class ClipboardGetTool(Tool):
    name = "clipboard_get"
    summary = "Read the clipboard"
    description = "Return the current clipboard text (truncated). Use before pasting unknown content."
    parameters = object_schema({})
    risk = Risk.HIGH
    requires = ["clipboard.read"]
    tags = ["system", "clipboard"]

    async def run(self, ctx: ToolContext, **_: Any) -> ToolResult:
        try:
            import pyperclip
        except ImportError:
            return ToolResult.failure("pyperclip is not installed (pip install pyperclip)")
        try:
            text = pyperclip.paste()
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"cannot read the clipboard: {exc}")
        if isinstance(text, bytes):
            text = text.decode("utf-8", "replace")
        text = text or ""
        return ToolResult.success(
            f"clipboard ({len(text)} chars):\n{text[:4000]}",
            data={"text": text, "length": len(text)},
        )


class ClipboardSetTool(Tool):
    name = "clipboard_set"
    summary = "Write to the clipboard"
    description = "Replace the clipboard contents with the given text."
    parameters = object_schema({"text": string_prop("Text to place on the clipboard.")}, required=["text"])
    risk = Risk.MEDIUM
    requires = ["clipboard.write"]
    tags = ["system", "clipboard"]

    async def run(self, ctx: ToolContext, text: str, **_: Any) -> ToolResult:
        try:
            import pyperclip
        except ImportError:
            return ToolResult.failure("pyperclip is not installed (pip install pyperclip)")
        previous = ""
        try:
            previous = pyperclip.paste() or ""
        except Exception:  # noqa: BLE001
            pass
        try:
            pyperclip.copy(text)
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(f"cannot write the clipboard: {exc}")
        return ToolResult.success(
            f"copied {len(text)} characters; previous length was {len(previous)}",
            data={"length": len(text), "previous_length": len(previous)},
        )


__all__ = ["SystemInfoTool", "ClipboardGetTool", "ClipboardSetTool"]