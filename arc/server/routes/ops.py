"""Models, tools, security, approvals and projects."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from arc.core.kernel import Kernel
from arc.llm import profiles as model_profiles
from arc.llm.types import ChatMessage
from arc.security.policy import summarize_call
from arc.server.deps import get_kernel
from arc.tools.base import ToolContext

router = APIRouter(tags=["ops"])


# ---------------------------------------------------------------------------
# models
# ---------------------------------------------------------------------------


@router.get("/models")
async def list_models(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    settings = kernel.settings
    providers = []
    for provider in settings.providers:
        providers.append(
            {
                "id": provider.id,
                "label": provider.display,
                "kind": provider.kind,
                "base_url": provider.base_url,
                "enabled": provider.enabled,
                "has_credentials": bool(provider.resolve_api_key()),
                "models": [
                    {
                        "id": model.id,
                        "label": model.display,
                        "roles": model.roles,
                        "context_window": model.context_window,
                        "supports_tools": model.supports_tools,
                        "supports_vision": model.supports_vision,
                        "quality": model.quality,
                        "cost_in": model.cost_in,
                        "cost_out": model.cost_out,
                        "enabled": model.enabled,
                    }
                    for model in provider.models
                ],
            }
        )
    return {"providers": providers, "routing": settings.routing}


@router.get("/models/routing")
async def routing(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    return kernel.llm.describe_routing()


@router.post("/models/health")
async def health(refresh: bool = True, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    return await kernel.llm.health(refresh=refresh)


@router.get("/models/available")
async def available(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    return {"models": await kernel.llm.list_all_models()}


# ---------------------------------------------------------------------------
# model profiles — one click instead of editing routing by hand
# ---------------------------------------------------------------------------


@router.get("/models/profiles")
async def list_profiles(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    """Every named profile, whether it is usable, and which one is active."""
    rows = model_profiles.describe(kernel.settings)
    active = next((row["id"] for row in rows if row["active"]), None)
    return {"profiles": rows, "active": active}


class ProfileSwitch(BaseModel):
    id: str = Field(min_length=1, max_length=64)


@router.post("/models/profiles")
async def switch_profile(payload: ProfileSwitch, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    """Apply a profile live and persist the choice to config/arc.local.toml."""
    result = model_profiles.apply(kernel.settings, payload.id)
    if not result.ok:
        raise HTTPException(400, result.to_dict())
    return result.to_dict()


@router.get("/models/catalog")
async def model_catalog(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    """Everything the UI needs to build per-role pickers in one request."""
    settings = kernel.settings
    models: list[dict[str, Any]] = []
    for provider in settings.providers:
        if not provider.enabled:
            continue
        for model in provider.models:
            if not model.enabled or "embedding" in model.roles:
                continue
            models.append(
                {
                    "ref": f"{provider.id}/{model.id}",
                    "id": model.id,
                    "label": model.display,
                    "provider": provider.id,
                    "quality": model.quality,
                    "context_window": model.context_window,
                    "supports_vision": model.supports_vision,
                    "supports_tools": model.supports_tools,
                    "roles": model.roles,
                    "reasoning_effort": model.reasoning_effort,
                }
            )
    return {
        "models": models,
        "roles": {role: list(refs) for role, refs in settings.routing.items()},
        "role_names": ["reasoning", "coding", "fast", "vision"],
        "efforts": list(model_profiles.EFFORTS),
        "default_effort": settings.providers[0].reasoning_effort
        if settings.providers
        else "none",
    }


class RoleUpdate(BaseModel):
    """One role's ordered model list."""

    role: str = Field(min_length=1, max_length=32)
    models: list[str] = Field(default_factory=list)


