"""OpenAI-compatible chat transport.

This single implementation covers the overwhelming majority of real endpoints:
Ollama, LM Studio, llama.cpp, vLLM, text-generation-webui, OpenRouter, Together,
Groq, DeepSeek, Mistral, Fireworks, Anyscale, Azure-OpenAI-style gateways and
OpenAI itself.

Error classification matters more than it looks: a 429 must be retried with
backoff, a 401 must fail over immediately, and a 400 caused by an unsupported
parameter must be retried *without* that parameter rather than retried verbatim.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from arc.errors import (
    ProviderAuthError,
    ProviderError,
    ProviderProtocolError,
    ProviderRateLimited,
    ProviderUnavailable,
)
from arc.llm.providers.base import Provider
from arc.llm.types import (
    ChatRequest,
    ChatResult,
    ProviderHealth,
    StreamChunk,
    ToolCallRequest,
    Usage,
    parse_arguments,
)
from arc.logging_setup import get_logger

log = get_logger(__name__)

#: Status codes that are worth retrying.
RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 522, 524}

#: Optional parameters some OpenAI-compatible servers reject outright.
OPTIONAL_PARAMS = ("temperature", "top_p", "max_tokens", "stop", "response_format", "tool_choice")


class OpenAICompatibleProvider(Provider):
    def __init__(self, config: Any) -> None:
        super().__init__(config)
        self._client: httpx.AsyncClient | None = None
        self._unsupported: set[str] = set()
        self._max_tokens_style = "max_tokens"

    # -- transport ---------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        key = self.config.resolve_api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if getattr(self.config, "organization", None):
            headers["OpenAI-Organization"] = self.config.organization
        headers.update(getattr(self.config, "headers", {}) or {})
        return headers

    def _url(self, path: str) -> str:
        return self.config.base_url.rstrip("/") + path

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    connect=15.0,
                    read=float(getattr(self.config, "timeout_s", 180.0)),
                    write=30.0,
                    pool=15.0,
                ),
                headers=self._headers(),
                follow_redirects=True,
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    # -- request shaping ---------------------------------------------------

    def _payload(self, request: ChatRequest) -> dict[str, Any]:
        payload = request.to_payload()
        for param in self._unsupported:
            payload.pop(param, None)
        if self._max_tokens_style == "max_completion_tokens" and "max_tokens" in payload:
            payload["max_completion_tokens"] = payload.pop("max_tokens")
        return payload

    def _classify(self, response: httpx.Response, body_text: str) -> ProviderError:
        status = response.status_code
        detail = _extract_error(body_text)
        if status in (401, 403):
            return ProviderAuthError(
                f"{self.id}: authentication failed ({status}) {detail}",
                detail={"status": status, "provider": self.id},
            )
        if status == 404:
            return ProviderUnavailable(
                f"{self.id}: endpoint not found ({status}) {detail}",
                detail={"status": status, "provider": self.id},
            )
        if status == 429:
            return ProviderRateLimited(
                f"{self.id}: rate limited {detail}",
                detail={"status": status, "provider": self.id, "retry_after": response.headers.get("retry-after")},
            )
        if status in RETRYABLE_STATUS:
            return ProviderUnavailable(
                f"{self.id}: upstream error ({status}) {detail}",
                detail={"status": status, "provider": self.id},
            )
        return ProviderError(
            f"{self.id}: request rejected ({status}) {detail}",
            detail={"status": status, "provider": self.id},
        )

    async def _post(self, payload: dict[str, Any], *, stream: bool = False) -> httpx.Response:
        client = await self._get_client()
        try:
            request = client.build_request("POST", self._url("/chat/completions"), json=payload)
            response = await client.send(request, stream=stream)
        except httpx.TimeoutException as exc:
            raise ProviderUnavailable(f"{self.id}: timed out calling chat/completions: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(f"{self.id}: connection failed: {exc}") from exc
        if response.status_code >= 400:
            try:
                body = (await response.aread()).decode("utf-8", "replace")
            finally:
                await response.aclose()
            raise self._classify(response, body)
        return response

    # -- chat --------------------------------------------------------------

    async def chat(self, request: ChatRequest) -> ChatResult:
        payload = self._payload(request)
        payload.pop("stream", None)
        payload.pop("stream_options", None)
        started = time.perf_counter()
        response = await self._post(payload)
        try:
            raw = response.json()
        except json.JSONDecodeError as exc:
            text = (await response.aread()).decode("utf-8", "replace")
            raise ProviderProtocolError(
                f"{self.id}: response was not JSON: {text[:300]}"
            ) from exc
        finally:
            await response.aclose()

        if not isinstance(raw, dict) or not raw.get("choices"):
            raise ProviderProtocolError(f"{self.id}: response had no choices: {str(raw)[:300]}")

        choice = raw["choices"][0]
        message = choice.get("message") or {}
        calls = [
            ToolCallRequest.from_openai(item) for item in (message.get("tool_calls") or [])
        ]
        return ChatResult(
            text=message.get("content") or "",
            reasoning=_reasoning_text(message),
            tool_calls=calls,
            usage=_usage(raw.get("usage")),
            model=raw.get("model") or request.model,
            provider=self.id,
            finish_reason=choice.get("finish_reason") or "",
            latency_ms=(time.perf_counter() - started) * 1000,
            raw=raw,
        )

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamChunk]:
        payload = self._payload(request)
        payload["stream"] = True
        response = await self._post(payload, stream=True)
        accumulator = _ToolCallAccumulator()
        usage: Usage | None = None
        finish = ""
        model = request.model
        try:
            async for line in response.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data:
                    continue
                if data == "[DONE]":
                    break
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue
                model = event.get("model") or model
                if event.get("usage"):
                    usage = _usage(event["usage"])
                choices = event.get("choices") or []
                if not choices:
                    if usage is not None:
                        yield StreamChunk(usage=usage, model=model, provider=self.id)
                    continue
                choice = choices[0]
                delta = choice.get("delta") or {}
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
                for fragment in delta.get("tool_calls") or []:
                    accumulator.feed(fragment)
                reasoning = _reasoning_text(delta)
                text = delta.get("content") or ""
                if text or reasoning:
                    yield StreamChunk(
                        text=text, reasoning=reasoning, model=model, provider=self.id
                    )
        finally:
            await response.aclose()

        for call in accumulator.result():
            yield StreamChunk(tool_call_delta=call, model=model, provider=self.id)
        yield StreamChunk(done=True, usage=usage, finish_reason=finish, model=model, provider=self.id)

    # -- introspection -----------------------------------------------------

    async def list_models(self) -> list[str]:
        client = await self._get_client()
        try:
            response = await client.get(self._url("/models"))
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(f"{self.id}: cannot list models: {exc}") from exc
        if response.status_code >= 400:
            body = response.text
            await response.aclose()
            raise self._classify(response, body)
        try:
            body = response.json()
        finally:
            await response.aclose()
        data = body.get("data") if isinstance(body, dict) else None
        if isinstance(data, list):
            return [str(item.get("id")) for item in data if isinstance(item, dict) and item.get("id")]
        if isinstance(body, dict) and isinstance(body.get("models"), list):
            return [str(item.get("name") or item.get("id")) for item in body["models"] if isinstance(item, dict)]
        return []

    async def embed(self, texts: list[str], model: str) -> list[list[float]]:
        client = await self._get_client()
        try:
            response = await client.post(self._url("/embeddings"), json={"model": model, "input": texts})
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(f"{self.id}: embedding call failed: {exc}") from exc
        if response.status_code >= 400:
            body = response.text
            await response.aclose()
            raise self._classify(response, body)
        try:
            body = response.json()
        finally:
            await response.aclose()
        data = body.get("data") or []
        return [list(item.get("embedding") or []) for item in sorted(data, key=lambda d: d.get("index", 0))]

    async def health(self) -> ProviderHealth:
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

    # -- adaptation --------------------------------------------------------

    def mark_unsupported(self, param: str) -> None:
        """Record a parameter this endpoint rejects, so it is not sent again."""
        if param in OPTIONAL_PARAMS:
            self._unsupported.add(param)
            log.info("%s: will stop sending '%s'", self.id, param)

    def use_max_completion_tokens(self) -> None:
        """Switch to the reasoning-model parameter spelling and retry."""
        self._max_tokens_style = "max_completion_tokens"

    @property
    def unsupported_params(self) -> set[str]:
        return set(self._unsupported)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


class _ToolCallAccumulator:
    """Tool calls arrive as fragments across SSE events; stitch them together."""

    def __init__(self) -> None:
        self._slots: dict[int, dict[str, Any]] = {}

    def feed(self, fragment: dict[str, Any]) -> None:
        index = int(fragment.get("index") or 0)
        slot = self._slots.setdefault(
            index, {"id": "", "name": "", "arguments": "", "type": "function"}
        )
        if fragment.get("id"):
            slot["id"] = fragment["id"]
        function = fragment.get("function") or {}
        if function.get("name"):
            slot["name"] = function["name"]
        if function.get("arguments"):
            slot["arguments"] += function["arguments"]

    def result(self) -> list[ToolCallRequest]:
        calls: list[ToolCallRequest] = []
        for index in sorted(self._slots):
            slot = self._slots[index]
            if not slot["name"]:
                continue
            calls.append(
                ToolCallRequest(
                    id=slot["id"] or f"call_{index}",
                    name=slot["name"],
                    arguments=parse_arguments(slot["arguments"]),
                    raw_arguments=slot["arguments"],
                )
            )
        return calls


def _extract_error(body: str) -> str:
    try:
        parsed = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return (body or "")[:300]
    if isinstance(parsed, dict):
        error = parsed.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error)[:300]
        if error:
            return str(error)[:300]
        if parsed.get("message"):
            return str(parsed["message"])[:300]
    return (body or "")[:300]


def _usage(payload: Any) -> Usage:
    if not isinstance(payload, dict):
        return Usage()
    prompt = int(payload.get("prompt_tokens") or 0)
    completion = int(payload.get("completion_tokens") or 0)
    total = int(payload.get("total_tokens") or (prompt + completion))
    return Usage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)


def _reasoning_text(payload: dict[str, Any]) -> str:
    """Extract a chain-of-thought field whatever the vendor named it."""
    for key in ("reasoning_content", "reasoning", "thinking"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    details = payload.get("reasoning_details")
    if isinstance(details, list):
        return "".join(str(item.get("text") or "") for item in details if isinstance(item, dict))
    return ""


def jittered_backoff(attempt: int, *, base: float = 0.6, cap: float = 12.0) -> float:
    """Exponential backoff with full jitter, so parallel missions do not synchronise."""
    return min(cap, base * (2**attempt)) * (0.5 + random.random() / 2)


async def sleep_backoff(attempt: int, *, base: float = 0.6, cap: float = 12.0) -> None:
    await asyncio.sleep(jittered_backoff(attempt, base=base, cap=cap))


__all__ = ["OpenAICompatibleProvider", "jittered_backoff", "sleep_backoff"]
