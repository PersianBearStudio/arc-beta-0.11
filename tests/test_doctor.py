"""Doctor tests: honest reporting, real database probes, and graceful degradation."""

from __future__ import annotations

import asyncio

from arc.config import Settings
from arc.doctor import CapabilityState, capability_report, run_doctor


def make_settings(tmp_path, *, providers=None) -> Settings:
    settings = Settings(
        data_dir=tmp_path / "data",
        providers=providers or [],
        routing={},
        load_dotenv_providers=False,
        load_config_files=False,
        _env_file=None,  # type: ignore[call-arg]
    )
    settings.ensure_dirs()
    return settings


def test_offline_report_marks_model_unconfigured(tmp_path):
    settings = make_settings(tmp_path)
    report = capability_report(settings=settings)
    capabilities = report["capabilities"]
    assert capabilities["model"]["state"] == "unconfigured"
    assert capabilities["model"]["hint"], "an unconfigured model must explain how to configure it"
    assert report["can_run_missions"] is False
    assert "model" in report["blockers"]


def test_configured_provider_is_unverified_not_ready(tmp_path):
    settings = make_settings(
        tmp_path,
        providers=[
            {
                "id": "x",
                "base_url": "http://127.0.0.1:9/v1",
                "api_key": "k",
                "models": [{"id": "m", "roles": ["reasoning", "fast"]}],
            }
        ],
    )
    report = capability_report(settings=settings)
    assert report["capabilities"]["model"]["state"] == "unverified"
    assert report["can_run_missions"] is True


def test_missing_vision_model_is_reported(tmp_path):
    settings = make_settings(
        tmp_path,
        providers=[
            {
                "id": "x",
                "base_url": "http://127.0.0.1:9/v1",
                "api_key": "k",
                "models": [{"id": "m", "roles": ["reasoning"], "supports_vision": False}],
            }
        ],
    )
    report = capability_report(settings=settings)
    assert report["capabilities"]["vision_model"]["state"] == "unconfigured"


def test_memory_is_ready_and_database_is_intact(tmp_path):
    settings = make_settings(tmp_path)
    report = asyncio.run(run_doctor(settings=settings, probe_network=False))
    assert report.capabilities["memory"].state == CapabilityState.READY
    assert report.database["integrity_ok"] is True
    from arc.memory.schema import SCHEMA_VERSION

    assert report.database["schema_version"] == SCHEMA_VERSION
    assert report.database["path"].endswith("arc.db")


def test_rendered_report_contains_next_steps(tmp_path):
    settings = make_settings(tmp_path)
    report = asyncio.run(run_doctor(settings=settings, probe_network=False))
    text = report.render()
    assert "A.R.C doctor" in text
    assert "model" in text
    # An unconfigured model must produce an actionable suggestion.
    assert "ARC_PROVIDER" in text or "configure" in text.lower()
    assert "Missions:" in text


def test_report_serialises_capability_states(tmp_path):
    settings = make_settings(tmp_path)
    report = asyncio.run(run_doctor(settings=settings, probe_network=False))
    payload = report.to_dict()
    assert isinstance(payload["capabilities"], dict)
    value = next(iter(payload["capabilities"].values()))
    assert value["state"] in {state.value for state in CapabilityState}
    assert "label" in value


def test_deep_probe_enumerates_sapi_voices(tmp_path):
    settings = make_settings(tmp_path)
    report = asyncio.run(run_doctor(settings=settings, probe_network=True))
    capability = report.capabilities["voice_output"]
    # Either a real enumeration (ready/degraded) or an honest missing-dependency.
    assert capability.state in {
        CapabilityState.READY,
        CapabilityState.DEGRADED,
        CapabilityState.MISSING_DEPENDENCY,
    }
    if capability.state != CapabilityState.MISSING_DEPENDENCY:
        assert "SAPI" in capability.detail
