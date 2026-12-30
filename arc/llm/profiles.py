"""Model profiles: one click instead of six routing lists.

A.R.C addresses models as ``provider/model`` and resolves them per role. Asking a
user to edit TOML to say "what is your brain" is how this project ended up routing
to models that did not exist. A profile is a *named intent* — balanced, fast,
maximum intelligence, coding, vision — that maps onto whole routing tables.

Two hard rules, learned from the live NVIDIA account:

* A profile is only offered when every model it names is actually configured.
  Half-installed profiles are how you get "all providers failed".
* Changing a profile writes ``config/arc.local.toml``, never the committed config,
  so a local choice cannot be mistaken for a project default.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from arc.config import CONFIG_DIR, LOCAL_CONFIG_FILE, Settings

#: Roles a user may edit by hand. `embedding` is deliberately excluded: swapping
#: the embedding model silently invalidates every stored vector.
ROLES: tuple[str, ...] = ("reasoning", "coding", "fast", "vision")

#: Reasoning-effort levels offered in the UI, cheapest first.
EFFORTS: tuple[str, ...] = ("none", "low", "high")


@dataclass(frozen=True, slots=True)
class ModelProfile:
    """A named routing strategy."""

    id: str
    label_en: str
    label_fa: str
    summary_en: str
    summary_fa: str
    routing: dict[str, list[str]]
    #: Reasoning effort applied with this profile. "none" keeps answers from being
    #: starved of output tokens, which is what produced empty replies before.
    reasoning_effort: str = "none"
    #: Profiles that need sight are ranked first in the picker.
    needs_vision: bool = False
    icon: str = "brain"


@dataclass(slots=True)
class ProfileResult:
    ok: bool
    profile: str
    routing: dict[str, list[str]] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    error: str = ""
    path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "profile": self.profile,
            "routing": self.routing,
            "missing": self.missing,
            "error": self.error,
            "path": self.path,
        }


#: NVIDIA model short names, kept in one place so a profile never misspells a model.
VL = "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b"
ULTRA = "nvidia/nvidia/nemotron-3-ultra-550b-a55b"
LIGHTNING = "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b"
OMNI = "nvidia/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
LAGUNA = "nvidia/poolside/laguna-xs-2.1"
QWEN4 = "nvidia/qwen/qwen4-35b-a3b"


PROFILES: tuple[ModelProfile, ...] = (
    ModelProfile(
        id="balanced",
        label_en="Balanced",
        label_fa="متعادل",
        summary_en="Ultra thinks out loud and answers in about a second; Super VL reads the screen and backs it up.",
        summary_fa="اولترا در حدود یک ثانیه جواب می‌دهد و فکر کردنش را زنده نشان می‌دهد؛ سوپر VL صفحه را می‌بیند و پشتیبان آن است.",
        routing={
            "reasoning": [ULTRA, VL],
            "coding": [ULTRA, VL],
            "fast": [ULTRA, LIGHTNING],
            "vision": [VL],
        },
        needs_vision=True,
        icon="balance",
    ),
    ModelProfile(
        id="smart",
        label_en="Maximum intelligence",
        label_fa="حداکثر هوش",
        summary_en="Super VL leads: deepest reasoning and direct sight. Slower.",
        summary_fa="سوپر VL اول است: عمیق‌ترین استدلال و دیدن مستقیم صفحه. کندتر.",
        routing={
            "reasoning": [VL, ULTRA],
            "coding": [VL, ULTRA],
            "fast": [ULTRA, LIGHTNING],
            "vision": [VL],
        },
        needs_vision=True,
        icon="brain",
    ),
    ModelProfile(
        id="fast",
        label_en="Fast and cheap",
        label_fa="سریع و سبک",
        summary_en="Small model leads. Best for quick questions and reflex steps.",
        summary_fa="مدل کوچک اول. مناسب پرسش‌های سریع و گام‌های ساده.",
        routing={
            "reasoning": [LIGHTNING, ULTRA],
            "coding": [LIGHTNING, ULTRA],
            "fast": [LIGHTNING],
            "vision": [VL],
        },
        icon="bolt",
    ),
    ModelProfile(
        id="coding",
        label_en="Coding",
        label_fa="کدنویسی",
        summary_en="Ultra leads coding with Super VL behind it.",
        summary_fa="اولترا کدنویسی را رهبری می‌کند و سوپر VL پشت آن است.",
        routing={
            "reasoning": [ULTRA, VL],
            "coding": [ULTRA, VL],
            "fast": [LIGHTNING, ULTRA],
            "vision": [VL],
        },
        icon="code",
    ),
    ModelProfile(
        id="private",
        label_en="Private (no vision)",
        label_fa="خصوصی (بدون بینایی)",
        summary_en="Never sends a screenshot. Screen reading is unavailable.",
        summary_fa="هرگز تصویر صفحه را نمی‌فرستد. خواندن صفحه غیرفعال است.",
        routing={
            "reasoning": [ULTRA, LIGHTNING],
            "coding": [ULTRA, LIGHTNING],
            "fast": [LIGHTNING],
            "vision": [],
        },
        icon="shield",
    ),
)


def profile_by_id(profile_id: str) -> ModelProfile | None:
    for profile in PROFILES:
        if profile.id == profile_id:
            return profile
    return None


def configured_refs(settings: Settings) -> set[str]:
    """Every ``provider/model`` the current settings can actually resolve."""
    out: set[str] = set()
    for provider in settings.providers:
        if not provider.enabled:
            continue
        for model in provider.models:
            if model.enabled:
                out.add(f"{provider.id}/{model.id}")
    return out


def describe(settings: Settings, active: dict[str, list[str]] | None = None) -> list[dict[str, Any]]:
    """Every profile, with what it would use and whether it is usable right now."""
    have = configured_refs(settings)
    current = active if active is not None else settings.routing
    rows: list[dict[str, Any]] = []
    for profile in PROFILES:
        used = sorted({ref for refs in profile.routing.values() for ref in refs})
        missing = [ref for ref in used if ref not in have]
        rows.append(
            {
                "id": profile.id,
                "label": {"en": profile.label_en, "fa": profile.label_fa},
                "summary": {"en": profile.summary_en, "fa": profile.summary_fa},
                "icon": profile.icon,
                "needs_vision": profile.needs_vision,
                "reasoning_effort": profile.reasoning_effort,
                "routing": profile.routing,
                "models": used,
                "missing": missing,
                "available": not missing,
                "active": all(current.get(role, []) == refs for role, refs in profile.routing.items()),
            }
        )
    return rows


def _toml_list(refs: list[str]) -> str:
    return "[" + ", ".join(f'"{ref}"' for ref in refs) + "]"


def apply(settings: Settings, profile_id: str) -> ProfileResult:
    """Switch the live routing to a profile and persist it locally."""
    profile = profile_by_id(profile_id)
    if profile is None:
        return ProfileResult(ok=False, profile=profile_id, error="unknown profile")

    have = configured_refs(settings)
    missing = sorted({ref for refs in profile.routing.values() for ref in refs if ref not in have})
    if missing:
        return ProfileResult(
            ok=False,
            profile=profile_id,
            missing=missing,
            error="models are not configured for this account",
        )
    if not profile.routing.get("vision") and profile.needs_vision:
        return ProfileResult(ok=False, profile=profile_id, error="profile claims vision but names none")

    routing = {role: list(refs) for role, refs in profile.routing.items()}
    return _commit(settings, routing, profile_id, effort=profile.reasoning_effort)


def set_role(settings: Settings, role: str, models: list[str]) -> ProfileResult:
    """Replace one role's ordered chain, leaving the other roles untouched."""
    if role not in ROLES:
        return ProfileResult(ok=False, profile="custom", error=f"unknown role: {role}")

    have = configured_refs(settings)
    unknown = [ref for ref in models if ref not in have]
    if unknown:
        return ProfileResult(
            ok=False,
            profile="custom",
            missing=unknown,
            error="some models are not configured",
        )
    if role == "vision":
        blind = [ref for ref in models if not _supports_vision(settings, ref)]
        if blind:
            return ProfileResult(
                ok=False,
                profile="custom",
                missing=blind,
                error="these models cannot see images",
            )

    routing = {key: list(refs) for key, refs in settings.routing.items()}
    routing[role] = list(models)
    return _commit(settings, routing, "custom")


