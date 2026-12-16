"""Doctor: an honest inventory of what works on *this* machine.

Two modes:

* :func:`capability_report` — synchronous, offline, cheap. Describes what is
  configured and installed. Safe to call from any status endpoint.
* :func:`run_doctor` — asynchronous, performs real probes: database integrity,
  provider health over the network, UI Automation, screen capture, tool availability.

The rule from the project charter applies here more than anywhere: never claim a
capability works without a probe that demonstrated it.
"""

from __future__ import annotations

import platform
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from arc.config import Settings, get_settings
from arc.logging_setup import get_logger
from arc.runtime import IS_WINDOWS, module_available
from arc.types import CapabilityState

log = get_logger(__name__)

STATE_LABEL = {
    CapabilityState.READY: "ready",
    CapabilityState.DEGRADED: "degraded",
    CapabilityState.UNVERIFIED: "unverified",
    CapabilityState.MISSING_DEPENDENCY: "missing dependency",
    CapabilityState.UNCONFIGURED: "unconfigured",
    CapabilityState.UNSUPPORTED: "unsupported",
}

SYMBOL = {
    CapabilityState.READY: "✓",
    CapabilityState.DEGRADED: "~",
    CapabilityState.UNVERIFIED: "?",
    CapabilityState.MISSING_DEPENDENCY: "✗",
    CapabilityState.UNCONFIGURED: "·",
    CapabilityState.UNSUPPORTED: "–",
}


@dataclass(slots=True)
class Capability:
    state: CapabilityState
    detail: str = ""
    hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "label": STATE_LABEL[self.state],
            "detail": self.detail,
            "hint": self.hint,
        }


@dataclass(slots=True)
class DoctorReport:
    capabilities: dict[str, Capability] = field(default_factory=dict)
    environment: dict[str, Any] = field(default_factory=dict)
    database: dict[str, Any] = field(default_factory=dict)
    providers: list[dict[str, Any]] = field(default_factory=list)
    tools: dict[str, Any] = field(default_factory=dict)
    suggestions: list[str] = field(default_factory=list)
    generated_at: float = field(default_factory=time.time)

    @property
    def blockers(self) -> list[str]:
        return [
            name
            for name, capability in self.capabilities.items()
            if capability.state
            in {CapabilityState.MISSING_DEPENDENCY, CapabilityState.UNCONFIGURED}
        ]

    @property
    def can_run_missions(self) -> bool:
        model = self.capabilities.get("model")
        return bool(model and model.state in {CapabilityState.READY, CapabilityState.UNVERIFIED})

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "environment": self.environment,
            "capabilities": {name: item.to_dict() for name, item in self.capabilities.items()},
            "database": self.database,
            "providers": self.providers,
            "tools": self.tools,
            "suggestions": self.suggestions,
            "blockers": self.blockers,
            "can_run_missions": self.can_run_missions,
        }

    def render(self) -> str:
        lines: list[str] = []
        env = self.environment
        lines.append(
            f"A.R.C doctor — {env.get('app', 'A.R.C')} {env.get('version', '')} "
            f"on {env.get('os', '?')} / Python {env.get('python', '?')}"
        )
        lines.append("")
        width = max((len(name) for name in self.capabilities), default=12) + 2
        for name, capability in self.capabilities.items():
            symbol = SYMBOL[capability.state]
            line = f"  {symbol} {name.ljust(width)} {STATE_LABEL[capability.state]}"
            if capability.detail:
                line += f" — {capability.detail}"
            lines.append(line)
            if capability.hint:
                lines.append(f"      → {capability.hint}")
        lines.append("")
        if self.database:
            size_mb = self.database.get("size_bytes", 0) / 1024 / 1024
            lines.append(
                f"  database: {self.database.get('path')} "
                f"(schema v{self.database.get('schema_version')}, {size_mb:.1f} MB, "
                f"{'intact' if self.database.get('integrity_ok') else 'PROBLEM'})"
            )
        if self.tools:
            lines.append(
                f"  tools: {self.tools.get('available', 0)} of {self.tools.get('registered', 0)} available"
            )
        if self.providers:
            lines.append("  providers:")
            for provider in self.providers:
                mark = "✓" if provider.get("ok") else ("·" if not provider.get("enabled", True) else "✗")
                lines.append(
                    f"    {mark} {provider.get('provider')} ({provider.get('models_available', 0)} models)"
                    + (f" — {provider['note']}" if provider.get("note") else "")
                )
        if self.suggestions:
            lines.append("")
            lines.append("  next steps:")
            for suggestion in self.suggestions:
                lines.append(f"    • {suggestion}")
        lines.append("")
        if self.can_run_missions:
            lines.append("  Missions: enabled.")
        else:
            lines.append("  Missions: blocked — configure a model endpoint (see above).")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# synchronous, offline report
