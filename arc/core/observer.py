"""Observation: the factual snapshot the agent reasons from.

Cheap, safe, and boring on purpose. Observation answers "where am I and what is the
machine doing" without touching anything sensitive: no clipboard contents, no file
contents, no credentials. Deeper inspection happens through tools, gated by policy.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from arc.logging_setup import get_logger
from arc.runtime import IS_WINDOWS, module_available, run_blocking

log = get_logger(__name__)

#: Folders worth mentioning to the model without listing them.
COMMON_FOLDERS = ("Desktop", "Downloads", "Documents", "Pictures", "Videos", "Music")


@dataclass(slots=True)
class Snapshot:
    data: dict[str, Any] = field(default_factory=dict)
    observed_at: float = field(default_factory=time.time)
    duration_ms: float = 0.0

    @property
    def summary(self) -> str:
        parts: list[str] = []
        for key in ("active_window", "working_directory", "disk_free_gb"):
            value = self.data.get(key)
            if value:
                parts.append(f"{key}={value}")
        return ", ".join(parts) or "environment snapshot"

    def to_dict(self) -> dict[str, Any]:
        return dict(self.data)


async def observe(
    *, include_processes: bool = True, include_window: bool = True, cwd: Path | str | None = None
) -> Snapshot:
    """Snapshot the environment.

    ``cwd`` must be the *mission's* working directory, not the server's: the planner
    reads this and decides where relative paths land, so reporting the wrong one
    makes the agent write files in the wrong place.
    """
    started = time.perf_counter()
    # Resolve to an absolute path: a relative working directory would be echoed to
    # the planner, which then anchors relative tool paths to it and doubles the path.
    if cwd:
        working = Path(cwd).expanduser().resolve()
    else:
        working = Path.cwd().resolve()
    data: dict[str, Any] = {
        "now": time.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "platform": "Windows" if IS_WINDOWS else os.name,
        "user": Path.home().name,
        "home": str(Path.home()),
        "working_directory": str(working),
        "server_directory": str(Path.cwd()),
    }

    folders: dict[str, str] = {}
    for name in COMMON_FOLDERS:
        candidate = Path.home() / name
        if candidate.is_dir():
            folders[name] = str(candidate)
    data["folders"] = folders

    if include_window and IS_WINDOWS:
        try:
            from arc.vision import capture as capture_module

            window = await run_blocking(capture_module.foreground_window, timeout=4)
            if window and window.get("title"):
                data["active_window"] = window["title"]
        except Exception as exc:  # noqa: BLE001
            log.debug("foreground window probe failed: %s", exc)

    try:
        import psutil

        memory = await run_blocking(psutil.virtual_memory, timeout=4)
        data["memory_free_gb"] = round(memory.available / 1024**3, 1)
        data["memory_used_percent"] = memory.percent
        if IS_WINDOWS:
            usage = await run_blocking(psutil.disk_usage, "C:\\", timeout=4)
            data["disk_free_gb"] = round(usage.free / 1024**3, 1)
        if include_processes:
            processes = []
            for process in sorted(
                psutil.process_iter(["name", "memory_info"]),
                key=lambda p: (p.info.get("memory_info").rss if p.info.get("memory_info") else 0),
                reverse=True,
            )[:5]:
                info = process.info
                memory_info = info.get("memory_info")
                if not info.get("name") or not memory_info:
                    continue
                processes.append(
                    {"name": info["name"], "memory_mb": round(memory_info.rss / 1024**2)}
                )
            data["top_processes"] = processes
        battery = await run_blocking(psutil.sensors_battery, timeout=3)
        if battery is not None:
            data["battery"] = {"percent": battery.percent, "plugged": battery.power_plugged}
    except Exception as exc:  # noqa: BLE001
        data["system_probe_error"] = str(exc)

    # Honest capability flags — the planner must not assume a missing feature exists.
    data["capabilities"] = {
        "screen_capture": module_available("mss"),
        "ui_automation": module_available("uiautomation"),
        "ocr_local": module_available("pytesseract") and bool(_which("tesseract")),
        "browser": module_available("playwright"),
        "voice": module_available("sounddevice"),
        "powershell": bool(_which("powershell.exe") or _which("powershell")),
        "git": bool(_which("git")),
    }
    # The agent's own body: knowing it has a pointer and real input is what makes it use
    # them instead of only describing what the user could do.
    data["capabilities"]["real_input"] = bool(IS_WINDOWS)
    try:
        from arc.vision import cursor as cursor_module

        cursor_status = cursor_module.get_cursor_controller().status()
        data["capabilities"]["virtual_cursor"] = bool(cursor_status.get("available"))
        data["cursor"] = {
            "enabled": bool(cursor_status.get("enabled")),
            "position": cursor_status.get("position"),
        }
    except Exception as exc:  # noqa: BLE001
        log.debug("cursor probe failed: %s", exc)
        data["capabilities"]["virtual_cursor"] = False

    return Snapshot(
        data=data,
        duration_ms=(time.perf_counter() - started) * 1000,
    )


def _which(name: str) -> str | None:
    import shutil

    return shutil.which(name)


def compact(snapshot: Snapshot, *, max_chars: int = 1_800) -> str:
    """A short textual rendering for logs and transcript headers."""
    import json

    text = json.dumps(snapshot.data, ensure_ascii=False, indent=2, default=str)
    if len(text) > max_chars:
        text = text[:max_chars] + "…"
    return text


__all__ = ["Snapshot", "observe", "compact", "COMMON_FOLDERS"]