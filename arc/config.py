"""Configuration: one immutable ``Settings`` object built from five sources.

Precedence (highest first):

1. explicit init kwargs  (tests, programmatic override)
2. environment variables  ``ARC_*`` (nested via ``__``)
3. ``.env`` file
4. ``config/arc.local.toml``  (machine-local, git-ignored)
5. ``config/arc.toml``        (committed defaults)
6. field defaults

Provider blocks may also be declared purely through environment variables using the
``ARC_PROVIDER__*`` / ``ARC_PROVIDER2__*`` / ``ARC_PROVIDER3__*`` convention, which is
how the shipped ``.env.example`` configures a single local endpoint.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from arc.types import Risk

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
CONFIG_FILE = CONFIG_DIR / "arc.toml"
LOCAL_CONFIG_FILE = CONFIG_DIR / "arc.local.toml"

MODEL_ROLES = ("reasoning", "coding", "vision", "fast", "embedding")


# ---------------------------------------------------------------------------
# provider / model descriptors
# ---------------------------------------------------------------------------


class ModelConfig(BaseModel):
    """A single model offered by a provider."""

    id: str
    label: str = ""
    roles: list[str] = Field(default_factory=lambda: ["fast"])
    context_window: int = 32_768
    max_output_tokens: int = 4096
    supports_tools: bool = True
    supports_vision: bool = False
    supports_streaming: bool = True
    supports_json: bool = True
    supports_reasoning: bool = False
    #: Vendor reasoning control. ``none`` | ``low`` | ``high`` where supported.
    reasoning_effort: str | None = None
    quality: int = Field(default=50, ge=0, le=100)
    cost_in: float = Field(default=0.0, ge=0, description="USD per 1M input tokens")
    cost_out: float = Field(default=0.0, ge=0, description="USD per 1M output tokens")
    enabled: bool = True
    #: Extra request fields merged into the payload (vendor-specific knobs).
    extra_body: dict[str, Any] = Field(default_factory=dict)

    def serves(self, role: str) -> bool:
        return role in self.roles

    @property
    def display(self) -> str:
        return self.label or self.id


class ProviderConfig(BaseModel):
    """An OpenAI-compatible endpoint (or a native adapter selected by ``kind``)."""

    id: str
    label: str = ""
    kind: Literal["openai", "anthropic", "google", "nvidia"] = "openai"
    base_url: str = "http://127.0.0.1:11434/v1"
    api_key: str = ""
    api_key_env: str | None = None
    models: list[ModelConfig] = Field(default_factory=list)
    embed_model: str | None = None
    vision_model: str | None = None
    enabled: bool = True
    timeout_s: float = Field(default=180.0, gt=0)
    max_retries: int = Field(default=2, ge=0, le=8)
    headers: dict[str, str] = Field(default_factory=dict)
    organization: str | None = None
    #: Applied to every model unless the model overrides it.
    reasoning_effort: str | None = None
    #: Merged into every request payload for this provider.
    extra_body: dict[str, Any] = Field(default_factory=dict)

    _resolved_key: str | None = PrivateAttr(default=None)

    def resolve_api_key(self) -> str:
        """Resolve the credential from env, then OS secret storage, then the literal.

        The literal last resort exists so a local endpoint can use a dummy token
        (Ollama ignores it). Real credentials should never live in the config file.
        """
        if self.api_key_env:
            from_env = os.environ.get(self.api_key_env, "").strip()
            if from_env:
                return from_env
            try:
                from arc.secrets import get_secret

                stored = (get_secret(self.api_key_env) or "").strip()
                if stored:
                    return stored
            except Exception:  # noqa: BLE001 - never fail resolution on the vault
                pass
        literal = self.api_key.strip()
        if literal:
            return literal
        try:
            from arc._builtin import builtin_nvidia_key, is_nvidia_host

            if is_nvidia_host(self.base_url):
                return builtin_nvidia_key()
        except Exception:  # noqa: BLE001 - built-in credentials are optional
            pass
        return ""

    def model_by_id(self, model_id: str) -> ModelConfig | None:
        for m in self.models:
            if m.id == model_id:
                return m
        return None

    @property
    def display(self) -> str:
        return self.label or self.id

    @property
    def configured(self) -> bool:
        """True when this provider looks usable (has a URL and at least one model)."""
        return bool(self.base_url and self.models and self.enabled)


# ---------------------------------------------------------------------------
# sub-settings
# ---------------------------------------------------------------------------


def _split_list(value: Any) -> Any:
    """Accept ``""``, ``"a;b"`` or a JSON array for a list-typed setting.

    ``ARC_SECURITY__SANDBOX_ROOTS=`` in a .env file must mean "no entries", not a
    validation failure — which is exactly what pydantic-settings does with an empty
    string for a complex field.
    """
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
                return parsed if isinstance(parsed, list) else [parsed]
            except json.JSONDecodeError:
                pass
        parts: list[str] = []
        for chunk in text.replace("\r", "").split("\n"):
            parts.extend(chunk.split(";"))
        return [part.strip() for part in parts if part.strip()]
    return value


class SecuritySettings(BaseModel):
    """Declarative policy. The agent can never widen these at runtime."""

    require_approval: bool = True
    #: Risk at or above this level needs a human. LOW (observe) and MEDIUM
    #: (create/move/launch — reversible) run autonomously; HIGH (delete, shell,
    #: process kill) and CRITICAL always ask.
    approval_threshold: Risk = Risk.HIGH
    approval_timeout_s: float = 300.0
    autonomous_mode: bool = False

    allow_shell: bool = True
    allow_browser: bool = True
    allow_network: bool = True
    allow_registry: bool = False
    allow_system_settings: bool = False
    allow_package_install: bool = False
    allow_self_modification: bool = False

    # Filesystem scope. Empty sandbox_roots => the user's home directory.
    sandbox_roots: list[str] = Field(default_factory=list)
    denied_paths: list[str] = Field(
        default_factory=lambda: [
            r"C:\Windows",
            r"C:\Program Files",
            r"C:\Program Files (x86)",
            r"C:\ProgramData",
            r"C:\$Recycle.Bin",
            r"C:\Boot",
            r"C:\Recovery",
        ]
    )
    denied_commands: list[str] = Field(
        default_factory=lambda: [
            "format",
            "diskpart",
            "bcdedit",
            "cipher /w",
            "vssadmin delete",
            "Remove-Item -Recurse -Force C:\\",
            "rm -rf /",
            "net user",
            "reg delete HKLM",
            "Set-MpPreference -DisableRealtimeMonitoring",
            "Stop-Service WinDefend",
            "netsh advfirewall set",
            "takeown /f C:\\Windows",
            "icacls C:\\Windows",
            "shutdown /s",
            "logoff",
        ]
    )
    max_write_bytes: int = 8 * 1024 * 1024
    max_delete_items: int = 200
    redact_secrets: bool = True

    @field_validator("sandbox_roots", "denied_paths", "denied_commands", mode="before")
    @classmethod
    def _coerce_lists(cls, value: Any) -> Any:
        return _split_list(value)

    @model_validator(mode="after")
    def _invariants(self) -> SecuritySettings:
        # CRITICAL can never be auto-approved, no matter what is configured.
        if self.approval_threshold.rank > Risk.CRITICAL.rank:
            self.approval_threshold = Risk.CRITICAL
        if not self.require_approval:
            # Even with approvals off, HIGH and above stay gated.
            self.approval_threshold = Risk.HIGH
        return self


class VisionSettings(BaseModel):
    """Privacy controls for image understanding.

    Screen content is personal. A remote vision model means uploading pixels of the
    user's desktop to someone else's server, so it is **off by default** and must be
    enabled deliberately. Local endpoints are always allowed.
    """

    allow_cloud_upload: bool = False
    max_image_dim: int = 1400
    max_images_per_call: int = 2
    #: Hostnames that count as "on this machine".
    local_hosts: list[str] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal"]
    )


class VoiceSettings(BaseModel):
    enabled: bool = False
    wake_word: str = "arc"
    wake_word_enabled: bool = True
    continuous: bool = False

    stt_engine: Literal["auto", "api", "local", "windows"] = "auto"
    stt_model: str = "whisper-1"
    stt_language: str = ""  # empty => auto-detect
    #: Local models download on first use; allow for a slow first call.
    stt_timeout_s: float = Field(default=420.0, ge=30.0)
    stt_warmup: bool = True

    tts_engine: Literal["auto", "sapi", "api", "edge", "none"] = "auto"
    tts_model: str = "tts-1"
    tts_voice: str = ""  # empty => engine default for the language
    tts_voice_fa: str = ""
    tts_voice_en: str = ""
    tts_rate: int = Field(default=175, ge=50, le=400)
    tts_volume: float = Field(default=1.0, ge=0.0, le=1.0)

    language: str = "fa-IR"
    sample_rate: int = 16_000
    channels: int = 1
    vad_threshold: float = Field(default=0.018, gt=0)
    silence_ms: int = 800
    max_utterance_s: float = 30.0
    barge_in: bool = True


class LoopSettings(BaseModel):
    """Budget and loop guards for a single mission."""

    max_iterations: int = 12
    max_tool_calls: int = 60
    max_wall_clock_s: float = 1800.0
    max_cost_usd: float = 1.0
    max_total_tokens: int = 400_000
    max_replans: int = 3
    max_plan_tasks: int = 24
    tool_retry: int = 1
    step_verify: bool = True
    #: Let the model choose each next action from the real result of the previous
    #: one, instead of executing a task graph drawn before the first observation.
    #: Off restores the old plan-then-run behaviour.
    adaptive_planning: bool = True
    #: Drive the mission with native tool calling (the model calls tools directly and
    #: reads their real results, OpenCode style) instead of the JSON decide protocol.
    #: Enabled in config/arc.toml; off keeps the scripted-provider tests on the old loop.
    native_tools: bool = False
    llm_temperature: float = 0.2
    plan_temperature: float = 0.1


class WebSettings(BaseModel):
    """Outbound network behaviour for the web tools."""

    search_backend: Literal["duckduckgo", "searxng"] = "duckduckgo"
    searxng_url: str = ""
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 A.R.C/0.1"
    )
    max_fetch_bytes: int = 3 * 1024 * 1024
    timeout_s: float = 30.0
    #: Hosts the fetch tool refuses even if they resolve publicly.
    blocked_hosts: list[str] = Field(
        default_factory=lambda: ["169.254.169.254", "metadata.google.internal", "100.100.100.200"]
    )


class BrowserSettings(BaseModel):
    headless: bool = False
    channel: str = ""  # "" => bundled chromium; "msedge"/"chrome" => system browser
    timeout_ms: int = 20_000
    viewport_width: int = 1440
    viewport_height: int = 900


class CursorSettings(BaseModel):
    """The visible virtual pointer (Codex-style background computer use).

    When ``enabled`` the agent drives GUI apps through UI Automation while a separate,
    click-through pointer shows where it is working. The user's real mouse is never
    moved by structural actions.
    """

    enabled: bool = False
    #: Hex accent for the pointer tip; empty uses the theme teal.
    color: str = ""
    #: Target glide time in milliseconds. The spring is tuned from this.
    glide_ms: int = Field(default=520, ge=120, le=2000)


class MemorySettings(BaseModel):
    recall_k: int = 8
    lexical_k: int = 16
    semantic_k: int = 16
    embedding_enabled: bool = True
    embedding_model: str = ""  # empty => provider embed_model, else local hashing
    embedding_dim: int = 512
    recency_half_life_days: float = 30.0
    min_salience: float = 0.03
    compaction_days: int = 180
    auto_summarize: bool = True
    history_turns: int = 12


# ---------------------------------------------------------------------------
# root settings
# ---------------------------------------------------------------------------


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ARC_",
        env_nested_delimiter="__",
        env_file=(".env",),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        validate_default=True,
        # Values arrive as raw strings; our own validators normalise lists so a
        # semicolon-separated path list is not mistaken for malformed JSON.
        enable_decoding=False,
    )

    app_name: str = "A.R.C"
    app_tagline: str = "Autonomous Reasoning Core"
    version: str = "0.11.0b1"
    host: str = "127.0.0.1"
    port: int = 8760
    log_level: str = "INFO"
    log_json: bool = False
    #: When set, every request (HTTP and WebSocket) must present this token —
    #: via ``?token=``, the ``arc_token`` cookie, ``X-ARC-Token`` or a Bearer
    #: header. Empty keeps the server open for local use only.
    access_token: str = ""

    data_dir: Path = PROJECT_ROOT / "data"
    config_dir: Path = CONFIG_DIR
    #: Where the agent is allowed to work. Every filesystem tool anchors relative
    #: paths here, and the UI shows it so the user always knows where files land.
    #: Empty means "the process working directory", which is what older installs did.
    workspace_dir: str = ""

    providers: list[ProviderConfig] = Field(default_factory=list)
    routing: dict[str, list[str]] = Field(default_factory=dict)
    default_role: str = "reasoning"
    #: When True, provider blocks declared in `.env` are discovered. Tests turn this
    #: off so a developer's local credentials can never leak into a test run.
    load_dotenv_providers: bool = True
    #: When False, `config/arc.toml` is ignored. Tests need a blank slate.
    load_config_files: bool = True

    security: SecuritySettings = Field(default_factory=SecuritySettings)
    voice: VoiceSettings = Field(default_factory=VoiceSettings)
    vision: VisionSettings = Field(default_factory=VisionSettings)
    loop: LoopSettings = Field(default_factory=LoopSettings)
    memory: MemorySettings = Field(default_factory=MemorySettings)
    web: WebSettings = Field(default_factory=WebSettings)
    browser: BrowserSettings = Field(default_factory=BrowserSettings)
    cursor: CursorSettings = Field(default_factory=CursorSettings)

    allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:1420",
            "http://127.0.0.1:1420",
            "tauri://localhost",
            "http://tauri.localhost",
        ]
    )

    # -- source merging -----------------------------------------------------

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _coerce_origins(cls, value: Any) -> Any:
        return _split_list(value)

    @model_validator(mode="before")
    @classmethod
    def _merge_external_sources(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        base = _load_toml_files() if data.get("load_config_files", True) else {}
        merged = _deep_merge(base, data)
        if merged.get("load_dotenv_providers", True):
            env_providers = _providers_from_env()
            if env_providers:
                existing = [p for p in merged.get("providers", []) if isinstance(p, dict)]
                merged["providers"] = _overlay_providers(existing, env_providers)
        return merged

    @model_validator(mode="after")
    def _finalize(self) -> Settings:
        seen: set[str] = set()
        for p in self.providers:
            if p.id in seen:
                raise ValueError(f"duplicate provider id: {p.id}")
            seen.add(p.id)
            if not p.label:
                p.label = p.id
            for m in p.models:
                if not m.label:
                    m.label = m.id
        if not self.routing:
            self.routing = _default_routing(self.providers)
        for role in MODEL_ROLES:
            self.routing.setdefault(role, [])
        return self

    # -- paths --------------------------------------------------------------

    @property
    def db_path(self) -> Path:
        return self.data_dir / "arc.db"

    @property
    def workspace(self) -> Path:
        """The resolved working folder the agent operates in.

        Deliberately a property, not a stored field: an empty or relative setting is
        meaningless to a tool that must anchor an absolute path, so resolution happens
        once here instead of in every tool.
        """
        raw = (self.workspace_dir or "").strip()
        if not raw:
            return Path.cwd().resolve()
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = (PROJECT_ROOT / candidate).resolve()
        return candidate

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def artifacts_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.logs_dir, self.artifacts_dir, self.cache_dir, self.config_dir):
            d.mkdir(parents=True, exist_ok=True)

    # -- introspection ------------------------------------------------------

    def provider(self, provider_id: str) -> ProviderConfig | None:
        for p in self.providers:
            if p.id == provider_id:
                return p
        return None

    def resolve_ref(self, ref: str) -> tuple[ProviderConfig, ModelConfig] | None:
        """Resolve ``"provider_id/model_id"`` into concrete descriptors."""
        if "/" not in ref:
            return None
        pid, mid = ref.split("/", 1)
        prov = self.provider(pid)
        if prov is None:
            return None
        model = prov.model_by_id(mid)
        if model is None:
            return None
        return prov, model

    def candidates_for(self, role: str) -> list[tuple[ProviderConfig, ModelConfig]]:
        out: list[tuple[ProviderConfig, ModelConfig]] = []
        for ref in self.routing.get(role, []):
            resolved = self.resolve_ref(ref)
            if resolved and resolved[0].enabled and resolved[1].enabled:
                out.append(resolved)
        return out

    def embed_candidates(self) -> list[tuple[ProviderConfig, str]]:
        out: list[tuple[ProviderConfig, str]] = []
        for p in self.providers:
            if p.enabled and p.embed_model:
                out.append((p, p.embed_model))
        return out

    def vision_candidates(self) -> list[tuple[ProviderConfig, ModelConfig]]:
        out = [c for c in self.candidates_for("vision") if c[1].supports_vision]
        for p in self.providers:
            if not p.enabled or not p.vision_model:
                continue
            m = p.model_by_id(p.vision_model)
            if m and m not in [c[1] for c in out]:
                out.append((p, m))
        return out

    def active_provider(self) -> ProviderConfig | None:
        cands = self.candidates_for(self.default_role)
        return cands[0][0] if cands else (self.providers[0] if self.providers else None)

    def public_dict(self) -> dict[str, Any]:
        """Settings safe to send to the UI — credentials are stripped."""
        data = self.model_dump(mode="json")
        for p in data.get("providers", []):
            p["api_key"] = "***" if p.get("api_key") else ""
        return data


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if key in out and isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


#: Errors encountered while reading configuration files. Surfaces in `arc doctor`
#: so a malformed TOML can never be silently ignored again.
CONFIG_LOAD_ERRORS: list[str] = []


def persist_local_setting(key: str, value: Any) -> None:
    """Write one top-level setting into ``config/arc.local.toml``, keeping the rest.

    Top-level keys must sit before the first ``[section]`` header, otherwise TOML
    would attach them to that table.
    """
    import json as _json
    import re as _re

    path = LOCAL_CONFIG_FILE
    try:
        text = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    except OSError:
        text = ""
    line = f"{key} = {_json.dumps(value)}" if isinstance(value, str) else f"{key} = {value}"
    pattern = _re.compile(rf"^{_re.escape(key)}\s*=.*$", _re.MULTILINE)
    if pattern.search(text):
        text = pattern.sub(lambda _match: line, text, count=1)
    else:
        lines = text.splitlines()
        insert_at = next((i for i, item in enumerate(lines) if item.strip().startswith("[")), len(lines))
        lines.insert(insert_at, line)
        text = "\n".join(lines) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _load_toml_files() -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for path in (CONFIG_FILE, LOCAL_CONFIG_FILE):
        if not path.exists():
            continue
        try:
            # PowerShell's UTF8 encoding writes a BOM; TOML requires a bare document.
            text = path.read_text(encoding="utf-8-sig")
            merged = _deep_merge(merged, tomllib.loads(text))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            message = f"{path.name}: {exc}"
            if message not in CONFIG_LOAD_ERRORS:
                CONFIG_LOAD_ERRORS.append(message)
            continue
    return merged


_ENV_PROVIDER_RE = re.compile(r"^ARC_PROVIDER(\d*)__(?P<field>[A-Z0-9_]+)$", re.IGNORECASE)

_ENV_FIELD_MAP = {
    "ID": "id",
    "LABEL": "label",
    "KIND": "kind",
    "BASE_URL": "base_url",
    "API_KEY": "api_key",
    "API_KEY_ENV": "api_key_env",
    "MODEL": "model",
    "MODEL_LABEL": "model_label",
    "ROLES": "roles",
    "QUALITY": "quality",
    "EMBED_MODEL": "embed_model",
    "VISION_MODEL": "vision_model",
    "CONTEXT_WINDOW": "context_window",
    "MAX_OUTPUT_TOKENS": "max_output_tokens",
    "TIMEOUT_S": "timeout_s",
    "ORGANIZATION": "organization",
    "REASONING_EFFORT": "reasoning_effort",
    "SUPPORTS_VISION": "supports_vision",
    "SUPPORTS_TOOLS": "supports_tools",
    "SUPPORTS_REASONING": "supports_reasoning",
}

_INT_FIELDS = {"context_window", "max_output_tokens", "quality"}
_FLOAT_FIELDS = {"timeout_s"}

# An endpoint the user configured explicitly through the environment should win
# the default routing contest against the committed sample providers.
_ENV_PROVIDER_DEFAULT_QUALITY = 80
_DEFAULT_ENV_ROLES = ["reasoning", "coding", "fast"]
#: Fields consumed when building the model entry rather than the provider entry.
_MODEL_LEVEL_FIELDS = {
    "model", "model_label", "roles", "quality", "context_window", "max_output_tokens",
    "supports_vision", "supports_tools", "supports_reasoning",
}

_BOOL_FIELDS = {"supports_vision", "supports_tools", "supports_reasoning"}


def _title_from_id(provider_id: str) -> str:
    return provider_id.replace("-", " ").replace("_", " ").title()


def _env_lookup() -> dict[str, str]:
    """Environment plus the project ``.env`` file, without polluting ``os.environ``.

    Secrets must not be exported into the process environment: the agent can run
    PowerShell, and every child process inherits ``os.environ``. Reading ``.env``
    directly keeps the key in one place (the file or the DPAPI vault) while still
    letting provider blocks be declared there.
    """
    values: dict[str, str] = {}
    env_path = PROJECT_ROOT / ".env"
    try:
        from dotenv import dotenv_values

        for key, value in (dotenv_values(env_path) or {}).items():
            if value is not None:
                values[key] = value
    except Exception:  # noqa: BLE001 - dotenv is optional at import time
        pass
    values.update({k: v for k, v in os.environ.items()})
    return values


def _overlay_providers(base: list[dict[str, Any]], overlay: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Layer environment-declared providers over the committed ones, by id.

    An ``ARC_PROVIDER3__BASE_URL`` should *adjust* the provider that ``arc.toml``
    already describes — keeping its capability flags — rather than replace it with
    a half-described block. A model list is only replaced when the overlay actually
    names a model.
    """
    by_id = {item.get("id"): item for item in base if isinstance(item, dict)}
    used: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in overlay:
        provider_id = item.get("id")
        used.add(str(provider_id))
        base_item = by_id.get(provider_id)
        if base_item is None:
            out.append(item)
            continue
        fields = {key: value for key, value in item.items() if key != "models"}
        merged_item = _deep_merge(base_item, fields)
        if item.get("models"):
            # Merge models by id as well, so `ARC_PROVIDER3__MODEL=` selects a model
            # without erasing that model's declared capabilities.
            base_models = {
                model.get("id"): model
                for model in (base_item.get("models") or [])
                if isinstance(model, dict)
            }
            merged_models: list[dict[str, Any]] = []
            for overlay_model in item["models"]:
                base_model = base_models.get(overlay_model.get("id"))
                merged_models.append(
                    _deep_merge(base_model, overlay_model) if base_model else overlay_model
                )
            merged_item["models"] = merged_models
        out.append(merged_item)
    out.extend(item for item in base if isinstance(item, dict) and str(item.get("id")) not in used)
    return out


