"""Provider control: live status, probes, and secure credential entry.

Two rules this module enforces:

1. **A secret goes one way.** ``PUT /secrets/{name}`` accepts a value and never
   returns it. No endpoint can read a key back, so a compromised UI cannot exfiltrate
   one it did not already have.
2. **Probing costs money.** ``POST /providers/{id}/probe`` performs a real request
   against the provider, which may consume tokens. It is explicit, never automatic.
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from arc.core.kernel import Kernel
from arc.llm.providers.nvidia import REASONING_EFFORTS
from arc.secrets import get_secret_store
from arc.server.deps import get_kernel

router = APIRouter(tags=["providers"])


# ---------------------------------------------------------------------------
# secrets (write-only)
# ---------------------------------------------------------------------------


class SecretValue(BaseModel):
    value: str = Field(min_length=8, max_length=4096)
    target: str = Field(default="vault", pattern="^(vault|dotenv|env)$")


def _credential_source(config: Any, store: Any) -> str:
    """Where a provider's key comes from: env, dpapi, dotenv, config, built-in or none."""
    source = store.source_of(config.api_key_env) if config.api_key_env else "config"
    if source in ("none", "config") and not config.api_key.strip() and config.resolve_api_key():
        return "built-in"
    return source


@router.get("/secrets")
async def list_secrets() -> dict[str, Any]:
    """Names, presence and provenance. Never values."""
    return get_secret_store().describe()


@router.put("/secrets/{name}")
async def set_secret(name: str, payload: SecretValue) -> dict[str, Any]:
    store = get_secret_store()
    try:
        where = store.set(name, payload.value, target=payload.target)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "name": name,
        "stored": True,
        "target": where,
        "length": len(payload.value),
        "note": "the value is never returned by this API",
    }


@router.delete("/secrets/{name}")
async def delete_secret(name: str) -> dict[str, Any]:
    removed = get_secret_store().delete(name)
    return {"name": name, "removed": removed}


@router.post("/secrets/{name}/check")
async def check_secret(name: str) -> dict[str, Any]:
    store = get_secret_store()
    return {
        "name": name,
        "present": bool(store.get(name)),
        "source": store.source_of(name),
    }


# ---------------------------------------------------------------------------
# providers
# ---------------------------------------------------------------------------


