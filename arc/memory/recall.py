"""Hybrid recall: lexical (BM25) + vector cosine, fused, reranked, deduplicated.

Why hybrid rather than vectors alone:

* Lexical search nails exact identifiers — file names, error codes, "PROJECT_STATUS.md".
* Vector search catches paraphrase and topic proximity.
* Reciprocal-rank fusion combines them without needing comparable score scales.
* A recency/salience rerank keeps the working set relevant instead of merely similar.
* Near-duplicate suppression stops five phrasings of one fact from filling the context.

The pipeline is deterministic given the same database, which is what makes recall
testable.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from arc.logging_setup import get_logger
from arc.memory.embeddings import EmbeddingService, cosine
from arc.memory.models import Note
from arc.memory.store import MemoryStore

log = get_logger(__name__)

#: Reciprocal-rank-fusion constant. 60 is the value from the original RRF paper and
#: behaves well when fusing two shallow ranked lists.
RRF_K = 60.0

#: Two notes this similar are considered the same fact for suppression purposes.
DUPLICATE_SIMILARITY = 0.93

#: Weight of the salience term relative to similarity. Recency is a tie-breaker,
#: not a dominator — otherwise old-but-important memory gets starved.
SALIENCE_WEIGHT = 0.30
RECENCY_WEIGHT = 0.15


@dataclass(slots=True)
class RecallHit:
    note: Note
    score: float
    lexical_rank: int | None = None
    semantic_rank: int | None = None
    lexical_score: float = 0.0
    similarity: float = 0.0
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "note": self.note.to_dict(),
            "score": round(self.score, 5),
            "lexical_rank": self.lexical_rank,
            "semantic_rank": self.semantic_rank,
            "lexical_score": round(self.lexical_score, 5),
            "similarity": round(self.similarity, 4),
            "reasons": self.reasons,
        }


def _recency_factor(last_used: float | None, created: float, half_life_days: float, now: float) -> float:
    reference = last_used or created or now
    age_days = max(0.0, (now - reference) / 86_400.0)
    if half_life_days <= 0:
        return 1.0
    return float(0.5 ** (age_days / half_life_days))


async def recall_notes(
    query: str,
    *,
    store: MemoryStore,
    embeddings: EmbeddingService,
    k: int = 8,
    lexical_k: int = 16,
    semantic_k: int = 16,
    scopes: Sequence[str] | None = None,
    kinds: Sequence[str] | None = None,
    half_life_days: float = 30.0,
    touch: bool = True,
    now: float | None = None,
) -> list[RecallHit]:
    """Return the ``k`` most useful notes for ``query``.

    Empty query falls back to a pure salience/recency listing, which is what a
    fresh session wants for project context.
    """
    reference = now if now is not None else time.time()
    query = (query or "").strip()

    if not query:
        candidates = store.list_notes(limit=k, include_archived=False, order="salience")
        hits = [RecallHit(note=note, score=float(note.pinned), reasons=["salience"]) for note in candidates]
        candidates_by_scope = [h for h in hits if not scopes or h.note.scope in scopes]
        return candidates_by_scope[:k]

    # -- lexical pass ------------------------------------------------------
    lexical_rank: dict[str, int] = {}
    lexical_score: dict[str, float] = {}
    for rank, (note, bm25) in enumerate(
        store.search_notes_lexical(query, limit=lexical_k, scopes=scopes), start=1
    ):
        lexical_rank[note.id] = rank
        lexical_score[note.id] = bm25

    # -- semantic pass -----------------------------------------------------
    similarity: dict[str, float] = {}
    backend_name = embeddings.backend.name
    # Only vectors produced by the *current* backend are comparable; a stale
    # backend's vectors are ignored and re-embedded lazily instead.
    pool = store.notes_for_semantic(
        scopes=scopes, kinds=kinds, limit=max(200, semantic_k * 100), backend=backend_name
    )
    query_vector = await embeddings.embed_one(query)
    if query_vector and pool:
        query_dim = len(query_vector)
        scored: list[tuple[float, str]] = []
        for note, vector in pool:
            if not vector or len(vector) != query_dim:
                continue
            sim = cosine(query_vector, vector)
            if sim > 0.0:
                scored.append((sim, note.id))
        scored.sort(reverse=True)
        for sim, note_id in scored[:semantic_k]:
            similarity[note_id] = sim

    candidate_ids = set(lexical_rank) | set(similarity)
    if not candidate_ids:
        return []

    notes = store.get_notes(list(candidate_ids))
    if scopes or kinds:
        notes = {
            note_id: note
            for note_id, note in notes.items()
            if (not scopes or note.scope in scopes) and (not kinds or note.kind in kinds)
        }
    if not notes:
        return []

    semantic_order = {note_id: rank for rank, note_id in enumerate(
        [nid for _sim, nid in sorted(((s, nid) for nid, s in similarity.items()), reverse=True)], start=1
    )}

    hits: list[RecallHit] = []
    for note_id, note in notes.items():
        lex_rank = lexical_rank.get(note_id)
        sem_rank = semantic_order.get(note_id)
        fused = 0.0
        reasons: list[str] = []
        if lex_rank is not None:
            fused += 1.0 / (RRF_K + lex_rank)
            reasons.append(f"lexical#{lex_rank}")
        if sem_rank is not None:
            fused += 1.0 / (RRF_K + sem_rank)
            reasons.append(f"semantic#{sem_rank}")
        if note.pinned:
            fused *= 1.25
            reasons.append("pinned")
        salience_term = SALIENCE_WEIGHT * float(note.salience) / (RRF_K + 1.0)
        recency_term = (
            RECENCY_WEIGHT
            * _recency_factor(note.last_used_at, note.created_at, half_life_days, reference)
            / (RRF_K + 1.0)
        )
        hits.append(
            RecallHit(
                note=note,
                score=fused + salience_term + recency_term,
                lexical_rank=lex_rank,
                semantic_rank=sem_rank,
                lexical_score=lexical_score.get(note_id, 0.0),
                similarity=similarity.get(note_id, 0.0),
                reasons=reasons,
            )
        )

    hits.sort(key=lambda hit: (-hit.score, -hit.note.salience, -(hit.note.last_used_at or 0.0)))

    # -- near-duplicate suppression ---------------------------------------
    kept: list[RecallHit] = []
    for hit in hits:
        duplicate = False
        for existing in kept:
            if _same_fact(hit, existing, store):
                duplicate = True
                break
        if not duplicate:
            kept.append(hit)
        if len(kept) >= k:
            break

    if touch and kept:
        store.touch_notes([hit.note.id for hit in kept])

    if backend_name:
        log.debug("recall backend=%s pool=%s hits=%s", backend_name, len(pool), len(kept))
    return kept


def _same_fact(a: RecallHit, b: RecallHit, store: MemoryStore) -> bool:
    if a.note.fingerprint and a.note.fingerprint == b.note.fingerprint:
        return True
    if a.similarity and b.similarity:
        return a.similarity >= DUPLICATE_SIMILARITY and b.similarity >= DUPLICATE_SIMILARITY
    return _token_overlap(a.note.content, b.note.content) > 0.9


def _token_overlap(left: str, right: str) -> float:
    from arc.util import tokenize

    a, b = set(tokenize(left)), set(tokenize(right))
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def format_recall(hits: Sequence[RecallHit], *, max_chars: int = 1_600) -> str:
    """Render hits as compact context for a prompt."""
    if not hits:
        return ""
    lines = ["Relevant memory:"]
    budget = max_chars
    for hit in hits:
        note = hit.note
        label = note.kind
        if note.title:
            label += f"/{note.title}"
        text = " ".join(note.content.split())
        line = f"- [{label}] {text}"
        if len(line) > budget:
            line = line[: max(0, budget - 1)] + "…"
        lines.append(line)
        budget -= len(line)
        if budget <= 0:
            break
    return "\n".join(lines)


def relevance_gate(hits: Sequence[RecallHit], *, min_score: float = 0.004, max_hits: int = 6) -> list[RecallHit]:
    """Trim a recall list down to what is actually worth putting in the prompt."""
    return [hit for hit in hits[:max_hits] if hit.score >= min_score]


def similarity_bucket(score: float) -> str:
    if score >= 0.85:
        return "very-high"
    if score >= 0.6:
        return "high"
    if score >= 0.35:
        return "moderate"
    return "low"


__all__ = [
    "RecallHit",
    "recall_notes",
    "format_recall",
    "relevance_gate",
    "similarity_bucket",
    "RRF_K",
]
