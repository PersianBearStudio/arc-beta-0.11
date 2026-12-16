"""Memory endpoints: notes, search, preferences, decay."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from arc.core.kernel import Kernel
from arc.server.deps import get_kernel

router = APIRouter(prefix="/memory", tags=["memory"])


class NoteCreate(BaseModel):
    content: str = Field(min_length=1, max_length=20_000)
    kind: str = "fact"
    scope: str = "global"
    title: str = ""
    tags: list[str] = Field(default_factory=list)
    salience: float = Field(default=0.55, ge=0.0, le=1.0)
    pinned: bool = False


class NoteUpdate(BaseModel):
    content: str | None = None
    title: str | None = None
    kind: str | None = None
    tags: list[str] | None = None
    salience: float | None = Field(default=None, ge=0.0, le=1.0)
    pinned: bool | None = None
    archived: bool | None = None


class PreferenceUpsert(BaseModel):
    value: Any
    kind: str | None = None
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)


@router.get("/stats")
async def stats(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    return await kernel.memory.memory_stats()


@router.get("/notes")
async def list_notes(
    limit: int = 100,
    offset: int = 0,
    scope: str | None = None,
    kind: str | None = None,
    include_archived: bool = False,
    order: str = "salience",
    kernel: Kernel = Depends(get_kernel),
) -> dict[str, Any]:
    notes = kernel.memory.store.list_notes(
        limit=max(1, min(limit, 500)),
        offset=max(0, offset),
        scope=scope,
        kind=kind,
        include_archived=include_archived,
        order=order,
    )
    return {"notes": [note.to_dict() for note in notes], "count": len(notes)}


@router.post("/notes")
async def create_note(payload: NoteCreate, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    note, created = await kernel.memory.remember(
        payload.content,
        kind=payload.kind,
        scope=payload.scope,
        title=payload.title,
        tags=payload.tags,
        salience=payload.salience,
        source="user",
        pinned=payload.pinned,
    )
    return {"note": note.to_dict(), "created": created}


@router.patch("/notes/{note_id}")
async def update_note(
    note_id: str, payload: NoteUpdate, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    existing = kernel.memory.store.get_note(note_id)
    if existing is None:
        raise HTTPException(404, "note not found")
    fields = payload.model_dump(exclude_none=True)
    if "pinned" in fields:
        fields["pinned"] = 1 if fields["pinned"] else 0
    if "archived" in fields:
        fields["archived"] = 1 if fields["archived"] else 0
    kernel.memory.store.update_note(note_id, **fields)
    note = kernel.memory.store.get_note(note_id)
    if note is not None and ("content" in fields or "title" in fields or "tags" in fields):
        await kernel.memory.embed_pending(limit=5)
    return {"note": note.to_dict() if note else None}


@router.delete("/notes/{note_id}")
async def delete_note(note_id: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    if kernel.memory.store.get_note(note_id) is None:
        raise HTTPException(404, "note not found")
    removed = await kernel.memory.forget([note_id])
    return {"deleted": removed, "note_id": note_id}


@router.get("/search")
async def search(
    q: str,
    limit: int = 10,
    scope: str | None = None,
    kernel: Kernel = Depends(get_kernel),
) -> dict[str, Any]:
    if not q.strip():
        raise HTTPException(400, "query is empty")
    hits = await kernel.memory.recall(
        q, k=max(1, min(limit, 50)), scopes=[scope] if scope else None, touch=False
    )
    return {"query": q, "hits": [hit.to_dict() for hit in hits]}


@router.post("/decay")
async def apply_decay(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    return await kernel.memory.apply_decay()


@router.post("/reindex")
async def reindex(limit: int = 500, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    return await kernel.memory.embed_pending(limit=max(1, min(limit, 5_000)))


@router.get("/preferences")
async def list_preferences(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    preferences = kernel.memory.store.list_preferences()
    return {"preferences": [preference.to_dict() for preference in preferences]}


@router.put("/preferences/{key}")
async def set_preference(
    key: str, payload: PreferenceUpsert, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    preference = kernel.memory.store.set_preference(
        key, payload.value, kind=payload.kind, confidence=payload.confidence, provenance="user"
    )
    return preference.to_dict()


@router.delete("/preferences/{key}")
async def delete_preference(key: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    kernel.memory.store.delete_preference(key)
    return {"deleted": True, "key": key}