def set_effort(settings: Settings, effort: str) -> ProfileResult:
    """Apply a reasoning-effort level to every configured model."""
    if effort not in EFFORTS:
        return ProfileResult(ok=False, profile="custom", error=f"unknown effort: {effort}")

    for provider in settings.providers:
        provider.reasoning_effort = effort
        for model in provider.models:
            if model.supports_reasoning:
                model.reasoning_effort = effort

    routing = {key: list(refs) for key, refs in settings.routing.items()}
    try:
        path = _write_local(routing, effort=effort)
    except OSError as exc:
        return ProfileResult(ok=False, profile="custom", error=f"could not save: {exc}")
    return ProfileResult(ok=True, profile="custom", routing=routing, path=str(path))


def _supports_vision(settings: Settings, ref: str) -> bool:
    provider_id, _, model_id = ref.partition("/")
    provider = settings.provider(provider_id)
    if provider is None:
        return False
    model = provider.model_by_id(model_id)
    return bool(model and model.supports_vision)


def _commit(
    settings: Settings,
    routing: dict[str, list[str]],
    profile_id: str,
    *,
    effort: str | None = None,
) -> ProfileResult:
    """Apply routing live, then persist. Live first: the running process must
    answer with the new brain immediately, even if saving fails."""
    # Build the new table first. Mutating `settings.routing` and then deleting from
    # it while iterating is what crashed every role edit with
    # "dictionary changed size during iteration".
    clean = {role: list(routing.get(role, [])) for role in ROLES}
    settings.routing = clean
    try:
        path = _write_local(clean, effort=effort)
    except OSError as exc:
        return ProfileResult(
            ok=False, profile=profile_id, routing=settings.routing, error=f"could not save: {exc}"
        )
    return ProfileResult(ok=True, profile=profile_id, routing=settings.routing, path=str(path))


