"""Model manager: routing, failover, budgets and health.

Responsibilities
----------------
* Turn a *role* (``reasoning``, ``coding``, ``vision``, ``fast``) into a concrete
  ``provider/model``, filtered by the capabilities the call actually needs.
* Walk the fallback chain on failure, retrying only what deserves a retry.
* Adapt to endpoints that reject optional parameters, instead of failing forever.
* Keep prompts inside the chosen model's context window by trimming history.
* Emit routing decisions on the event bus so the UI can show which brain answered.

The manager holds no mission state. Budgets are the kernel's business; the manager
reports usage and enforces per-request fit.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any

from arc.config import ModelConfig, ProviderConfig, Settings, get_settings
from arc.errors import (
    AllProvidersFailed,
    ContextOverflow,
    NoModelAvailable,
    ProviderAuthError,
    ProviderError,
    ProviderRateLimited,
    ProviderUnavailable,
)
from arc.events import EventBus, get_event_bus
from arc.llm.providers import build_provider
from arc.llm.providers.base import Provider
from arc.llm.providers.openai_compat import OpenAICompatibleProvider, sleep_backoff
from arc.llm.types import (
    ChatMessage,
    ChatRequest,
    ChatResult,
    ProviderHealth,
    StreamChunk,
    ToolSpec,
    Usage,
    estimate_messages_tokens,
)
from arc.logging_setup import get_logger
from arc.types import EventKind

log = get_logger(__name__)

#: A stalled provider must never freeze a turn: cap the wait and fail over instead.
CHAT_TIMEOUT_S = 120.0
STREAM_FIRST_TIMEOUT_S = 45.0
STREAM_IDLE_TIMEOUT_S = 90.0

#: Fraction of the context window we allow the prompt to occupy.
CONTEXT_SAFETY = 0.85

#: Phrases in an upstream error that indicate a parameter the endpoint rejects.
_PARAM_HINTS = {
    "temperature": ("temperature",),
    "top_p": ("top_p", "top-p"),
    "max_tokens": ("max_tokens",),
    "stop": ("stop", "stop_sequences"),
    "response_format": ("response_format", "response-format", "json_schema"),
    "tool_choice": ("tool_choice",),
    "tools": ("tools", "tool_calls", "function_calling"),
}


class ModelManager:
    """Owns providers and decides which model answers which question."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        bus: EventBus | None = None,
        providers: dict[str, Provider] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.bus = bus or get_event_bus()
        self._providers: dict[str, Provider] = dict(providers or {})
        self._health: dict[str, ProviderHealth] = {}
        self._last_used: dict[str, float] = {}
        #: Cumulative usage across every call, for per-turn accounting.
        self._usage = Usage()

    @property
    def total_usage(self) -> Usage:
        return Usage(
            prompt_tokens=self._usage.prompt_tokens,
            completion_tokens=self._usage.completion_tokens,
            total_tokens=self._usage.total_tokens,
        )

    def _record_usage(self, usage: Usage | None) -> None:
        if usage is None:
            return
        self._usage = self._usage.merge(usage)

    # ------------------------------------------------------------------
    # providers
    # ------------------------------------------------------------------

    def provider(self, provider_id: str) -> Provider:
        existing = self._providers.get(provider_id)
        if existing is not None:
            return existing
        config = self.settings.provider(provider_id)
        if config is None:
            raise NoModelAvailable(f"unknown provider: {provider_id}")
        provider = build_provider(config)
        self._providers[provider_id] = provider
        return provider

    def register_provider(self, provider: Provider) -> None:
        """Inject a provider (tests, or a dynamically added endpoint)."""
        self._providers[provider.id] = provider

    @property
    def provider_ids(self) -> list[str]:
        return [p.id for p in self.settings.providers if p.enabled]

    # ------------------------------------------------------------------
    # selection
    # ------------------------------------------------------------------

    def candidates(
        self,
        role: str = "reasoning",
        *,
        need_tools: bool = False,
        need_vision: bool = False,
        min_context: int = 0,
        required_model: str | None = None,
    ) -> list[tuple[ProviderConfig, ModelConfig, Provider]]:
        """Ordered list of usable ``(provider, model, transport)`` triples."""
        out: list[tuple[ProviderConfig, ModelConfig, Provider]] = []
        if required_model:
            resolved = self.settings.resolve_ref(required_model)
            if resolved:
                provider_config, model = resolved
                return [(provider_config, model, self.provider(provider_config.id))]
            return []

        for provider_config, model in self.settings.candidates_for(role):
            if need_vision and not model.supports_vision:
                continue
            if need_tools and not model.supports_tools:
                continue
            if min_context and model.context_window < min_context:
                continue
            try:
                transport = self.provider(provider_config.id)
            except Exception as exc:  # noqa: BLE001
                log.warning("provider %s unavailable: %s", provider_config.id, exc)
                continue
            out.append((provider_config, model, transport))
        return out

    def select(
        self,
        role: str = "reasoning",
        *,
        need_tools: bool = False,
        need_vision: bool = False,
        min_context: int = 0,
        required_model: str | None = None,
        publish: bool = True,
    ) -> tuple[ProviderConfig, ModelConfig, Provider]:
        candidates = self.candidates(
            role,
            need_tools=need_tools,
            need_vision=need_vision,
            min_context=min_context,
            required_model=required_model,
        )
        if not candidates:
            raise NoModelAvailable(
                f"no enabled model serves role={role!r} "
                f"(tools={need_tools}, vision={need_vision}, min_context={min_context})"
            )
        provider_config, model, transport = candidates[0]
        if publish:
            self.bus.publish(
                EventKind.MODEL_SELECTED,
                {
                    "role": role,
                    "provider": provider_config.id,
                    "model": model.id,
                    "fallbacks": [f"{p.id}/{m.id}" for p, m, _ in candidates[1:]],
                },
            )
        return provider_config, model, transport

    def describe_routing(self) -> dict[str, Any]:
        """What would answer each role right now, and what is behind it."""
        report: dict[str, Any] = {"roles": {}, "providers": []}
        for provider_config in self.settings.providers:
            report["providers"].append(
                {
                    "id": provider_config.id,
                    "label": provider_config.display,
                    "enabled": provider_config.enabled,
                    "kind": provider_config.kind,
                    "base_url": provider_config.base_url,
                    "models": [m.id for m in provider_config.models],
                    "has_credentials": bool(provider_config.resolve_api_key()),
                }
            )
        for role in ("reasoning", "coding", "vision", "fast"):
            need_vision = role == "vision"
            candidates = self.candidates(role, need_vision=need_vision)
            report["roles"][role] = [
                {
                    "ref": f"{p.id}/{m.id}",
                    "context_window": m.context_window,
                    "supports_tools": m.supports_tools,
                    "supports_vision": m.supports_vision,
                    "quality": m.quality,
                }
                for p, m, _ in candidates
            ]
        return report

    # ------------------------------------------------------------------
    # context fitting
    # ------------------------------------------------------------------

    @staticmethod
    def fit_messages(
        messages: Sequence[ChatMessage],
        model: ModelConfig,
        *,
        reserve_output: int = 0,
        safety: float = CONTEXT_SAFETY,
    ) -> list[ChatMessage]:
        """Trim history so the prompt fits, keeping system messages and the tail.

        Trimming is *progressively aggressive*: first drop tool chatter, then whole
        oldest exchanges. If even the irreducible prompt does not fit, that is a real
        error and is raised rather than silently truncated.
        """
        budget = int(model.context_window * safety) - (reserve_output or model.max_output_tokens)
        budget = max(1_000, budget)
        current = list(messages)
        if estimate_messages_tokens(current) <= budget:
            return current

        head = [m for m in current if m.role == "system"]
        body = [m for m in current if m.role != "system"]

        # Pass 1: drop tool results, oldest first.
        body = _drop_where(body, lambda m: m.role == "tool")
        if estimate_messages_tokens(head + body) <= budget:
            return head + body

        # Pass 2: drop oldest user/assistant turns, but keep the newest exchange.
        while len(body) > 2 and estimate_messages_tokens(head + body) > budget:
            body.pop(0)

        if estimate_messages_tokens(head + body) > budget:
            raise ContextOverflow(estimate_messages_tokens(head + body), model.context_window)
        return head + body

    # ------------------------------------------------------------------
    # chat
    # ------------------------------------------------------------------

    async def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        role: str = "reasoning",
        tools: list[ToolSpec] | None = None,
        temperature: float | None = 0.2,
        max_tokens: int | None = None,
        json_schema: dict[str, Any] | None = None,
        required_model: str | None = None,
        stop: list[str] | None = None,
        session_id: str | None = None,
        mission_id: str | None = None,
        extra: dict[str, Any] | None = None,
        reasoning_effort: str | None = None,
        top_p: float | None = None,
    ) -> ChatResult:
        """Run a completion, falling over to the next candidate on failure."""
        candidates = self.candidates(
            role,
            need_tools=bool(tools),
            need_vision=_messages_have_images(messages),
            required_model=required_model,
        )
        if not candidates:
            raise NoModelAvailable(f"no model available for role={role!r}")

        errors: list[str] = []
        attempts_total = 0
        fallbacks: list[str] = []
        for index, (provider_config, model, transport) in enumerate(candidates):
            try:
                fitted = self.fit_messages(messages, model, reserve_output=max_tokens or 0)
            except ContextOverflow as exc:
                errors.append(f"{provider_config.id}/{model.id}: {exc}")
                continue

            request = ChatRequest(
                messages=fitted,
                model=model.id,
                temperature=temperature,
                top_p=top_p,
                max_tokens=max_tokens or model.max_output_tokens,
                tools=tools,
                response_format=_json_schema_format(json_schema, model),
                stop=stop,
                extra=_effort_extra(extra, reasoning_effort, provider_config, model),
            )
            try:
                result, provider_attempts = await self._chat_with_provider(
                    transport, provider_config, model, request, role=role
                )
            except ProviderError as exc:
                attempts_total += 1
                errors.append(f"{provider_config.id}/{model.id}: {exc}")
                if index + 1 < len(candidates):
                    nxt = candidates[index + 1]
                    fallbacks.append(f"{provider_config.id}/{model.id}")
                    self.bus.publish(
                        EventKind.MODEL_FALLBACK,
                        {
                            "role": role,
                            "from": f"{provider_config.id}/{model.id}",
                            "to": f"{nxt[0].id}/{nxt[1].id}",
                            "reason": str(exc),
                        },
                        session_id=session_id,
                        mission_id=mission_id,
                    )
                continue

            # An empty body with a clean "stop" finish is not success — it is the
            # reasoning-budget trap: a model whose hidden reasoning consumes the
            # whole max_tokens allowance returns no visible text. The user would
            # see a blank reply, which is indistinguishable from the agent being
            # broken. Retry once with a bigger budget and reasoning off; if that
            # still yields nothing, fall through to the next candidate.
            if _is_empty_answer(result, tools=tools):
                attempts_total += provider_attempts
                retry = await self._retry_empty(
                    transport, provider_config, model, request, role=role
                )
                attempts_total += 1
                if retry is not None and not _is_empty_answer(retry, tools=tools):
                    result = retry
                else:
                    errors.append(f"{provider_config.id}/{model.id}: empty answer")
                    if index + 1 < len(candidates):
                        nxt = candidates[index + 1]
                        fallbacks.append(f"{provider_config.id}/{model.id}")
                        self.bus.publish(
                            EventKind.MODEL_FALLBACK,
                            {
                                "role": role,
                                "from": f"{provider_config.id}/{model.id}",
                                "to": f"{nxt[0].id}/{nxt[1].id}",
                                "reason": "empty answer",
                            },
                            session_id=session_id,
                            mission_id=mission_id,
                        )
                    continue

            attempts_total += provider_attempts
            result.attempts = attempts_total
            result.fallbacks = fallbacks
            self._record_usage(result.usage)
            self._last_used[f"{provider_config.id}/{model.id}"] = time.time()
            log.debug(
                "chat ok role=%s model=%s/%s in=%s out=%s %.0fms",
                role,
                provider_config.id,
                model.id,
                result.usage.prompt_tokens,
                result.usage.completion_tokens,
                result.latency_ms,
            )
            return result

        self.bus.publish(
            EventKind.MODEL_ERROR,
            {"role": role, "errors": errors[-4:]},
            session_id=session_id,
            mission_id=mission_id,
        )
        raise AllProvidersFailed(role, errors)

    async def _chat_with_provider(
        self,
        transport: Provider,
        provider_config: ProviderConfig,
        model: ModelConfig,
        request: ChatRequest,
        *,
        role: str,
    ) -> tuple[ChatResult, int]:
        """One provider, with retries and one adaptive-parameter retry."""
        attempts = 0
        adapted = False
        for attempt in range(provider_config.max_retries + 1):
            attempts += 1
            try:
                return await asyncio.wait_for(transport.chat(request), timeout=CHAT_TIMEOUT_S), attempts
            except TimeoutError as exc:
                raise ProviderUnavailable(
                    f"{provider_config.id}: the model did not answer within {CHAT_TIMEOUT_S:.0f}s"
                ) from exc
            except ProviderAuthError:
                raise
            except ProviderError as exc:
                if _looks_like_unsupported_param(exc) and not adapted and isinstance(
                    transport, OpenAICompatibleProvider
                ):
                    adapted = self._adapt(transport, exc)
                    if adapted:
                        continue
                if not exc.retryable or attempt >= provider_config.max_retries:
                    raise
                delay = 4.0 if isinstance(exc, ProviderRateLimited) else 0.0
                log.debug(
                    "retrying %s/%s after %s (attempt %s)",
                    provider_config.id,
                    model.id,
                    type(exc).__name__,
                    attempt + 1,
                )
                await sleep_backoff(attempt, base=max(0.6, delay))
        raise ProviderError(f"{provider_config.id}: retries exhausted")

    @staticmethod
    def _adapt(transport: OpenAICompatibleProvider, error: ProviderError) -> bool:
        """React to a rejected parameter by not sending it again."""
        message = str(error).lower()
        changed = False
        for param, hints in _PARAM_HINTS.items():
            if param in transport.unsupported_params:
                continue
            if param == "temperature" and "temperature" not in message:
                continue
            if any(hint in message for hint in hints):
                if param == "max_tokens" and "max_completion_tokens" in message:
                    transport.use_max_completion_tokens()
                    changed = True
                    continue
                transport.mark_unsupported(param)
                changed = True
        return changed

    async def _retry_empty(
        self,
        transport: Provider,
        provider_config: ProviderConfig,
        model: ModelConfig,
        request: ChatRequest,
        *,
        role: str,
    ) -> ChatResult | None:
        """Second chance for a model that answered with nothing.

        Re-raises nothing: an empty answer is a routing signal, not an error. A
        failed retry simply returns ``None`` so the caller moves to the next
        candidate instead of aborting the whole turn.
        """
        try:
            retry = await transport.chat(_retry_request(request))
        except ProviderError as exc:
            log.debug(
                "empty-answer retry failed for %s/%s: %s", provider_config.id, model.id, exc
            )
            return None
        log.debug(
            "retried empty answer on %s/%s (role=%s) -> %s chars",
            provider_config.id,
            model.id,
            role,
            len((retry.text or "").strip()),
        )
        return retry

    # ------------------------------------------------------------------
    # streaming
    # ------------------------------------------------------------------

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        role: str = "fast",
        tools: list[ToolSpec] | None = None,
        temperature: float | None = 0.3,
        max_tokens: int | None = None,
        required_model: str | None = None,
        session_id: str | None = None,
        mission_id: str | None = None,
        extra: dict[str, Any] | None = None,
        reasoning_effort: str | None = None,
    ) -> AsyncIterator[StreamChunk]:
        """Stream a completion.

        Failover is safe only until the first token has been yielded; after that the
        caller has already seen output and switching models would splice two answers
        together. So we commit to a provider as soon as it produces its first chunk.
        """
        candidates = self.candidates(
            role,
            need_tools=bool(tools),
            need_vision=_messages_have_images(messages),
            required_model=required_model,
        )
        if not candidates:
            raise NoModelAvailable(f"no model available for role={role!r}")

        errors: list[str] = []
        for provider_config, model, transport in candidates:
            try:
                fitted = self.fit_messages(messages, model, reserve_output=max_tokens or 0)
            except ContextOverflow as exc:
                errors.append(f"{provider_config.id}/{model.id}: {exc}")
                continue
            request = ChatRequest(
                messages=fitted,
                model=model.id,
                temperature=temperature,
                max_tokens=max_tokens or model.max_output_tokens,
                tools=tools,
                stream=True,
                extra=_effort_extra(extra, reasoning_effort, provider_config, model),
            )
            generator = transport.stream(request)
            try:
                first = await asyncio.wait_for(generator.__anext__(), timeout=STREAM_FIRST_TIMEOUT_S)
            except StopAsyncIteration:
                return
            except (ProviderError, TimeoutError) as exc:
                reason = (
                    str(exc)
                    if isinstance(exc, ProviderError)
                    else f"no response within {STREAM_FIRST_TIMEOUT_S:.0f}s"
                )
                errors.append(f"{provider_config.id}/{model.id}: {reason}")
                self.bus.publish(
                    EventKind.MODEL_FALLBACK,
                    {"role": role, "from": f"{provider_config.id}/{model.id}", "reason": reason},
                    session_id=session_id,
                    mission_id=mission_id,
                )
                try:
                    await generator.aclose()
                except Exception:  # noqa: BLE001
                    pass
                continue
            self.bus.publish(
                EventKind.MODEL_SELECTED,
                {"role": role, "provider": provider_config.id, "model": model.id, "stream": True},
                session_id=session_id,
                mission_id=mission_id,
            )
            self._last_used[f"{provider_config.id}/{model.id}"] = time.time()
            yield first
            saw_text = bool(first.text or first.tool_call_delta)
            finish_reason = first.finish_reason or ""
            try:
                while True:
                    try:
                        chunk = await asyncio.wait_for(
                            generator.__anext__(), timeout=STREAM_IDLE_TIMEOUT_S
                        )
                    except StopAsyncIteration:
                        break
                    except TimeoutError:
                        log.warning(
                            "stream from %s/%s stalled for %.0fs; ending it",
                            provider_config.id,
                            model.id,
                            STREAM_IDLE_TIMEOUT_S,
                        )
                        break
                    if chunk.usage is not None:
                        self._record_usage(chunk.usage)
                    if chunk.text or chunk.tool_call_delta:
                        saw_text = True
                    if chunk.finish_reason:
                        finish_reason = chunk.finish_reason
                    yield chunk
            finally:
                await generator.aclose()
            if not saw_text and finish_reason in {"stop", "end_turn", "length", ""}:
                # Reasoning consumed the whole budget: retry once with reasoning off
                # and a larger ceiling so the visible answer still arrives.
                retry_request = _retry_request(request)
                retry_request.stream = True
                retry_generator = transport.stream(retry_request)
                try:
                    async for chunk in retry_generator:
                        if chunk.usage is not None:
                            self._record_usage(chunk.usage)
                        yield chunk
                finally:
                    await retry_generator.aclose()
            return

        raise AllProvidersFailed(role, errors)

    async def stream_text(
        self,
        messages: Sequence[ChatMessage],
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        """Convenience: yield only text deltas."""
        async for chunk in self.stream(messages, **kwargs):
            if chunk.text and not chunk.done:
                yield chunk.text

    # ------------------------------------------------------------------
    # structured output
    # ------------------------------------------------------------------

    async def complete_json(
        self,
        messages: Sequence[ChatMessage],
        *,
        role: str = "reasoning",
        schema: dict[str, Any] | None = None,
        temperature: float | None = 0.1,
        required_model: str | None = None,
        max_tokens: int | None = None,
        session_id: str | None = None,
        mission_id: str | None = None,
        reasoning_effort: str | None = None,
    ) -> tuple[dict[str, Any] | None, ChatResult]:
        """Ask for JSON and return the parsed object when we can get one.

        Three escalating strategies, because "just ask for JSON" is not reliable
        across endpoints: native schema-constrained output, then plain JSON mode,
        then a text extraction pass. The raw result is always returned so the caller
        can decide what to do when nothing parsed.
        """
        from arc.llm.json_utils import extract_json_object

        last: ChatResult | None = None
        limit = max_tokens or 1_200
        budget = limit
        strategies: list[dict[str, Any] | None] = [schema] if schema else []
        # Always three attempts: schema-constrained, plain, then plain with a bigger
        # budget for answers that were cut off mid-object.
        strategies.extend([None] * (3 - len(strategies)))
        for index, attempt_schema in enumerate(strategies):
            # The first attempt lets the model think (configured effort). If that
            # yields prose instead of JSON, later attempts turn reasoning off so
            # the structured answer is not drowned by the thinking channel.
            effort = reasoning_effort
            if index > 0 and effort is None:
                effort = "none"
            result = await self.chat(
                messages,
                role=role,
                temperature=temperature,
                max_tokens=budget,
                json_schema=attempt_schema,
                required_model=required_model,
                session_id=session_id,
                mission_id=mission_id,
                reasoning_effort=effort,
            )
            last = result
            parsed = extract_json_object(result.text)
            if parsed is not None:
                return parsed, result
            # Grow the budget when the model ran out of room mid-object, or when the
            # answer looks like it was thinking out loud instead of emitting JSON.
            if result.truncated or len(result.text) >= budget * 3:
                budget = min(8_192, max(budget * 2, 1_200))
            elif index == 1:
                budget = min(8_192, budget * 2)
            log.debug(
                "structured attempt %s returned unparseable output (finish=%s, budget=%s)",
                index + 1,
                result.finish_reason,
                budget,
            )
        assert last is not None
        return None, last

    # ------------------------------------------------------------------
    # health
    # ------------------------------------------------------------------

    async def health(self, *, refresh: bool = False) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        for provider_config in self.settings.providers:
            if not provider_config.enabled:
                results.append(
                    {
                        "provider": provider_config.id,
                        "enabled": False,
                        "ok": False,
                        "note": "disabled in configuration",
                    }
                )
                continue
            cached = self._health.get(provider_config.id)
            if cached is None or refresh or time.time() - cached.checked_at > 60:
                try:
                    transport = self.provider(provider_config.id)
                    cached = await transport.health()
                except Exception as exc:  # noqa: BLE001
                    cached = ProviderHealth(
                        provider_id=provider_config.id, ok=False, error=str(exc), checked_at=time.time()
                    )
                self._health[provider_config.id] = cached
            results.append(
                {
                    "provider": provider_config.id,
                    "enabled": True,
                    "ok": cached.ok,
                    "latency_ms": round(cached.latency_ms, 1),
                    "models_available": len(cached.models),
                    "note": cached.error or "",
                    "has_credentials": bool(provider_config.resolve_api_key()),
                }
            )
        return {
            "providers": results,
            "usable_providers": sum(1 for r in results if r.get("ok")),
            "routing": self.describe_routing(),
        }

    async def list_all_models(self, *, refresh: bool = False) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for provider_config in self.settings.providers:
            if not provider_config.enabled:
                out[provider_config.id] = []
                continue
            try:
                transport = self.provider(provider_config.id)
                out[provider_config.id] = await transport.list_models()
            except Exception as exc:  # noqa: BLE001
                log.debug("list_models failed for %s: %s", provider_config.id, exc)
                out[provider_config.id] = []
        return out

    def stats(self) -> dict[str, Any]:
        return {
            "providers": self.provider_ids,
            "instantiated": list(self._providers),
            "last_used": dict(self._last_used),
            "health_cached": {
                pid: {"ok": h.ok, "latency_ms": round(h.latency_ms, 1)}
                for pid, h in self._health.items()
            },
        }

    async def aclose(self) -> None:
        for transport in self._providers.values():
            try:
                await transport.aclose()
            except Exception:  # noqa: BLE001
                pass
        self._providers.clear()


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _drop_where(messages: list[ChatMessage], predicate) -> list[ChatMessage]:
    return [message for message in messages if not predicate(message)]


def _messages_have_images(messages: Sequence[ChatMessage]) -> bool:
    return any(message.images for message in messages)


def _json_schema_format(schema: dict[str, Any] | None, model: ModelConfig) -> dict[str, Any] | None:
    if not schema:
        return None
    if not model.supports_json:
        return None
    return {
        "type": "json_schema",
        "json_schema": {"name": schema.get("title", "response"), "schema": schema, "strict": False},
    }


def _effort_extra(
    extra: dict[str, Any] | None,
    reasoning_effort: str | None,
    provider_config: ProviderConfig,
    model: ModelConfig,
) -> dict[str, Any]:
    """Attach vendor reasoning control only where it makes sense.

    Endpoints that do not model "effort" reject unknown fields, so we only send it
    to a provider whose kind supports it or to a model declared as a reasoning
    model. ``reasoning_effort`` in the request wins over the configured default.
    """
    payload = dict(extra or {})
    effort = reasoning_effort or model.reasoning_effort or provider_config.reasoning_effort
    if not effort:
        return payload
    supports = model.supports_reasoning or provider_config.kind == "nvidia"
    if not supports:
        return payload
    payload.setdefault("reasoning_effort", effort)
    return payload


def _looks_like_unsupported_param(error: ProviderError) -> bool:
    status = error.detail.get("status")
    if status not in (400, 404, 422):
        return False
    message = str(error).lower()
    return any(
        marker in message
        for marker in (
            "unsupported",
            "unrecognized",
            "unknown parameter",
            "not supported",
            "does not support",
            "invalid parameter",
            "extra fields",
            "unexpected",
        )
    ) or "max_tokens" in message


def _is_empty_answer(result: ChatResult, *, tools: list[ToolSpec] | None = None) -> bool:
    """True when a completion carries no usable content.

    A response cut off at the token limit with nothing visible is the reasoning
    budget trap too: the hidden thinking consumed the whole allowance. It is
    retried like any other empty answer (reasoning off, bigger budget). A response
    with tool calls is legitimate even when its text is empty.
    """
    if result.tool_calls:
        return False
    if (result.text or "").strip():
        return False
    return result.finish_reason in {"stop", "end_turn", "length", ""}


def _retry_request(request: ChatRequest) -> ChatRequest:
    """A copy of ``request`` that gives the visible answer room to exist.

    Reasoning tokens are billed against the same completion budget as the answer.
    A model that spends everything on hidden thinking returns nothing, so the retry
    turns reasoning off and raises the ceiling.
    """
    extra = dict(request.extra or {})
    if "reasoning_effort" in extra:
        extra["reasoning_effort"] = "none"
    budget = request.max_tokens or 1024
    return ChatRequest(
        messages=list(request.messages),
        model=request.model,
        temperature=request.temperature,
        top_p=request.top_p,
        max_tokens=min(16_384, max(budget * 3, 2_048)),
        tools=request.tools,
        response_format=request.response_format,
        stop=request.stop,
        extra=extra,
    )


__all__ = ["ModelManager", "CONTEXT_SAFETY"]
