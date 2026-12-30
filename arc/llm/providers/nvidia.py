"""NVIDIA NIM provider.

Built on the official ``openai`` Python SDK (verified against SDK 3.69 and the NIM
endpoint), because the SDK gives us correct SSE framing, retry primitives and
tool-call delta assembly for free. A.R.C still owns the policy: the SDK's own
retries are disabled so the model manager's timeout and backoff rules are the only
ones in play.

What is NVIDIA-specific here, and why:

* **Reasoning channel** — Nemotron reasoning models emit a separate reasoning
  stream. We separate it from the answer so the UI can decide whether to show it.
* **``reasoning_effort``** — ``none`` / ``low`` / ``high``. Some deployments reject
  it, so it is dropped and the call retried on a 400 that names it.
* **Incomplete answers** — ``finish_reason == "length"`` is reported, never hidden.
* **Correlation ids** — NVIDIA returns ``nvcf-reqid``; we keep it for support
  tickets without ever logging credentials.

If the SDK is missing, :func:`build_provider` falls back to the httpx transport in
``openai_compat`` with the same behaviour, so a broken install degrades rather than
breaks.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Any

from arc.errors import (
    ProviderAuthError,
    ProviderError,
    ProviderProtocolError,
    ProviderRateLimited,
    ProviderUnavailable,
)
from arc.llm.providers.base import Provider
from arc.llm.sanitize import StreamSanitizer, sanitize_text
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

#: Values NVIDIA documents for ``reasoning_effort``.
REASONING_EFFORTS = ("none", "low", "high")

#: Request fields we will drop, one at a time, if the deployment rejects them.
DROPPABLE = ("reasoning_effort", "top_p", "temperature", "max_tokens", "response_format", "tool_choice", "tools")


class NvidiaProvider(Provider):
    """Async transport for ``integrate.api.nvidia.com`` (or any NIM endpoint)."""

    def __init__(self, config: Any) -> None:
        super().__init__(config)
        self._client: Any = None
        self._client_loop: Any = None
        self._dropped: set[str] = set()
        self._max_tokens_style = "max_tokens"
        self._reqid: str | None = None
        self.last_usage: Usage | None = None

    # ------------------------------------------------------------------
    # client
    # ------------------------------------------------------------------

    def _build_client(self) -> Any:
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:  # pragma: no cover - guarded by build_provider
            raise ProviderUnavailable(
                "the openai SDK is not installed; run `pip install openai`"
            ) from exc

        key = self.config.resolve_api_key()
        if not key:
            raise ProviderAuthError(
                f"{self.id}: no API key. Store it with `arc secrets set nvidia` "
                f"or set {self.config.api_key_env or 'NVIDIA_API_KEY'} in the environment."
            )
        headers = {
            "User-Agent": "ARC/0.1 (+local desktop agent)",
            **{k: v for k, v in (getattr(self.config, "headers", None) or {}).items()},
        }
        client = AsyncOpenAI(
            api_key=key,
            base_url=self.config.base_url,
            timeout=float(getattr(self.config, "timeout_s", 300.0)),
            # We own retries: the manager applies one policy for every provider.
            max_retries=0,
            default_headers=headers,
        )
        log.info("%s: client ready for %s", self.id, self.config.base_url)
        return client

    async def _get_client(self) -> Any:
        """Return a client bound to the *current* event loop.

        An ``AsyncOpenAI`` client owns a connection pool tied to the loop that built
        it. If the loop is replaced (server reload, a CLI reusing a manager, tests
        running one loop per case) the cached client is a tombstone: requests fail
        with "Event loop is closed". Detecting the change and rebuilding is cheap
        compared with a confusing failure.
        """
        import asyncio

        loop = asyncio.get_running_loop()
        if self._client is not None and self._client_loop is not loop:
            log.debug("%s: event loop changed; rebuilding the client", self.id)
            await self._discard_client()
        if self._client is None:
            self._client = self._build_client()
            self._client_loop = loop
        return self._client

    async def _discard_client(self) -> None:
        client, self._client = self._client, None
        self._client_loop = None
        if client is not None:
            try:
                await client.close()
            except Exception:  # noqa: BLE001 - the old loop may already be gone
                pass

    async def aclose(self) -> None:
        await self._discard_client()

    # ------------------------------------------------------------------
    # request shaping
    # ------------------------------------------------------------------

    def _reasoning_effort(self, request: ChatRequest) -> str | None:
        explicit = request.extra.get("reasoning_effort")
        if explicit:
            return str(explicit).lower()
        model = None
        for candidate in self.config.models:
            if candidate.id == request.model:
                model = candidate
                break
        value = getattr(model, "reasoning_effort", None) or getattr(self.config, "reasoning_effort", None)
        return str(value).lower() if value else None

    def _payload(self, request: ChatRequest, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": request.model,
            "messages": [message.to_openai() for message in request.messages],
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.top_p is not None:
            payload["top_p"] = request.top_p
        if request.max_tokens is not None:
            payload[self._max_tokens_style] = request.max_tokens
        if request.tools:
            payload["tools"] = [tool.to_openai() for tool in request.tools]
            payload["tool_choice"] = request.tool_choice or "auto"
        if request.response_format:
            payload["response_format"] = request.response_format

        effort = self._reasoning_effort(request)
        if effort and effort in REASONING_EFFORTS:
            payload["reasoning_effort"] = effort
        elif effort:
            log.warning("%s: ignoring unsupported reasoning_effort=%r", self.id, effort)

        # The OpenAI SDK takes extra body fields through its `extra_body` kwarg;
        # passing them as top-level kwargs raises TypeError.
        extra_body: dict[str, Any] = {}
        model_config = next((m for m in self.config.models if m.id == request.model), None)
        extra_body.update(getattr(model_config, "extra_body", None) or {})
        extra_body.update(getattr(self.config, "extra_body", None) or {})
        extra_body.update(request.extra.get("body") or {})
        # reasoning_effort="none" must also switch off the model's enable_thinking
        # flag, otherwise the JSON fallback attempts keep thinking and answer in prose.
        if effort == "none" and "chat_template_kwargs" in extra_body:
            kwargs = dict(extra_body.get("chat_template_kwargs") or {})
            kwargs["enable_thinking"] = False
            extra_body["chat_template_kwargs"] = kwargs
        if extra_body:
            payload["extra_body"] = extra_body
        for field in self._dropped:
            payload.pop(field, None)
        if stream:
            payload["stream"] = True
            payload["stream_options"] = {"include_usage": True}
        return payload

    # ------------------------------------------------------------------
    # error mapping
    # ------------------------------------------------------------------

    def _map_error(self, exc: Exception) -> ProviderError:
        import openai

        from arc.security.redaction import redact_text

        status = getattr(exc, "status_code", None)
        message = redact_text(str(exc))
        detail = {"provider": self.id, "status": status, "reqid": self._reqid}
        if isinstance(exc, openai.AuthenticationError):
            return ProviderAuthError(
                f"{self.id}: authentication failed — check the NVIDIA API key ({status})", detail=detail
            )
        if isinstance(exc, openai.PermissionDeniedError):
            return ProviderAuthError(
                f"{self.id}: the key is not permitted to use this model ({status})", detail=detail
            )
        if isinstance(exc, openai.NotFoundError):
            return ProviderUnavailable(
                f"{self.id}: model or route not found ({status}) {message[:200]}", detail=detail
            )
        if isinstance(exc, openai.RateLimitError):
            return ProviderRateLimited(f"{self.id}: rate limited {message[:200]}", detail=detail)
        if isinstance(exc, (openai.APITimeoutError, openai.APIConnectionError)):
            return ProviderUnavailable(f"{self.id}: cannot reach the endpoint: {message[:200]}", detail=detail)
        if isinstance(exc, openai.BadRequestError):
            return ProviderError(f"{self.id}: request rejected ({status}) {message[:300]}", detail=detail)
        if isinstance(exc, openai.APIStatusError):
            retryable = (status or 0) >= 500 or status in (408, 409, 425)
            cls = ProviderUnavailable if retryable else ProviderError
            return cls(f"{self.id}: upstream error ({status}) {message[:200]}", detail=detail)
        return ProviderUnavailable(f"{self.id}: transport error: {message[:200]}", detail=detail)

    def _adapt(self, error: ProviderError) -> bool:
        """Drop a field the deployment rejects, so one bad knob cannot block us."""
        message = str(error).lower()
        if "reasoning_effort" in message or "reasoning effort" in message:
            if "reasoning_effort" not in self._dropped:
                self._dropped.add("reasoning_effort")
                log.info("%s: deployment rejects reasoning_effort; dropping it", self.id)
                return True
        if "max_completion_tokens" in message and self._max_tokens_style == "max_tokens":
            self._max_tokens_style = "max_completion_tokens"
            return True
        for field in DROPPABLE:
            if field in self._dropped:
                continue
            if field.replace("_", " ") in message and ("unsupported" in message or "unknown" in message):
                self._dropped.add(field)
                log.info("%s: dropping rejected field %r", self.id, field)
                return True
        return False

    def _capture_reqid(self, response: Any) -> None:
        try:
            headers = getattr(response, "headers", None) or {}
            self._reqid = headers.get("nvcf-reqid") or headers.get("NVCF-REQID")
        except Exception:  # noqa: BLE001
            self._reqid = None

    # ------------------------------------------------------------------
    # chat
    # ------------------------------------------------------------------

    async def chat(self, request: ChatRequest) -> ChatResult:
        client = await self._get_client()
        payload = self._payload(request, stream=False)
        started = time.perf_counter()
        attempts = 0
        while True:
            attempts += 1
            try:
                completion = await client.chat.completions.create(**payload)
                break
            except Exception as exc:  # noqa: BLE001
                mapped = self._map_error(exc)
                if attempts < 2 and self._adapt(mapped):
                    payload = self._payload(request, stream=False)
                    continue
                raise mapped from exc

        choice = (completion.choices or [None])[0]
        if choice is None:
            raise ProviderProtocolError(f"{self.id}: response contained no choices")
        message = choice.message
        calls: list[ToolCallRequest] = []
        for call in (getattr(message, "tool_calls", None) or []):
            function = getattr(call, "function", None)
            raw = getattr(function, "arguments", "") or ""
            calls.append(
                ToolCallRequest(
                    id=getattr(call, "id", "") or "",
                    name=getattr(function, "name", "") or "",
                    arguments=parse_arguments(raw),
                    raw_arguments=raw if isinstance(raw, str) else "",
                )
            )

        usage = _usage_from(completion.usage)
        self.last_usage = usage
        return ChatResult(
            text=sanitize_text(message.content or ""),
            reasoning=sanitize_text(_reasoning_from(message)),
            tool_calls=calls,
            usage=usage,
            model=getattr(completion, "model", None) or request.model,
            provider=self.id,
            finish_reason=getattr(choice, "finish_reason", "") or "",
            latency_ms=(time.perf_counter() - started) * 1000,
            attempts=attempts,
            raw={"id": getattr(completion, "id", None), "reqid": self._reqid},
        )

    # ------------------------------------------------------------------
    # streaming
    # ------------------------------------------------------------------

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamChunk]:
        client = await self._get_client()
        payload = self._payload(request, stream=True)
        started = time.perf_counter()
        try:
            response = await client.chat.completions.create(**payload)
        except Exception as exc:  # noqa: BLE001
            mapped = self._map_error(exc)
            if self._adapt(mapped):
                async for chunk in self.stream(request):
                    yield chunk
                return
            raise mapped from exc

        slots: dict[int, dict[str, str]] = {}
        usage: Usage | None = None
        finish = ""
        model = request.model
        cleaner = StreamSanitizer()
        try:
            async for event in response:
                if getattr(event, "usage", None):
                    usage = _usage_from(event.usage)
                    self.last_usage = usage
                model = getattr(event, "model", None) or model
                choices = getattr(event, "choices", None) or []
                if not choices:
                    if usage is not None:
                        yield StreamChunk(usage=usage, model=model, provider=self.id)
                    continue
                choice = choices[0]
                delta = getattr(choice, "delta", None)
                if getattr(choice, "finish_reason", None):
                    finish = choice.finish_reason
                if delta is None:
                    continue
                for fragment in (getattr(delta, "tool_calls", None) or []):
                    index = int(getattr(fragment, "index", 0) or 0)
                    slot = slots.setdefault(index, {"id": "", "name": "", "arguments": ""})
                    if getattr(fragment, "id", None):
                        slot["id"] = fragment.id
                    function = getattr(fragment, "function", None)
                    if function is not None:
                        if getattr(function, "name", None):
                            slot["name"] = function.name
                        if getattr(function, "arguments", None):
                            slot["arguments"] += function.arguments
                text = getattr(delta, "content", None) or ""
                reasoning = _reasoning_from(delta)
                clean = cleaner.feed(text) if text else ""
                if clean or reasoning:
                    yield StreamChunk(text=clean, reasoning=reasoning, model=model, provider=self.id)
        finally:
            tail = cleaner.flush()
            if tail:
                yield StreamChunk(text=tail, model=model, provider=self.id)
            try:
                await response.close()
            except Exception:  # noqa: BLE001
                pass

        for index in sorted(slots):
            slot = slots[index]
            if not slot["name"]:
                continue
            yield StreamChunk(
                tool_call_delta=ToolCallRequest(
                    id=slot["id"] or f"call_{index}",
                    name=slot["name"],
                    arguments=parse_arguments(slot["arguments"]),
                    raw_arguments=slot["arguments"],
                ),
                model=model,
                provider=self.id,
            )
        yield StreamChunk(done=True, usage=usage, finish_reason=finish, model=model, provider=self.id)
        log.debug("%s: stream finished in %.0fms (finish=%s)", self.id, (time.perf_counter() - started) * 1000, finish)

    # ------------------------------------------------------------------
    # introspection
    # ------------------------------------------------------------------

    async def list_models(self) -> list[str]:
        client = await self._get_client()
        try:
            page = await client.models.list()
        except Exception as exc:  # noqa: BLE001
            raise self._map_error(exc) from exc
        return [str(item.id) for item in (page.data or []) if getattr(item, "id", None)]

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

    @property
    def dropped_fields(self) -> set[str]:
        return set(self._dropped)

    @property
    def last_request_id(self) -> str | None:
        return self._reqid


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _usage_from(payload: Any) -> Usage:
    if payload is None:
        return Usage()
    prompt = int(getattr(payload, "prompt_tokens", 0) or 0)
    completion = int(getattr(payload, "completion_tokens", 0) or 0)
    total = int(getattr(payload, "total_tokens", 0) or (prompt + completion))
    return Usage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)


def _reasoning_from(obj: Any) -> str:
    """Pull the reasoning channel out of a message or delta.

    NVIDIA NIM (like several reasoning deployments) exposes ``reasoning_content``;
    some SDK versions park it in ``model_extra`` instead of a declared field.
    """
    if obj is None:
        return ""
    for attribute in ("reasoning_content", "reasoning", "thinking"):
        value = getattr(obj, attribute, None)
        if isinstance(value, str) and value:
            return value
    extra = getattr(obj, "model_extra", None) or {}
    if isinstance(extra, dict):
        for key in ("reasoning_content", "reasoning", "thinking"):
            value = extra.get(key)
            if isinstance(value, str) and value:
                return value
    return ""


__all__ = ["NvidiaProvider", "REASONING_EFFORTS", "DROPPABLE"]