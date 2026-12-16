"""Async memory facade.

:class:`MemoryStore` is synchronous and thread-safe; this layer makes it pleasant to
use from async code by running reads and writes on the blocking pool, and adds the
operations that need both storage *and* embeddings:

* ``remember`` — dedupe-aware write plus vector indexing
* ``recall`` — hybrid retrieval
* ``embed_pending`` — backfill vectors after a backend change
* ``forget`` — user-initiated erasure (note + vectors)

Any store method not explicitly wrapped here is still reachable and still async —
``memory.list_projects()`` just works — so there is exactly one obvious way in.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from arc.logging_setup import get_logger
from arc.memory.embeddings import EmbeddingService
from arc.memory.models import Note
from arc.memory.recall import RecallHit, recall_notes
from arc.memory.store import MemoryStore
from arc.runtime import run_blocking

log = get_logger(__name__)

#: Scope names used throughout. Notes in ``global`` are visible everywhere.
SCOPE_GLOBAL = "global"


def project_scope(project_id: str) -> str:
    return f"project:{project_id}"


def session_scope(session_id: str) -> str:
    return f"session:{session_id}"


class MemoryService:
    """Async wrapper around a :class:`MemoryStore` plus embedding-backed recall."""

    def __init__(
        self,
        store: MemoryStore,
        embeddings: EmbeddingService,
        settings: Any = None,
    ) -> None:
        self._store = store
        self._embeddings = embeddings
        self._settings = settings

    # -- plumbing ----------------------------------------------------------

    @property
    def store(self) -> MemoryStore:
        return self._store

    @property
    def embeddings(self) -> EmbeddingService:
        return self._embeddings

    def __getattr__(self, name: str) -> Any:
        """Expose every store method as an async callable."""
        store = self.__dict__.get("_store")
        if store is None:
            raise AttributeError(name)
        attribute = getattr(store, name)  # AttributeError propagates for typos
        if not callable(attribute):
            return attribute

        async def _async_call(*args: Any, **kwargs: Any) -> Any:
            return await run_blocking(attribute, *args, **kwargs)

        _async_call.__name__ = name
        _async_call.__qualname__ = f"MemoryService.{name}"
        return _async_call

    async def close(self) -> None:
        await self._embeddings.aclose()
        await run_blocking(self._store.close)

    # -- notes -------------------------------------------------------------

    async def remember(
        self,
        content: str,
        *,
        kind: str = "fact",
        scope: str = SCOPE_GLOBAL,
        title: str = "",
        tags: Sequence[str] | None = None,
        salience: float = 0.55,
        source: str = "agent",
        mission_id: str | None = None,
        pinned: bool = False,
        index: bool = True,
        dedupe: bool = True,
    ) -> tuple[Note, bool]:
        """Store a note and index it. Returns ``(note, created)``.

        Reinforcement is intentional: repeating a fact makes it *more* memorable
        rather than adding a second copy.
        """
        note, created = await run_blocking(
            self._store.add_note,
            content,
            kind=kind,
            scope=scope,
            title=title,
            tags=list(tags or []),
            salience=salience,
            source=source,
            mission_id=mission_id,
            pinned=pinned,
            dedupe=dedupe,
        )
        if index and (created or await run_blocking(self._store.get_note_embedding, note.id) is None):
            await self._index_note(note)
        return note, created

    async def remember_many(self, items: Sequence[dict[str, Any]]) -> list[Note]:
        out: list[Note] = []
        for item in items:
            note, _created = await self.remember(**item)
            out.append(note)
        return out

    async def _index_note(self, note: Note) -> bool:
        try:
            vector = await self._embeddings.embed_one(note.text_for_index())
        except Exception as exc:  # noqa: BLE001 - indexing must never break a write
            log.warning("failed to embed note %s: %s", note.id, exc)
            return False
        if not vector:
            return False
        await run_blocking(
            self._store.put_note_embedding, note.id, self._embeddings.backend.name, vector
        )
        return True

    async def embed_pending(self, limit: int = 200) -> dict[str, int]:
        """Backfill vectors for notes indexed by a different (or no) backend."""
        await self._embeddings.refresh()
        backend = self._embeddings.backend.name
        pending = await run_blocking(self._store.notes_missing_embeddings, backend, limit)
        indexed = 0
        failed = 0
        for note in pending:
            if await self._index_note(note):
                indexed += 1
            else:
                failed += 1
        return {"backend": backend, "pending": len(pending), "indexed": indexed, "failed": failed}  # type: ignore[dict-item]

    async def recall(
        self,
        query: str,
        *,
        k: int | None = None,
        scopes: Sequence[str] | None = None,
        kinds: Sequence[str] | None = None,
        touch: bool = True,
    ) -> list[RecallHit]:
        memory_settings = getattr(self._settings, "memory", None)
        limit = k if k is not None else getattr(memory_settings, "recall_k", 8)
        return await recall_notes(
            query,
            store=self._store,
            embeddings=self._embeddings,
            k=limit,
            lexical_k=getattr(memory_settings, "lexical_k", 16),
            semantic_k=getattr(memory_settings, "semantic_k", 16),
            scopes=scopes,
            kinds=kinds,
            half_life_days=getattr(memory_settings, "recency_half_life_days", 30.0),
            touch=touch,
        )

    async def search(self, query: str, *, limit: int = 20, scopes: Sequence[str] | None = None) -> list[Note]:
        """Plain keyword search, for the memory browser UI."""
        rows = await run_blocking(self._store.search_notes_lexical, query, limit=limit, scopes=scopes)
        return [note for note, _rank in rows]

    async def forget(self, note_ids: Sequence[str], *, hard: bool = True) -> int:
        """Erase notes. Vectors and the FTS entry go with them via cascade/triggers."""
        if not note_ids:
            return 0
        if hard:
            return int(await run_blocking(self._store.delete_notes, list(note_ids)) or len(note_ids))
        for note_id in note_ids:
            await run_blocking(self._store.archive_note, note_id, True)
        return len(note_ids)

    async def apply_decay(self) -> dict[str, int]:
        settings = getattr(self._settings, "memory", None)
        return await run_blocking(
            self._store.decay_notes,
            half_life_days=getattr(settings, "recency_half_life_days", 30.0),
            min_salience=getattr(settings, "min_salience", 0.03),
        )

    async def memory_stats(self) -> dict[str, Any]:
        store_stats = await run_blocking(self._store.db.stats)
        notes = await run_blocking(self._store.list_notes, limit=1, include_archived=False)
        return {
            "storage": store_stats,
            "embeddings": self._embeddings.describe(),
            "has_notes": bool(notes),
        }

    # -- convenience (kept here because callers reach for them constantly) --

    async def recall_context(
        self,
        query: str,
        *,
        k: int = 6,
        extra_scopes: Sequence[str] | None = None,
    ) -> str:
        """Prompt-ready memory block for a query."""
        from arc.memory.recall import format_recall, relevance_gate

        scopes = [SCOPE_GLOBAL, *(extra_scopes or [])]
        hits = await self.recall(query, k=k * 2, scopes=scopes)
        return format_recall(relevance_gate(hits, max_hits=k))