@router.get("/providers")
async def list_providers(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    store = get_secret_store()
    rows: list[dict[str, Any]] = []
    for config in kernel.settings.providers:
        rows.append(
            {
                "id": config.id,
                "label": config.display,
                "kind": config.kind,
                "base_url": config.base_url,
                "enabled": config.enabled,
                "models": [
                    {
                        "id": model.id,
                        "label": model.display,
                        "roles": model.roles,
                        "supports_vision": model.supports_vision,
                        "supports_tools": model.supports_tools,
                        "supports_reasoning": model.supports_reasoning,
                        "reasoning_effort": model.reasoning_effort,
                        "context_window": model.context_window,
                        "max_output_tokens": model.max_output_tokens,
                    }
                    for model in config.models
                ],
                "reasoning_effort": config.reasoning_effort,
                "has_credentials": bool(config.resolve_api_key()),
                "credential_source": _credential_source(config, store),
                "credential_variable": config.api_key_env,
            }
        )
    return {"providers": rows, "routing": kernel.settings.routing}


@router.get("/providers/{provider_id}")
async def provider_detail(provider_id: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    config = kernel.settings.provider(provider_id)
    if config is None:
        raise HTTPException(404, f"unknown provider: {provider_id}")
    store = get_secret_store()
    roles = {
        role: [ref for ref in refs if ref.startswith(f"{provider_id}/")]
        for role, refs in kernel.settings.routing.items()
    }
    detail: dict[str, Any] = {
        "id": config.id,
        "label": config.display,
        "kind": config.kind,
        "base_url": config.base_url,
        "enabled": config.enabled,
        "timeout_s": config.timeout_s,
        "max_retries": config.max_retries,
        "reasoning_effort": config.reasoning_effort,
        "models": [
            {
                "id": model.id,
                "label": model.display,
                "roles": model.roles,
                "supports_vision": model.supports_vision,
                "supports_tools": model.supports_tools,
                "supports_reasoning": model.supports_reasoning,
                "reasoning_effort": model.reasoning_effort,
                "context_window": model.context_window,
                "max_output_tokens": model.max_output_tokens,
                "enabled": model.enabled,
            }
            for model in config.models
        ],
        "has_credentials": bool(config.resolve_api_key()),
        "credential_source": _credential_source(config, store),
        "credential_variable": config.api_key_env,
        "roles": {role: refs for role, refs in roles.items() if refs},
        "reasoning_efforts_supported": list(REASONING_EFFORTS) if config.kind == "nvidia" else [],
    }
    cached = kernel.llm._health.get(provider_id)  # noqa: SLF001 - read-only status
    if cached is not None:
        detail["last_health"] = {
            "ok": cached.ok,
            "latency_ms": round(cached.latency_ms, 1),
            "models": len(cached.models),
            "error": cached.error,
            "checked_at": cached.checked_at,
        }
    return detail


class ProbeRequest(BaseModel):
    model: str | None = None
    chat: bool = False
    prompt: str = "Reply with the single word: ready"
    timeout_s: float = Field(default=60.0, ge=5, le=300)


@router.post("/providers/{provider_id}/probe")
async def probe_provider(
    provider_id: str, payload: ProbeRequest, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    config = kernel.settings.provider(provider_id)
    if config is None:
        raise HTTPException(404, f"unknown provider: {provider_id}")
    if not config.enabled:
        raise HTTPException(409, "provider is disabled in configuration")

    started = time.perf_counter()
    try:
        transport = kernel.llm.provider(provider_id)
        health = await transport.health()
    except Exception as exc:  # noqa: BLE001
        return {
            "provider": provider_id,
            "ok": False,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "error": str(exc)[:400],
        }

    result: dict[str, Any] = {
        "provider": provider_id,
        "ok": health.ok,
        "latency_ms": round(health.latency_ms, 1),
        "models": len(health.models),
        "error": health.error,
        "chat": None,
    }
    if payload.chat and health.ok:
        from arc.llm.types import ChatMessage

        model_id = payload.model or (config.models[0].id if config.models else "")
        if not model_id:
            raise HTTPException(409, "provider has no models")
        try:
            completion = await kernel.llm.chat(
                [ChatMessage.user(payload.prompt)],
                required_model=f"{provider_id}/{model_id}",
                role="fast",
                temperature=1.0,
                max_tokens=256,
                session_id=None,
            )
            result["chat"] = {
                "model": completion.model,
                "text": completion.text[:500],
                "reasoning_chars": len(completion.reasoning),
                "finish_reason": completion.finish_reason,
                "usage": {
                    "prompt_tokens": completion.usage.prompt_tokens,
                    "completion_tokens": completion.usage.completion_tokens,
                    "total_tokens": completion.usage.total_tokens,
                },
                "latency_ms": round(completion.latency_ms, 1),
                "attempts": completion.attempts,
            }
        except Exception as exc:  # noqa: BLE001
            result["chat"] = {"error": str(exc)[:400]}

    # Cache so the UI's status chip reflects the probe immediately.
    kernel.llm._health[provider_id] = health  # noqa: SLF001
    return result


class ProviderSettings(BaseModel):
    reasoning_effort: str | None = None
    model: str | None = None
    enabled: bool | None = None


@router.patch("/providers/{provider_id}")
async def patch_provider(
    provider_id: str, payload: ProviderSettings, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    """Runtime-only changes (they revert on restart; edit config for permanence)."""
    config = kernel.settings.provider(provider_id)
    if config is None:
        raise HTTPException(404, f"unknown provider: {provider_id}")
    changed: list[str] = []
    if payload.reasoning_effort is not None:
        effort = payload.reasoning_effort.lower()
        if config.kind == "nvidia" and effort not in REASONING_EFFORTS:
            raise HTTPException(400, f"reasoning_effort must be one of {list(REASONING_EFFORTS)}")
        config.reasoning_effort = effort
        for model in config.models:
            if payload.model and model.id != payload.model:
                continue
            model.reasoning_effort = effort
        changed.append("reasoning_effort")
    if payload.enabled is not None:
        config.enabled = payload.enabled
        changed.append("enabled")
    return {
        "provider": provider_id,
        "changed": changed,
        "reasoning_effort": config.reasoning_effort,
        "persisted": False,
        "note": "runtime change; edit config/arc.local.toml to make it permanent",
    }