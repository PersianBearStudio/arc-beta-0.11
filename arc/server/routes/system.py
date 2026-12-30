"""Health, doctor, settings and event-history endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from arc.core.kernel import Kernel
from arc.doctor import capability_report, run_doctor
from arc.events import get_event_bus
from arc.runtime import run_blocking
from arc.server.deps import get_kernel

router = APIRouter(tags=["system"])


@router.get("/health")
async def health(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    return {
        "ok": True,
        "app": kernel.settings.app_name,
        "version": kernel.settings.version,
        "started": kernel._started,
        "tools": len(kernel.registry),
        "providers": kernel.llm.provider_ids,
    }


@router.get("/doctor")
async def doctor(
    probe: bool = False,
    kernel: Kernel = Depends(get_kernel),
) -> dict[str, Any]:
    if probe:
        report = await run_doctor(kernel, probe_network=True)
        return {**report.to_dict(), "rendered": report.render()}
    return capability_report(kernel)


@router.get("/doctor/render")
async def doctor_rendered(probe: bool = True, kernel: Kernel = Depends(get_kernel)) -> dict[str, str]:
    report = await run_doctor(kernel, probe_network=probe)
    return {"text": report.render()}


@router.get("/status")
async def status(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    return kernel.status()


@router.get("/events")
async def recent_events(limit: int = 100) -> dict[str, Any]:
    bus = get_event_bus()
    events = bus.recent(max(1, min(limit, 400)))
    return {"events": [event.to_dict() for event in events], "subscribers": bus.subscriber_count}


class SettingsPatch(BaseModel):
    """Only a safe subset is writable at runtime."""

    log_level: str | None = None
    default_role: str | None = None
    voice_enabled: bool | None = None
    voice_continuous: bool | None = None
    voice_wake_word: str | None = None
    voice_language: str | None = None
    voice_barge_in: bool | None = None
    vision_allow_cloud_upload: bool | None = None
    vision_max_image_dim: int | None = Field(default=None, ge=400, le=2400)
    loop_max_tool_calls: int | None = Field(default=None, ge=1, le=500)
    loop_max_cost_usd: float | None = Field(default=None, ge=0.0)
    loop_max_wall_clock_s: float | None = Field(default=None, ge=10.0)
    auto_summarize: bool | None = None
    browser_headless: bool | None = None
    cursor_enabled: bool | None = None
    cursor_color: str | None = None
    workspace_dir: str | None = None


@router.get("/settings")
async def read_settings(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    return kernel.settings.public_dict()


@router.patch("/settings")
async def patch_settings(
    patch: SettingsPatch, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    """Apply a whitelisted subset of settings.

    Security policy is deliberately absent: the agent may never widen its own
    privileges, and the API surface reflects that.
    """
    settings = kernel.settings
    changes: list[str] = []
    if patch.log_level:
        settings.log_level = patch.log_level.upper()
        changes.append("log_level")
    if patch.default_role:
        if patch.default_role not in {"reasoning", "coding", "vision", "fast"}:
            raise HTTPException(400, "unknown role")
        settings.default_role = patch.default_role
        changes.append("default_role")
    if patch.voice_enabled is not None:
        settings.voice.enabled = patch.voice_enabled
        changes.append("voice.enabled")
    if patch.voice_continuous is not None:
        settings.voice.continuous = patch.voice_continuous
        changes.append("voice.continuous")
    if patch.voice_wake_word:
        settings.voice.wake_word = patch.voice_wake_word
        changes.append("voice.wake_word")
    if patch.voice_language:
        settings.voice.language = patch.voice_language
        changes.append("voice.language")
    if patch.voice_barge_in is not None:
        settings.voice.barge_in = patch.voice_barge_in
        changes.append("voice.barge_in")
    if patch.vision_allow_cloud_upload is not None:
        settings.vision.allow_cloud_upload = patch.vision_allow_cloud_upload
        changes.append("vision.allow_cloud_upload")
    if patch.vision_max_image_dim is not None:
        settings.vision.max_image_dim = patch.vision_max_image_dim
        changes.append("vision.max_image_dim")
    if patch.loop_max_tool_calls is not None:
        settings.loop.max_tool_calls = patch.loop_max_tool_calls
        changes.append("loop.max_tool_calls")
    if patch.loop_max_cost_usd is not None:
        settings.loop.max_cost_usd = patch.loop_max_cost_usd
        changes.append("loop.max_cost_usd")
    if patch.loop_max_wall_clock_s is not None:
        settings.loop.max_wall_clock_s = patch.loop_max_wall_clock_s
        changes.append("loop.max_wall_clock_s")
    if patch.auto_summarize is not None:
        settings.memory.auto_summarize = patch.auto_summarize
        changes.append("memory.auto_summarize")
    if patch.browser_headless is not None:
        settings.browser.headless = patch.browser_headless
        changes.append("browser.headless")
    if patch.cursor_color is not None:
        settings.cursor.color = patch.cursor_color
        changes.append("cursor.color")
    if patch.cursor_enabled is not None:
        await run_blocking(kernel.apply_cursor_mode, patch.cursor_enabled)
        changes.append("cursor.enabled")
    if patch.workspace_dir is not None:
        from pathlib import Path as _Path

        raw = patch.workspace_dir.strip()
        if raw:
            target = _Path(raw).expanduser()
            if not target.is_absolute():
                target = (_Path.cwd() / target).resolve()
            if target.exists() and not target.is_dir():
                raise HTTPException(400, "the working folder must be a directory")
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise HTTPException(400, f"cannot create the working folder: {exc}") from exc
            settings.workspace_dir = str(target)
        else:
            settings.workspace_dir = ""
        try:
            from arc.config import persist_local_setting

            persist_local_setting("workspace_dir", settings.workspace_dir)
        except Exception:  # noqa: BLE001 - persistence is best effort
            pass
        changes.append("workspace_dir")
    return {"ok": True, "changed": changes, "settings": settings.public_dict()}


@router.get("/fs/dirs")
async def list_dirs(
    path: str | None = None,
    kernel: Kernel = Depends(get_kernel),
) -> dict[str, Any]:
    """List sub-folders for the working-folder picker.

    Only directories are returned (never file contents), and unreadable folders
    are skipped instead of failing the whole listing.
    """
    import os
    from pathlib import Path as _Path

    raw = (path or "").strip()
    if raw:
        target = _Path(raw).expanduser()
        if not target.is_absolute():
            target = (_Path.cwd() / target).resolve()
    else:
        target = kernel.settings.workspace
    try:
        target = target.resolve()
    except OSError:
        pass
    if not target.exists() or not target.is_dir():
        raise HTTPException(404, f"folder not found: {target}")

    dirs: list[dict[str, str]] = []
    try:
        entries = sorted(os.scandir(target), key=lambda item: item.name.lower())
    except OSError as exc:
        raise HTTPException(400, f"cannot read this folder: {exc}") from exc
    for entry in entries:
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        if entry.name.startswith("$") or entry.name in {"System Volume Information", "node_modules", ".git"}:
            continue
        dirs.append({"name": entry.name, "path": str(_Path(entry.path))})

    drives: list[str] = []
    if os.name == "nt":
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            root = f"{letter}:\\"
            if os.path.exists(root):
                drives.append(root)

    home = _Path.home()
    quick: list[dict[str, str]] = []
    for label, candidate in (
        ("Home", home),
        ("Desktop", home / "Desktop"),
        ("Downloads", home / "Downloads"),
        ("Documents", home / "Documents"),
    ):
        try:
            if candidate.exists() and candidate.is_dir():
                quick.append({"name": label, "path": str(candidate)})
        except OSError:
            continue

    parent = str(target.parent) if target.parent != target else None
    return {
        "path": str(target),
        "parent": parent,
        "dirs": dirs,
        "drives": drives,
        "quick": quick,
        "workspace": str(kernel.settings.workspace),
        "workspace_dir": kernel.settings.workspace_dir,
    }