# ---------------------------------------------------------------------------


def capability_report(kernel: Any = None, settings: Settings | None = None) -> dict[str, Any]:
    """Cheap snapshot of capabilities, suitable for a status endpoint."""
    resolved = settings or (kernel.settings if kernel is not None else get_settings())
    report = DoctorReport()
    report.environment = _environment(resolved)
    report.capabilities = _probe_capabilities(resolved, kernel=kernel, network=False)
    if kernel is not None:
        report.tools = _tool_stats(kernel)
        report.providers = _provider_summary(kernel, probed={})
    report.suggestions = _suggestions(report)
    return report.to_dict()


async def run_doctor(
    kernel: Any = None,
    settings: Settings | None = None,
    *,
    probe_network: bool = True,
) -> DoctorReport:
    """Full probe, including live provider and perception checks."""
    resolved = settings or (kernel.settings if kernel is not None else get_settings())
    report = DoctorReport()
    report.environment = _environment(resolved)
    report.capabilities = _probe_capabilities(resolved, kernel=kernel, network=probe_network, deep=probe_network)
    report.database = await _database_report(resolved)
    if kernel is not None:
        report.tools = _tool_stats(kernel)
        probed = await _probe_providers(kernel) if probe_network else {}
        report.providers = _provider_summary(kernel, probed=probed)
        if probe_network:
            _apply_provider_results(report, probed)
    report.suggestions = _suggestions(report)
    return report


# ---------------------------------------------------------------------------
# probes
# ---------------------------------------------------------------------------


def _environment(settings: Settings) -> dict[str, Any]:
    return {
        "app": settings.app_name,
        "version": settings.version,
        "os": f"{platform.system()} {platform.release()}",
        "windows_build": platform.version(),
        "python": platform.python_version(),
        "executable": sys.executable,
        "interpreter_ok": sys.version_info >= (3, 11),
        "data_dir": str(settings.data_dir),
        "config_dir": str(settings.config_dir),
        "is_windows": IS_WINDOWS,
        "host": settings.host,
        "port": settings.port,
    }


