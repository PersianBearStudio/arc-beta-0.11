"""Provider protocol.

Any model endpoint A.R.C can talk to implements this. The manager never knows or
cares whether the other side is Ollama, vLLM, OpenRouter or a stub in a test.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any

from arc.llm.types import ChatRequest, ChatResult, ProviderHealth, StreamChunk


class Provider(ABC):
    """Transport for one configured endpoint."""

    def __init__(self, config: Any) -> None:
        self.config = config
        self.id: str = getattr(config, "id", "unknown")

    # -- required ----------------------------------------------------------

    @abstractmethod
    async def chat(self, request: ChatRequest) -> ChatResult:
        """Run a non-streaming completion. Raises a :class:`ProviderError` subclass."""

    @abstractmethod
    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamChunk]:
        """Stream a completion, ending with a chunk whose ``done`` is True."""

    # -- optional (sane defaults) ------------------------------------------

    async def list_models(self) -> list[str]:
        """Model ids the endpoint advertises. Empty list means "unknown"."""
        return []

    async def embed(self, texts: list[str], model: str) -> list[list[float]]:
        raise NotImplementedError(f"{self.id} does not support embeddings")

    async def health(self) -> ProviderHealth:
        import time

        start = time.perf_counter()
        try:
            models = await self.list_models()
        except Exception as exc:  # noqa: BLE001
            return ProviderHealth(
                provider_id=self.id,
                ok=False,
                latency_ms=(time.perf_counter() - start) * 1000,
                error=str(exc),
                checked_at=time.time(),
            )
        return ProviderHealth(
            provider_id=self.id,
            ok=True,
            latency_ms=(time.perf_counter() - start) * 1000,
            models=models,
            checked_at=time.time(),
        )

    async def aclose(self) -> None:
        return None

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{type(self).__name__} id={self.id!r} base_url={getattr(self.config, 'base_url', '?')!r}>"


__all__ = ["Provider"]