def _write_local(routing: dict[str, list[str]], *, effort: str | None = None) -> Path:
    """Merge this choice into ``config/arc.local.toml``, preserving other keys."""
    existing = ""
    if LOCAL_CONFIG_FILE.exists():
        try:
            existing = LOCAL_CONFIG_FILE.read_text(encoding="utf-8-sig")
        except OSError:
            existing = ""

    # Drop any previous [routing] table, keeping everything else the user wrote.
    kept: list[str] = []
    skipping = False
    for line in existing.splitlines():
        stripped = line.strip()
        # Our own marker line, in whatever encoding an earlier write used. Without
        # this, every save appended another header and the file grew mojibake.
        if "A.R.C model picker" in stripped:
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            skipping = stripped == "[routing]"
        if not skipping:
            kept.append(line)

    lines = [line for line in kept if line.strip()]
    if lines:
        lines.append("")
    lines.append("# Written by the A.R.C model picker. Safe to edit, safe to delete.")
    lines.append("[routing]")
    for role in ("reasoning", "coding", "fast", "vision"):
        lines.append(f"{role} = {_toml_list(routing.get(role, []))}")
    lines.append("")

    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines)
    # Windows writes a BOM with "utf-8"; the loader reads utf-8-sig so both work,
    # but a BOM-free file is friendlier to `git diff`.
    LOCAL_CONFIG_FILE.write_text(text, encoding="utf-8", newline="\n")
    _ = sys  # keep import meaningful for future logging hooks
    return LOCAL_CONFIG_FILE


__all__ = [
    "ModelProfile",
    "PROFILES",
    "ProfileResult",
    "EFFORTS",
    "ROLES",
    "apply",
    "configured_refs",
    "describe",
    "profile_by_id",
    "set_effort",
    "set_role",
]
