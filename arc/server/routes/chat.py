"""Chat and session endpoints.

``POST /api/chat`` starts a turn and returns immediately; the answer streams over the
WebSocket. Pass ``wait=true`` to block until the turn finishes and receive the full
outcome — that is what the CLI and the integration tests use.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from arc.core.kernel import Kernel, TurnAttachments
from arc.server.deps import get_kernel, get_turns
from arc.util import truncate

router = APIRouter(tags=["chat"])


class ChatRequest(BaseModel):
    text: str = Field(min_length=1, max_length=32_000)
    session_id: str | None = None
    stream: bool = True
    wait: bool = False
    cwd: str | None = None
    timeout_s: float = Field(default=900.0, ge=1, le=3600)
    #: Artifact ids produced by ``POST /api/uploads``.
    attachments: list[str] = Field(default_factory=list)


def _build_attachments(kernel: Kernel, ids: list[str]) -> Any:
    """Turn uploaded artifact ids into model-ready context."""
    from arc.server.routes.artifacts import (
        IMAGE_SUFFIXES,
        _authorised_path,
        _extract_context,
    )
    from arc.vision.capture import data_url
    from arc.vision.privacy import evaluate as privacy_evaluate

    attachments = TurnAttachments()
    if not ids:
        return attachments

    vision_allowed, vision_reason = (True, "")
    try:
        candidates = kernel.llm.candidates("vision", need_vision=True)
        provider = candidates[0][0] if candidates else None
        vision_allowed, vision_reason = privacy_evaluate(kernel.settings, provider)
    except Exception:  # noqa: BLE001
        vision_allowed, vision_reason = False, "vision is unavailable"

    for artifact_id in ids[:8]:
        rows = kernel.memory.store.db.query("SELECT * FROM artifacts WHERE id = ?", (artifact_id,))
        if not rows:
            continue
        from arc.memory.models import Artifact

        record = Artifact.from_row(rows[0])
        path = _authorised_path(kernel, record.path)
        if path is None:
            continue
        display_name = record.label or path.name
        attachments.names.append(display_name)

        if path.suffix.lower() in IMAGE_SUFFIXES:
            attachments.files.append({"name": display_name, "path": str(path), "kind": "image"})
            if not vision_allowed:
                attachments.notes.append(
                    f"{path.name} was not sent: {vision_reason}"
                )
                continue
            try:
                attachments.images.append(data_url(path, max_dim=1400))
            except Exception as exc:  # noqa: BLE001
                attachments.notes.append(f"{path.name} could not be encoded: {exc}")
            continue

        context = _extract_context(path)
        if context.get("kind") == "text":
            attachments.files.append({"name": display_name, "path": str(path), "kind": "text"})
            attachments.text_blocks.append({"name": display_name, "text": context.get("text", "")})
        else:
            attachments.files.append({"name": display_name, "path": str(path), "kind": "binary"})
            attachments.notes.append(f"{display_name} is binary and was not inlined (path: {path})")

    return attachments


@router.post("/chat")
async def chat(
    request: ChatRequest,
    kernel: Kernel = Depends(get_kernel),
    turns: dict[str, Any] = Depends(get_turns),
) -> dict[str, Any]:
    session = kernel.memory.store.ensure_session(
        request.session_id, title=truncate(" ".join(request.text.split()), 60)
    )
    attachments = _build_attachments(kernel, request.attachments)
    task = asyncio.create_task(
        kernel.handle(
            request.text,
            session_id=session.id,
            stream=request.stream,
            cwd=request.cwd,
            attachments=attachments,
        )
    )
    turns[session.id] = task
    task.add_done_callback(lambda finished: _cleanup(turns, session.id, finished))

    if not request.wait:
        await asyncio.sleep(0)
        return {
            "accepted": True,
            "session_id": session.id,
            "status": "started",
            "note": "answers stream over /ws",
        }

    try:
        outcome = await asyncio.wait_for(asyncio.shield(task), timeout=request.timeout_s)
    except TimeoutError:
        raise HTTPException(504, "the turn did not finish within the timeout") from None
    return outcome.to_dict()


@router.get("/sessions")
async def list_sessions(
    limit: int = 50, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    sessions = kernel.memory.store.list_sessions(limit=max(1, min(limit, 200)))
    return {"sessions": [session.to_dict() for session in sessions]}


@router.get("/sessions/{session_id}")
async def get_session(session_id: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    session = kernel.memory.store.get_session(session_id)
    if session is None:
        raise HTTPException(404, "session not found")
    messages = kernel.memory.store.messages(session_id, limit=500)
    return {
        "session": session.to_dict(),
        "messages": [message.to_dict() for message in messages],
    }


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    kernel.memory.store.delete_session(session_id)
    return {"deleted": True, "session_id": session_id}


@router.post("/sessions/{session_id}/title")
async def rename_session(
    session_id: str, payload: dict[str, str], kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    title = (payload.get("title") or "").strip()
    if not title:
        raise HTTPException(400, "title is required")
    kernel.memory.store.update_session(session_id, title=title[:200])
    return {"ok": True, "title": title[:200]}


@router.post("/sessions")
async def create_session(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    session = kernel.memory.store.ensure_session()
    return session.to_dict()


@router.get("/turns/active")
async def active_turns(
    kernel: Kernel = Depends(get_kernel), turns: dict[str, Any] = Depends(get_turns)
) -> dict[str, Any]:
    return {
        "active": [
            {"session_id": session_id, "done": task.done()}
            for session_id, task in turns.items()
        ]
    }


def _cleanup(turns: dict[str, Any], session_id: str, task: asyncio.Task) -> None:
    try:
        if task.exception() is not None:
            pass
    except (asyncio.CancelledError, Exception):  # noqa: BLE001
        pass
    turns.pop(session_id, None)