def _probe_capabilities(
    settings: Settings, *, kernel: Any = None, network: bool = True, deep: bool = False
) -> dict[str, Capability]:
    capabilities: dict[str, Capability] = {}

    # --- model -------------------------------------------------------
    configured = [p for p in settings.providers if p.enabled and p.models]
    if not configured:
        capabilities["model"] = Capability(
            CapabilityState.UNCONFIGURED,
            "no enabled provider with models",
            "set ARC_PROVIDER__BASE_URL / ARC_PROVIDER__API_KEY / ARC_PROVIDER__MODEL in .env",
        )
    else:
        refs = settings.candidates_for("reasoning") or settings.candidates_for("fast")
        if refs:
            provider, model = refs[0]
            capabilities["model"] = Capability(
                CapabilityState.UNVERIFIED,
                f"{provider.id}/{model.id}",
                "run `arc doctor --probe` to confirm the endpoint answers",
            )
        else:
            capabilities["model"] = Capability(
                CapabilityState.UNCONFIGURED,
                "providers exist but none serves the reasoning role",
                "give a model roles = [\"reasoning\", ...] or set [routing]",
            )

    vision = settings.vision_candidates()
    capabilities["vision_model"] = (
        Capability(CapabilityState.UNVERIFIED, f"{vision[0][0].id}/{vision[0][1].id}")
        if vision
        else Capability(
            CapabilityState.UNCONFIGURED,
            "no vision-capable model",
            "add a model with supports_vision = true",
        )
    )

    # --- memory ------------------------------------------------------
    capabilities["memory"] = Capability(
        CapabilityState.READY, f"sqlite at {settings.db_path.name}"
    )

    # --- perception --------------------------------------------------
    if not IS_WINDOWS:
        capabilities["screen_capture"] = Capability(
            CapabilityState.UNSUPPORTED, "requires Windows"
        )
        capabilities["ui_automation"] = Capability(CapabilityState.UNSUPPORTED, "requires Windows")
    else:
        capabilities["screen_capture"] = (
            Capability(CapabilityState.READY, "mss + Pillow present")
            if module_available("mss") and module_available("PIL")
            else Capability(
                CapabilityState.MISSING_DEPENDENCY,
                "mss/Pillow missing",
                "pip install mss Pillow",
            )
        )
        if module_available("uiautomation"):
            health = _uia_health()
            capabilities["ui_automation"] = (
                Capability(CapabilityState.READY, health.get("desktop", "desktop reachable"))
                if health.get("available")
                else Capability(
                    CapabilityState.DEGRADED,
                    health.get("reason", "UI Automation probe failed"),
                    "ensure no elevated window is blocking inspection",
                )
            )
        else:
            capabilities["ui_automation"] = Capability(
                CapabilityState.MISSING_DEPENDENCY,
                "uiautomation missing",
                "pip install uiautomation comtypes",
            )

    # --- virtual cursor ----------------------------------------------
    try:
        from arc.vision import cursor as cursor_module

        if cursor_module.available():
            capabilities["virtual_cursor"] = Capability(
                CapabilityState.READY, "layered overlay window + Pillow present"
            )
        else:
            capabilities["virtual_cursor"] = Capability(
                CapabilityState.UNSUPPORTED, "requires Windows and Pillow"
            )
    except Exception as exc:  # noqa: BLE001
        capabilities["virtual_cursor"] = Capability(CapabilityState.UNSUPPORTED, str(exc))

    # --- OCR ---------------------------------------------------------
    from arc.vision import ocr as ocr_module

    engines = ocr_module.engines()
    if engines["local"]["available"]:
        capabilities["ocr_local"] = Capability(CapabilityState.READY, "tesseract on PATH")
    elif vision:
        capabilities["ocr_local"] = Capability(
            CapabilityState.DEGRADED,
            "Tesseract absent; OCR routes through the vision model",
            "install Tesseract for offline OCR",
        )
    else:
        capabilities["ocr_local"] = Capability(
            CapabilityState.MISSING_DEPENDENCY if not IS_WINDOWS else CapabilityState.UNCONFIGURED,
            "no OCR engine and no vision model",
            "install Tesseract, or configure a vision model",
        )

    # --- browser -----------------------------------------------------
    if module_available("playwright"):
        installed = _playwright_ready()
        capabilities["browser"] = (
            Capability(CapabilityState.READY, "playwright + chromium")
            if installed
            else Capability(
                CapabilityState.MISSING_DEPENDENCY,
                "playwright installed but no browser binary",
                "python -m playwright install chromium",
            )
        )
    else:
        capabilities["browser"] = Capability(
            CapabilityState.MISSING_DEPENDENCY,
            "playwright missing",
            "pip install playwright && python -m playwright install chromium",
        )

    # --- shell / dev -------------------------------------------------
    import shutil

    capabilities["powershell"] = (
        Capability(CapabilityState.READY, "powershell.exe found")
        if shutil.which("powershell.exe") or shutil.which("powershell")
        else Capability(CapabilityState.MISSING_DEPENDENCY, "powershell not on PATH")
    )
    capabilities["git"] = (
        Capability(CapabilityState.READY, "git found")
        if shutil.which("git")
        else Capability(CapabilityState.MISSING_DEPENDENCY, "git not on PATH", "install Git for Windows")
    )

    # --- voice -------------------------------------------------------
    capabilities["voice_input"] = _voice_input_capability()
    capabilities["voice_output"] = _voice_output_capability(deep=deep)

    # --- safety ------------------------------------------------------
    capabilities["approvals"] = Capability(
        CapabilityState.READY,
        f"threshold={settings.security.approval_threshold.value}",
    )
    return capabilities


def _uia_health() -> dict[str, Any]:
    try:
        from arc.vision import uia

        return uia.backend_health()
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": str(exc)}


def _playwright_ready() -> bool:
    """Check for a downloaded browser binary.

    Deliberately a filesystem probe: ``sync_playwright()`` cannot be started from
    inside a running event loop, and the doctor is async.
    """
    import os
    from pathlib import Path

    roots: list[Path] = []
    custom = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if custom:
        roots.append(Path(custom))
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        roots.append(Path(local_app_data) / "ms-playwright")
    roots.append(Path.home() / "AppData" / "Local" / "ms-playwright")

    for root in roots:
        if not root.is_dir():
            continue
        for pattern in ("chrome-win*/chrome.exe", "chromium-*/chrome-win*/chrome.exe", "headless_shell.exe", "*/headless_shell.exe"):
            if any(root.glob(pattern)):
                return True
    return False


def _voice_input_capability() -> Capability:
    try:
        from arc.voice.stt import available_engines

        engines = available_engines()
        if engines.get("api"):
            return Capability(CapabilityState.UNVERIFIED, "provider STT configured")
        if engines.get("local"):
            return Capability(CapabilityState.READY, "local whisper installed")
        return Capability(
            CapabilityState.UNCONFIGURED,
            "no speech-to-text engine",
            "pip install faster-whisper, or configure a provider with an /audio/transcriptions endpoint",
        )
    except Exception as exc:  # noqa: BLE001
        return Capability(CapabilityState.UNCONFIGURED, str(exc))


