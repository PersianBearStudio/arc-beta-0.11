"""Embedding backends and vector packing.

Two honest modes:

* **provider** — a real embedding endpoint (``/embeddings``) when one is
  configured and reachable. Vectors are true semantic embeddings.
* **local-hash** — a deterministic feature-hashing vectoriser with signed buckets
  over unigrams, bigrams and character trigrams. It is *not* a neural embedding:
  it captures lexical overlap and near-duplicate structure, which covers
  "have I seen this before", "is this the same project" and entity-style recall.
  The memory view labels the mode so the user is never misled.

Similarity is cosine throughout, so switching modes never changes the ranking code.
"""

from __future__ import annotations

import array
import asyncio
import math
import time
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Iterable
from typing import Any

from arc.logging_setup import get_logger
from arc.util import fnv1a, normalize_for_match, tokenize

log = get_logger(__name__)


# ---------------------------------------------------------------------------
# vector <-> blob
# ---------------------------------------------------------------------------


def vector_to_blob(vector: Iterable[float]) -> bytes:
    buffer = array.array("f", [float(x) for x in vector])
    return buffer.tobytes()


def blob_to_vector(blob: bytes | memoryview | None) -> list[float]:
    if not blob:
        return []
    raw = bytes(blob)
    if len(raw) % 4 != 0:
        return []
    buffer = array.array("f")
    buffer.frombytes(raw)
    return list(buffer)


def l2_normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    if norm <= 1e-12:
        return vector
    return [x / norm for x in vector]


# ---------------------------------------------------------------------------
# backends
# ---------------------------------------------------------------------------


