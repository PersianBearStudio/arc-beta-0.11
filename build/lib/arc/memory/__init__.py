"""Long-term memory: SQLite storage, embeddings, hybrid recall.

Typical use::

    from arc.memory import open_memory

    memory = open_memory(settings)
    await memory.remember("The user prefers PowerShell over cmd", kind="preference")
    hits = await memory.recall("which shell does the user like?")
"""

from __future__ import annotations

from arc.config import Settings, get_settings
from arc.memory.db import Database
from arc.memory.embeddings import (
    ApiEmbedder,
    EmbeddingBackend,
    EmbeddingService,
    HashingEmbedder,
    blob_to_vector,
    cosine,
    l2_normalize,
    vector_to_blob,
)
from arc.memory.models import (
    ApprovalRecord,
    Artifact,
    ErrorPattern,
    Experience,
    Message,
    Mission,
    Note,
    Observation,
    Preference,
    Project,
    Session,
    Task,
    ToolCallRecord,
)
from arc.memory.recall import RecallHit, format_recall, recall_notes, relevance_gate
from arc.memory.service import SCOPE_GLOBAL, MemoryService, project_scope, session_scope
from arc.memory.store import MemoryStore

__all__ = [
    "open_memory",
    "Database",
    "MemoryStore",
    "MemoryService",
    "EmbeddingService",
    "EmbeddingBackend",
    "HashingEmbedder",
    "ApiEmbedder",
    "RecallHit",
    "recall_notes",
    "format_recall",
    "relevance_gate",
    "vector_to_blob",
    "blob_to_vector",
    "l2_normalize",
    "cosine",
    "SCOPE_GLOBAL",
    "project_scope",
    "session_scope",
    # models
    "Session",
    "Message",
    "Mission",
    "Task",
    "Observation",
    "Note",
    "Preference",
    "Experience",
    "ErrorPattern",
    "ToolCallRecord",
    "ApprovalRecord",
    "Project",
    "Artifact",
]


def open_memory(settings: Settings | None = None, *, db_path: str | None = None) -> MemoryService:
    """Open the memory subsystem for the given settings (defaults to global)."""
    resolved = settings or get_settings()
    resolved.ensure_dirs()
    store = MemoryStore(db_path or resolved.db_path)
    embeddings = EmbeddingService(settings=resolved)
    return MemoryService(store, embeddings, resolved)