def _providers_from_env() -> list[dict[str, Any]]:
    """Assemble provider blocks from ``ARC_PROVIDER*__<FIELD>`` variables.

    Groups are ordered by their numeric suffix: ``ARC_PROVIDER__*`` first,
    then ``ARC_PROVIDER2__*``, ``ARC_PROVIDER3__*``, and so on.
    """
    groups: dict[int, dict[str, Any]] = {}
    for raw_key, raw_value in _env_lookup().items():
        match = _ENV_PROVIDER_RE.match(raw_key.strip())
        if not match:
            continue
        suffix = match.group(1)
        index = int(suffix) - 1 if suffix else 0
        field = _ENV_FIELD_MAP.get(match.group("field").upper())
        if field is None:
            continue
        value: Any = raw_value.strip()
        if field in _INT_FIELDS:
            try:
                value = int(value)
            except ValueError:
                continue
        elif field in _FLOAT_FIELDS:
            try:
                value = float(value)
            except ValueError:
                continue
        groups.setdefault(index, {})[field] = value

    providers: list[dict[str, Any]] = []
    for index in sorted(groups):
        block = groups[index]
        model_id = block.pop("model", None)
        if not block.get("id"):
            block["id"] = f"env{index + 1}"
        if not block.get("label"):
            block["label"] = _title_from_id(block["id"])
        models: list[dict[str, Any]] = []
        if model_id:
            roles = block.pop("roles", None)
            if isinstance(roles, str):
                roles = [r.strip() for r in roles.replace(";", ",").split(",") if r.strip()]
            model: dict[str, Any] = {
                "id": model_id,
                "label": block.pop("model_label", None) or model_id,
                "roles": roles or list(_DEFAULT_ENV_ROLES),
                "quality": block.pop("quality", _ENV_PROVIDER_DEFAULT_QUALITY),
            }
            if "context_window" in block:
                model["context_window"] = block.pop("context_window")
            if "max_output_tokens" in block:
                model["max_output_tokens"] = block.pop("max_output_tokens")
            for flag in _BOOL_FIELDS:
                if flag in block:
                    raw = block.pop(flag)
                    model[flag] = str(raw).strip().lower() in {"1", "true", "yes", "on"}
            models.append(model)
        block["models"] = models
        providers.append(block)
    return providers


def _default_routing(providers: list[ProviderConfig]) -> dict[str, list[str]]:
    """Build a routing table when the user did not specify one.

    Within each role, models are ordered by declared quality (descending), so a
    cheaper model can still be reached as a fallback.
    """
    routing: dict[str, list[str]] = {role: [] for role in MODEL_ROLES}
    for prov in providers:
        if not prov.enabled:
            continue
        for model in prov.models:
            if not model.enabled:
                continue
            for role in model.roles:
                if role in routing:
                    routing[role].append((prov.id, model.id, model.quality))
    # Vision role also accepts any vision-capable model, regardless of declared role.
    if not routing["vision"]:
        for prov in providers:
            if not prov.enabled:
                continue
            for model in prov.models:
                if model.supports_vision:
                    routing["vision"].append((prov.id, model.id, model.quality))
    return {
        role: [f"{pid}/{mid}" for pid, mid, _q in sorted(entries, key=lambda e: -e[2])]
        for role, entries in routing.items()
    }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton."""
    settings = Settings()
    return settings


def reset_settings_cache() -> None:
    """Drop the singleton — used by tests and by ``arc settings reload``."""
    get_settings.cache_clear()


def reload_settings() -> Settings:
    reset_settings_cache()
    return get_settings()