def _voice_output_capability(*, deep: bool = False) -> Capability:
    try:
        from arc.voice.tts import available_engines

        engines = available_engines()
        if engines.get("api"):
            return Capability(CapabilityState.UNVERIFIED, "provider TTS configured")
        if not engines.get("sapi") and not engines.get("edge"):
            return Capability(
                CapabilityState.MISSING_DEPENDENCY,
                "no TTS engine",
                "pip install pyttsx3 edge-tts",
            )
        if not deep:
            names = [name for name, ok in engines.items() if ok]
            return Capability(CapabilityState.READY, f"engines: {', '.join(names)}")
        # Actually enumerate. This spins up COM, so it only happens in the deep doctor.
        from arc.voice.tts import list_sapi_voices_isolated

        voices = list_sapi_voices_isolated()
        persian = any(
            any("fa" in language.lower() or "persian" in voice.name.lower() for language in voice.languages)
            for voice in voices
        )
        parts: list[str] = []
        if voices:
            parts.append(f"{len(voices)} SAPI voice(s)")
        if persian:
            parts.append("Persian SAPI voice present")
            return Capability(CapabilityState.READY, "; ".join(parts))
        if engines.get("edge"):
            parts.append("Persian via the cloud neural voice (edge-tts)")
            return Capability(
                CapabilityState.DEGRADED,
                "; ".join(parts),
                "install a fa-IR Windows voice to speak Persian fully offline",
            )
        parts.append("no Persian voice")
        return Capability(
            CapabilityState.DEGRADED,
            "; ".join(parts),
            "install a fa-IR voice or `pip install edge-tts`",
        )
    except Exception as exc:  # noqa: BLE001
        return Capability(CapabilityState.MISSING_DEPENDENCY, str(exc))


async def _database_report(settings: Settings) -> dict[str, Any]:
    try:
        from arc.memory import open_memory
        from arc.runtime import run_blocking

        memory = await run_blocking(open_memory, settings)
        stats = await run_blocking(memory.store.stats)
        ok, detail = await run_blocking(memory.store.integrity_check)
        stats["integrity_ok"] = ok
        stats["integrity_detail"] = detail
        return stats
    except Exception as exc:  # noqa: BLE001
        return {"path": str(settings.db_path), "integrity_ok": False, "error": str(exc)}


async def _probe_providers(kernel: Any) -> dict[str, Any]:
    try:
        return await kernel.llm.health(refresh=True)
    except Exception as exc:  # noqa: BLE001
        return {"providers": [], "error": str(exc)}


def _tool_stats(kernel: Any) -> dict[str, Any]:
    try:
        stats = kernel.registry.stats()
        return {
            "registered": stats.get("registered", 0),
            "available": stats.get("available", 0),
            "names": kernel.registry.names,
            "blocked": [
                item["name"] for item in kernel.registry.inventory() if not item["available"]
            ],
        }
    except Exception as exc:  # noqa: BLE001
        return {"registered": 0, "available": 0, "error": str(exc)}


def _provider_summary(kernel: Any, *, probed: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    probe_index = {row.get("provider"): row for row in probed.get("providers", [])}
    for config in kernel.settings.providers:
        row = probe_index.get(config.id, {})
        rows.append(
            {
                "provider": config.id,
                "enabled": config.enabled,
                "base_url": config.base_url,
                "ok": bool(row.get("ok")),
                "models": [model.id for model in config.models],
                "models_available": row.get("models_available", len(config.models)),
                "has_credentials": bool(config.resolve_api_key()),
                "note": row.get("note", "" if config.enabled else "disabled"),
            }
        )
    return rows


def _apply_provider_results(report: DoctorReport, probed: dict[str, Any]) -> None:
    usable = probed.get("usable_providers", 0)
    if usable and "model" in report.capabilities:
        report.capabilities["model"] = Capability(
            CapabilityState.READY, f"{usable} provider(s) answered"
        )
    elif "model" in report.capabilities and report.capabilities["model"].state == CapabilityState.UNVERIFIED:
        first_error = ""
        for row in probed.get("providers", []):
            if row.get("note"):
                first_error = row["note"]
                break
        report.capabilities["model"] = Capability(
            CapabilityState.UNCONFIGURED,
            f"no provider answered{': ' + first_error if first_error else ''}",
            "start the endpoint (e.g. `ollama serve`) or fix the base URL and API key",
        )


def _suggestions(report: DoctorReport) -> list[str]:
    hints: list[str] = []
    seen: set[str] = set()
    from arc.config import CONFIG_LOAD_ERRORS

    for error in CONFIG_LOAD_ERRORS:
        hints.append(f"configuration could not be read — {error}")
    for name, capability in report.capabilities.items():
        if capability.state in {
            CapabilityState.MISSING_DEPENDENCY,
            CapabilityState.UNCONFIGURED,
            CapabilityState.DEGRADED,
        } and capability.hint:
            if capability.hint not in seen:
                seen.add(capability.hint)
                hints.append(f"{name}: {capability.hint}")
    return hints[:8]


__all__ = [
    "Capability",
    "CapabilityState",
    "DoctorReport",
    "capability_report",
    "run_doctor",
    "STATE_LABEL",
    "SYMBOL",
]