class EmbeddingBackend(ABC):
    """Common surface for any embedder."""

    name: str = "abstract"
    dim: int = 0

    @abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one L2-normalised vector per input, in order."""

    def health(self) -> dict[str, Any]:
        return {"backend": self.name, "dim": self.dim, "ready": self.dim > 0}

    async def aclose(self) -> None:
        return None


class HashingEmbedder(EmbeddingBackend):
    """Deterministic signed feature hashing over n-grams.

    Sublinear term weighting (``1 + log tf``) keeps long notes from dominating,
    and signed buckets cancel collisions on average instead of always inflating.
    """

    def __init__(self, dim: int = 512) -> None:
        self.dim = max(64, int(dim))
        self.name = f"local-hash-{self.dim}"

    def embed_sync(self, texts: list[str]) -> list[list[float]]:
        return [self._one(text) for text in texts]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return self.embed_sync(texts)

    def _one(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        normalized = normalize_for_match(text)
        if not normalized:
            return vector

        counts: Counter[str] = Counter()
        tokens = tokenize(text)
        for token in tokens:
            counts[token] += 1.0
        for first, second in zip(tokens, tokens[1:]):
            counts[f"{first}_{second}"] += 1.0
        # Character trigrams help with Persian morphology and typos.
        squashed = normalized.replace(" ", "_")
        for i in range(len(squashed) - 2):
            counts["#" + squashed[i : i + 3]] += 0.35

        for feature, tf in counts.items():
            hashed = fnv1a(feature)
            index = hashed % self.dim
            sign = 1.0 if (hashed >> 31) & 1 else -1.0
            vector[index] += sign * (1.0 + math.log(tf))

        return l2_normalize(vector)


class ApiEmbedder(EmbeddingBackend):
    """Embeddings from an OpenAI-compatible ``/embeddings`` endpoint."""

    def __init__(self, provider: Any, model: str, *, dim: int = 0, timeout: float = 60.0) -> None:
        self.provider = provider
        self.model = model
        self.name = f"{getattr(provider, 'id', 'provider')}:{model}"
        self.dim = dim
        self.timeout = timeout

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        import httpx

        url = self.provider.base_url.rstrip("/") + "/embeddings"
        headers = {"Content-Type": "application/json"}
        key = self.provider.resolve_api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        headers.update(getattr(self.provider, "headers", {}) or {})
        payload: dict[str, Any] = {"model": self.model, "input": texts}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            body = response.json()
        data = body.get("data") or []
        vectors = [item.get("embedding") or [] for item in sorted(data, key=lambda d: d.get("index", 0))]
        if len(vectors) != len(texts):
            raise ValueError(f"embedding endpoint returned {len(vectors)} vectors for {len(texts)} inputs")
        out: list[list[float]] = []
        for vector in vectors:
            clean = [float(x) for x in vector]
            if not clean:
                raise ValueError("embedding endpoint returned an empty vector")
            self.dim = self.dim or len(clean)
            out.append(l2_normalize(clean))
        return out


# ---------------------------------------------------------------------------
# service
# ---------------------------------------------------------------------------


class _LRU:
    def __init__(self, capacity: int = 512) -> None:
        self.capacity = capacity
        self._store: dict[str, tuple[list[float], float]] = {}

    def get(self, key: str) -> list[float] | None:
        entry = self._store.get(key)
        if entry is None:
            return None
        vector, _ = entry
        return vector

    def put(self, key: str, vector: list[float]) -> None:
        if len(self._store) >= self.capacity:
            # Drop the oldest quarter to keep the eviction cost amortised.
            ordered = sorted(self._store.items(), key=lambda kv: kv[1][1])
            for stale_key, _ in ordered[: max(1, self.capacity // 4)]:
                self._store.pop(stale_key, None)
        self._store[key] = (vector, time.time())

    def clear(self) -> None:
        self._store.clear()


class EmbeddingService:
    """Chooses the best available backend and hides the difference.

    Selection is lazy and may be re-evaluated: if a provider is configured later,
    :meth:`refresh` picks it up. Failures degrade to the local backend rather than
    breaking recall.
    """

    def __init__(
        self,
        *,
        settings: Any = None,
        backend: EmbeddingBackend | None = None,
        cache_size: int = 512,
        prefer_provider: bool = True,
    ) -> None:
        self._settings = settings
        self._cache = _LRU(cache_size)
        self._probe_lock = asyncio.Lock()
        self._fallback = HashingEmbedder(dim=getattr(getattr(settings, "memory", None), "embedding_dim", 512))
        self._backend: EmbeddingBackend | None = backend
        self._resolved = backend is not None
        self._prefer_provider = prefer_provider
        self._provider_failed_until = 0.0

    # -- backend resolution ------------------------------------------------

    @property
    def backend(self) -> EmbeddingBackend:
        if self._backend is None:
            self._backend = self._fallback
        return self._backend

    @property
    def mode(self) -> str:
        return "provider" if isinstance(self.backend, ApiEmbedder) else "local-hash"

    @property
    def dim(self) -> int:
        return self.backend.dim

    def describe(self) -> dict[str, Any]:
        backend = self.backend
        return {
            "mode": self.mode,
            "backend": backend.name,
            "dim": backend.dim,
            "provider_backends_configured": len(self._api_candidates()),
            "semantic_quality": "semantic" if self.mode == "provider" else "lexical",
            "note": (
                "Vectors come from a real embedding model."
                if self.mode == "provider"
                else "No embedding model configured; using deterministic local feature hashing "
                "(lexical/near-duplicate recall, not neural semantics)."
            ),
        }

    def _api_candidates(self) -> list[tuple[Any, str]]:
        if not self._prefer_provider or self._settings is None:
            return []
        try:
            return list(self._settings.embed_candidates())
        except Exception:  # noqa: BLE001 - settings shape is not our problem here
            return []

    async def refresh(self, *, force: bool = False) -> EmbeddingBackend:
        """Resolve the backend, probing a provider endpoint if one is configured."""
        if self._resolved and not force:
            return self.backend
        async with self._probe_lock:
            if self._resolved and not force:
                return self.backend
            self._resolved = True
            candidates = self._api_candidates()
            if not candidates:
                self._backend = self._fallback
                return self._backend
            if time.time() < self._provider_failed_until and not force:
                return self.backend
            for provider, model in candidates:
                embedder = ApiEmbedder(provider, model)
                try:
                    probe = await embedder.embed(["arc embedding probe"])
                except Exception as exc:  # noqa: BLE001
                    log.info("embedding provider %s unusable: %s", embedder.name, exc)
                    continue
                if probe and probe[0]:
                    self._backend = embedder
                    log.info("embedding backend: %s (dim=%s)", embedder.name, embedder.dim)
                    return self._backend
            self._provider_failed_until = time.time() + 120.0
            if not isinstance(self._backend, ApiEmbedder):
                self._backend = self._fallback
            return self.backend

    def select_backend(self, backend: EmbeddingBackend) -> None:
        """Force a backend (tests, or an explicit user choice)."""
        self._backend = backend
        self._resolved = True
        self._cache.clear()

    # -- embedding ---------------------------------------------------------

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        await self.refresh()
        backend = self.backend
        results: list[list[float] | None] = [None] * len(texts)
        pending: list[tuple[int, str]] = []
        for index, text in enumerate(texts):
            key = f"{backend.name}\x00{text}"
            cached = self._cache.get(key)
            if cached is not None:
                results[index] = cached
            else:
                pending.append((index, text))
        if pending:
            try:
                vectors = await backend.embed([text for _, text in pending])
            except Exception as exc:  # noqa: BLE001 - degrade, never fail recall
                log.warning("embedding backend %s failed (%s); falling back to local hashing", backend.name, exc)
                self._backend = self._fallback
                backend = self._fallback
                vectors = await backend.embed([text for _, text in pending])
            for (index, text), vector in zip(pending, vectors):
                self._cache.put(f"{backend.name}\x00{text}", vector)
                results[index] = vector
        return [vector if vector is not None else [0.0] * max(1, self.dim) for vector in results]

    async def embed_one(self, text: str) -> list[float]:
        vectors = await self.embed([text])
        return vectors[0] if vectors else []

    async def aclose(self) -> None:
        if self._backend is not None:
            await self._backend.aclose()


def cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity for already-normalised or raw vectors."""
    if not a or not b:
        return 0.0
    size = min(len(a), len(b))
    dot = 0.0
    na = 0.0
    nb = 0.0
    for i in range(size):
        dot += a[i] * b[i]
        na += a[i] * a[i]
        nb += b[i] * b[i]
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / math.sqrt(na * nb)
