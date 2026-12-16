"""Provider factory.

``kind`` decides the transport:

* ``nvidia``  → :class:`~arc.llm.providers.nvidia.NvidiaProvider` (official SDK)
* ``openai`` and every OpenAI-compatible runtime → httpx transport
* ``anthropic`` / ``google`` → the OpenAI-compatible transport, because both vendors
  publish an OpenAI-shaped endpoint. Native wire protocols are not implemented yet,
  and the doctor says so rather than pretending.
"""

from __future__ import annotations

from typing import Any

from arc.llm.providers.base import Provider
from arc.llm.providers.openai_compat import OpenAICompatibleProvider

#: Runtimes that speak the OpenAI wire format verbatim.
_OPENAI_KINDS = {
    "openai", "ollama", "vllm", "lmstudio", "llamacpp", "openrouter",
    "together", "groq", "mistral", "deepseek", "fireworks", "perplexity",
}

NATIVE_ADAPTERS_PENDING = {"anthropic", "google"}


def build_provider(config: Any, *, prefer_sdk: bool = True) -> Provider:
    """Instantiate the transport for a provider config."""
    kind = str(getattr(config, "kind", "openai")).lower()

    if kind == "nvidia":
        if prefer_sdk:
            try:
                from arc.llm.providers.nvidia import NvidiaProvider

                return NvidiaProvider(config)
            except ImportError:  # pragma: no cover - SDK is optional
                pass
        # Degrade to the httpx transport with identical semantics.
        return OpenAICompatibleProvider(config)

    if kind in _OPENAI_KINDS or kind in NATIVE_ADAPTERS_PENDING:
        return OpenAICompatibleProvider(config)

    raise ValueError(f"unsupported provider kind: {kind!r}")


__all__ = [
    "build_provider",
    "Provider",
    "OpenAICompatibleProvider",
    "NATIVE_ADAPTERS_PENDING",
]