@router.post("/models/roles")
async def update_role(payload: RoleUpdate, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    """Set the ordered chain for a single role, validated against real models."""
    result = model_profiles.set_role(kernel.settings, payload.role, payload.models)
    if not result.ok:
        raise HTTPException(400, result.to_dict())
    return result.to_dict()


class EffortUpdate(BaseModel):
    effort: str = Field(min_length=1, max_length=16)


@router.post("/models/effort")
async def update_effort(payload: EffortUpdate, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    """Set how hard every model thinks before answering.

    This is the setting that decides whether answers arrive at all: with a high
    effort and a small output budget the entire response is spent on hidden
    reasoning and the visible message comes back empty.
    """
    result = model_profiles.set_effort(kernel.settings, payload.effort)
    if not result.ok:
        raise HTTPException(400, result.to_dict())
    return result.to_dict()


# ---------------------------------------------------------------------------
# live model benchmark — what actually answers, not what is configured
# ---------------------------------------------------------------------------


class BenchmarkRequest(BaseModel):
    #: Explicit ``provider/model`` refs; empty means "every configured model".
    models: list[str] = Field(default_factory=list)
    timeout_s: float = Field(default=30.0, ge=5.0, le=120.0)


async def _probe_model(kernel: Kernel, ref: str, timeout_s: float) -> dict[str, Any]:
    """One tiny request. Proves reachability, speed and basic competence."""
    started = time.perf_counter()
    try:
        result = await asyncio.wait_for(
            kernel.llm.chat(
                [
                    ChatMessage.user("Reply with exactly one word: ready")
                ],
                role="reasoning",
                required_model=ref,
                max_tokens=32,
                temperature=0.0,
                reasoning_effort="none",
            ),
            timeout=timeout_s,
        )
    except TimeoutError:
        return {
            "ref": ref,
            "ok": False,
            "latency_ms": round(timeout_s * 1000),
            "error": "timed out",
        }
    except Exception as exc:  # noqa: BLE001 - a probe must never 500 the endpoint
        return {
            "ref": ref,
            "ok": False,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "error": str(exc)[:200],
        }

    text = (result.text or "").strip()
    elapsed = round((time.perf_counter() - started) * 1000)
    return {
        "ref": ref,
        "ok": bool(text),
        "latency_ms": elapsed,
        "sample": text[:80],
        # An empty body with a "stop" finish is the reasoning-budget trap; naming
        # it separately is what turns "the model is dumb" into a fixable setting.
        "empty_answer": not text,
        "model": result.model,
        "usage": {
            "in": getattr(result.usage, "prompt_tokens", 0) if result.usage else 0,
            "out": getattr(result.usage, "completion_tokens", 0) if result.usage else 0,
        },
    }


@router.post("/models/benchmark")
async def benchmark(payload: BenchmarkRequest, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    """Probe models in parallel and report which ones genuinely respond."""
    settings = kernel.settings
    if payload.models:
        refs = payload.models
    else:
        refs = [
            f"{provider.id}/{model.id}"
            for provider in settings.providers
            if provider.enabled
            for model in provider.models
            if model.enabled
        ]
    results = await asyncio.gather(
        *(_probe_model(kernel, ref, payload.timeout_s) for ref in refs)
    )
    rows = sorted(results, key=lambda row: (not row["ok"], row.get("latency_ms", 0)))
    return {
        "checked_at": time.time(),
        "total": len(rows),
        "working": sum(1 for row in rows if row["ok"]),
        "results": rows,
    }


# ---------------------------------------------------------------------------
# tools
# ---------------------------------------------------------------------------


@router.get("/tools")
async def list_tools(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    return {
        "tools": kernel.registry.inventory(),
        "stats": kernel.registry.stats(),
        "policy": {
            "approval_threshold": kernel.policy.security.approval_threshold.value,
            "pending_approvals": len(kernel.approvals.pending()),
        },
    }


class ToolRun(BaseModel):
    args: dict[str, Any] = Field(default_factory=dict)
    dry_run: bool = False


@router.post("/tools/{name}/run")
async def run_tool(
    name: str, payload: ToolRun, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    tool = kernel.registry.get(name)
    if tool is None:
        raise HTTPException(404, f"unknown tool: {name}")
    ctx = ToolContext(
        settings=kernel.settings,
        policy=kernel.policy,
        bus=kernel.bus,
        memory=kernel.memory,
        approvals=kernel.approvals,
        llm=kernel.llm,
        scheduler=kernel.scheduler,
        cwd=kernel.settings.data_dir,
        artifacts_dir=kernel.settings.artifacts_dir,
    )
    result = await kernel.registry.invoke(name, payload.args, ctx=ctx, dry_run=payload.dry_run)
    return result.to_dict()


@router.get("/tools/history")
async def tool_history(
    limit: int = 100,
    tool: str | None = None,
    mission_id: str | None = None,
    only_failures: bool = False,
    kernel: Kernel = Depends(get_kernel),
) -> dict[str, Any]:
    records = kernel.memory.store.tool_history(
        limit=max(1, min(limit, 500)), tool=tool, mission_id=mission_id, only_failures=only_failures
    )
    return {"calls": [record.to_dict() for record in records]}


# ---------------------------------------------------------------------------
# security
# ---------------------------------------------------------------------------


@router.get("/security/policy")
async def policy(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    return kernel.policy.audit()


@router.get("/security/approvals")
async def approvals(
    status: str | None = "pending", limit: int = 50, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    pending = [
        {**request.to_dict(), "summary": summarize_call(request.tool, request.args)}
        for request in kernel.approvals.pending()
    ]
    history = kernel.memory.store.list_approvals(limit=max(1, min(limit, 200)), status=status)
    return {
        "pending": pending,
        "history": [record.to_dict() for record in history],
    }


class ApprovalDecision(BaseModel):
    granted: bool
    reason: str = ""
    by: str = "user"


@router.post("/security/approvals/{approval_id}")
async def decide_approval(
    approval_id: str, payload: ApprovalDecision, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    decision = await kernel.approvals.decide(
        approval_id, payload.granted, reason=payload.reason, by=payload.by
    )
    return decision.to_dict()


@router.get("/security/audit")
async def audit_log(
    limit: int = 100, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    records = kernel.memory.store.tool_history(limit=max(1, min(limit, 500)))
    return {"calls": [record.to_dict() for record in records]}


# ---------------------------------------------------------------------------
# projects
# ---------------------------------------------------------------------------


class ProjectCreate(BaseModel):
    path: str
    name: str = ""
    description: str = ""


@router.get("/projects")
async def list_projects(kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    projects = kernel.memory.store.list_projects()
    return {"projects": [project.to_dict() for project in projects]}


@router.post("/projects")
async def create_project(
    payload: ProjectCreate, kernel: Kernel = Depends(get_kernel)
) -> dict[str, Any]:
    from pathlib import Path

    path = Path(payload.path).expanduser()
    if not path.is_dir():
        raise HTTPException(400, f"path is not a directory: {path}")
    decision = kernel.policy.check_path(path, capability="fs.read")
    if not decision.allowed:
        raise HTTPException(403, decision.reason)
    project = kernel.memory.store.upsert_project(
        path, name=payload.name, description=payload.description
    )
    return project.to_dict()


@router.delete("/projects/{project_id}")
async def delete_project(project_id: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    kernel.memory.store.delete_project(project_id)
    return {"deleted": True, "project_id": project_id}


@router.post("/projects/{project_id}/detect")
async def detect_project(project_id: str, kernel: Kernel = Depends(get_kernel)) -> dict[str, Any]:
    project = kernel.memory.store.get_project(project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    ctx = ToolContext(
        settings=kernel.settings,
        policy=kernel.policy,
        bus=kernel.bus,
        memory=kernel.memory,
        approvals=kernel.approvals,
        llm=kernel.llm,
        scheduler=kernel.scheduler,
        cwd=kernel.settings.data_dir,
    )
    result = await kernel.registry.invoke("project_detect", {"path": project.path}, ctx=ctx)
    if not result.ok:
        raise HTTPException(400, result.error or "detection failed")
    refreshed = kernel.memory.store.get_project(project_id)
    return {"result": result.data, "project": refreshed.to_dict() if refreshed else None}
