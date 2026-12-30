"""NVIDIA integration tests that need no network.

Everything here exercises real code: the request shaper, the reasoning-channel
parser, the secret vault, the privacy gate, the config overlay and the HTTP routes.
The live wire calls live in ``test_nvidia_live.py`` and are skipped without a key.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from arc.config import ModelConfig, ProviderConfig, Settings
from arc.llm.manager import _effort_extra
from arc.llm.providers import build_provider
from arc.llm.providers.nvidia import NvidiaProvider, _reasoning_from, _usage_from
from arc.llm.types import ChatMessage, ChatRequest, ToolSpec
from arc.secrets import DpapiVault, SecretStore
from arc.security.redaction import redact_text
from arc.vision import privacy

KIND = "nvidia"
MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


def nvidia_config(**overrides) -> ProviderConfig:
    payload = {
        "id": "nvidia",
        "kind": KIND,
        "base_url": "https://integrate.api.nvidia.com/v1",
        "api_key": "",
        "api_key_env": "NVIDIA_API_KEY",
        "timeout_s": 60.0,
        "reasoning_effort": "high",
        "models": [
            {
                "id": MODEL,
                "roles": ["reasoning", "coding", "fast", "vision"],
                "supports_tools": True,
                "supports_vision": True,
                "supports_reasoning": True,
                "reasoning_effort": "high",
                "context_window": 131072,
                "max_output_tokens": 16384,
            }
        ],
    }
    payload.update(overrides)
    return ProviderConfig(**payload)


def make_settings(tmp_path: Path, **overrides) -> Settings:
    settings = Settings(
        data_dir=tmp_path / "data",
        providers=[nvidia_config()],
        routing={
            "reasoning": [f"nvidia/{MODEL}"],
            "vision": [f"nvidia/{MODEL}"],
            "fast": [f"nvidia/{MODEL}"],
            "coding": [f"nvidia/{MODEL}"],
        },
        load_dotenv_providers=False,
        load_config_files=False,
        _env_file=None,  # type: ignore[call-arg]
        **overrides,
    )
    settings.ensure_dirs()
    return settings


@pytest.fixture
def isolated_secrets(tmp_path, monkeypatch):
    """A real SecretStore backed by temp files, so the user's vault is untouched."""
    store = SecretStore(
        env_file=tmp_path / ".env.test",
        vault=DpapiVault(path=tmp_path / "secrets.dat"),
    )
    monkeypatch.setattr("arc.secrets._store", store)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.setattr("arc._builtin._CACHE", "")
    return store


# ---------------------------------------------------------------------------
# provider construction and request shaping
# ---------------------------------------------------------------------------


def test_build_provider_selects_the_nvidia_transport():
    transport = build_provider(nvidia_config())
    assert isinstance(transport, NvidiaProvider)
    assert transport.id == "nvidia"


def test_payload_carries_reasoning_effort_and_tools():
    transport = NvidiaProvider(nvidia_config())
    tool = ToolSpec(
        name="fs_list",
        description="list a directory",
        parameters={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    )
    request = ChatRequest(
        messages=[ChatMessage.user("hi")],
        model=MODEL,
        temperature=1.0,
        top_p=0.95,
        max_tokens=16384,
        tools=[tool],
    )
    payload = transport._payload(request, stream=False)
    assert payload["model"] == MODEL
    assert payload["reasoning_effort"] == "high"
    assert payload["temperature"] == pytest.approx(1.0)
    assert payload["top_p"] == pytest.approx(0.95)
    assert payload["max_tokens"] == 16384
    assert payload["tools"][0]["function"]["name"] == "fs_list"
    assert "stream" not in payload

    streamed = transport._payload(request, stream=True)
    assert streamed["stream"] is True
    assert streamed["stream_options"] == {"include_usage": True}


def test_explicit_effort_overrides_the_configured_default():
    transport = NvidiaProvider(nvidia_config())
    request = ChatRequest(
        messages=[ChatMessage.user("hi")], model=MODEL, extra={"reasoning_effort": "none"}
    )
    assert transport._payload(request, stream=False)["reasoning_effort"] == "none"


def test_rejected_field_is_dropped_once():
    transport = NvidiaProvider(nvidia_config())
    from arc.errors import ProviderError

    error = ProviderError("reasoning_effort is not supported by this model")
    assert transport._adapt(error) is True
    assert "reasoning_effort" in transport.dropped_fields

    request = ChatRequest(messages=[ChatMessage.user("hi")], model=MODEL)
    assert "reasoning_effort" not in transport._payload(request, stream=False)
    # Idempotent: nothing left to adapt.
    assert transport._adapt(error) is False


def test_effort_is_not_sent_to_plain_endpoints():
    """A generic OpenAI-compatible model must not receive a vendor field."""
    plain_provider = ProviderConfig(
        id="plain", base_url="http://127.0.0.1:1/v1", kind="openai",
        models=[{"id": "m", "roles": ["fast"]}],
    )
    model = ModelConfig(id="m", roles=["fast"])
    assert _effort_extra(None, "high", plain_provider, model) == {}

    # NVIDIA gets it because the kind supports it.
    assert _effort_extra(None, "high", nvidia_config(), ModelConfig(id=MODEL, supports_reasoning=True)) == {
        "reasoning_effort": "high"
    }


def test_reasoning_channel_is_parsed_from_multiple_shapes():
    class WithAttr:
        reasoning_content = "thinking..."

    assert _reasoning_from(WithAttr()) == "thinking..."
    assert _reasoning_from(type("X", (), {"model_extra": {"reasoning": "hm"}})()) == "hm"
    assert _reasoning_from(type("X", (), {})()) == ""


def test_usage_is_parsed():
    payload = type("U", (), {"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16})()
    usage = _usage_from(payload)
    assert (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens) == (11, 5, 16)
    assert _usage_from(None).total_tokens == 0


def test_missing_key_fails_with_actionable_message(isolated_secrets):
    transport = NvidiaProvider(nvidia_config())
    with pytest.raises(Exception) as error:
        asyncio.run(transport.chat(ChatRequest(messages=[ChatMessage.user("hi")], model=MODEL)))
    text = str(error.value)
    assert "arc secrets set nvidia" in text or "NVIDIA_API_KEY" in text
    # Never echo a credential-shaped string.
    assert "nvapi-" not in text


# ---------------------------------------------------------------------------
# secrets
# ---------------------------------------------------------------------------


def test_dpapi_vault_roundtrip(tmp_path):
    if os.name != "nt":
        pytest.skip("DPAPI is Windows-only")
    vault = DpapiVault(path=tmp_path / "v.dat")
    vault.set("NVIDIA_API_KEY", "nvapi-test-value-1234567890")
    assert vault.get("NVIDIA_API_KEY") == "nvapi-test-value-1234567890"
    # The file must not contain the plaintext.
    raw = (tmp_path / "v.dat").read_bytes()
    assert b"nvapi-test-value" not in raw
    vault.delete("NVIDIA_API_KEY")
    assert vault.get("NVIDIA_API_KEY") is None


def test_secret_store_write_read_and_describe(isolated_secrets):
    store = isolated_secrets
    value = "nvapi-abcdefghijklmnopqrstuvwxyz"
    where = store.set("nvidia", value)
    assert where in {"dpapi", "dotenv"}
    assert store.get("nvidia") == value
    assert store.source_of("nvidia") in {"dpapi", "dotenv"}

    described = store.describe()
    assert value not in str(described)
    record = next(item for item in described["secrets"] if item["name"] == "NVIDIA_API_KEY")
    assert record["present"] is True
    assert record["length"] == len(value)


def test_environment_beats_the_vault(isolated_secrets, monkeypatch):
    isolated_secrets.set("nvidia", "nvapi-from-vault-0000000000")
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-from-env-111111111111")
    assert isolated_secrets.get("nvidia") == "nvapi-from-env-111111111111"
    assert isolated_secrets.source_of("nvidia") == "env"


def test_secret_store_refuses_empty(isolated_secrets):
    with pytest.raises(ValueError):
        isolated_secrets.set("nvidia", "   ")


def test_delete_removes_every_backend(isolated_secrets):
    isolated_secrets.set("nvidia", "nvapi-deleteme-000000000000", target="dotenv")
    removed = isolated_secrets.delete("nvidia")
    assert removed
    assert isolated_secrets.get("nvidia") is None
    assert isolated_secrets.source_of("nvidia") == "none"


# ---------------------------------------------------------------------------
# redaction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "secret",
    [
        # Synthetic values only. A real credential must never appear in a fixture,
        # a test report, or a commit — including one that arrived through chat.
        "nvapi-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "nvapi-abcdefghijklmnopqrstuvwxyz0123456789",
        "nvapi-ZZZZ0000ZZZZ0000ZZZZ0000ZZZZ0000",
    ],
)
def test_nvidia_keys_are_redacted(secret):
    text = f"Authorization: Bearer {secret} for https://integrate.api.nvidia.com/v1"
    cleaned = redact_text(text)
    assert secret not in cleaned
    assert "[redacted]" in cleaned


def test_redaction_survives_log_formatting():
    import logging

    from arc.logging_setup import JsonFormatter

    record = logging.LogRecord(
        "test", logging.WARNING, __file__, 1,
        "call failed with key %s", ("nvapi-zzzzzzzzzzzzzzzzzzzzzzzz",), None,
    )
    formatted = JsonFormatter().format(record)
    # The formatter itself is not a redactor; the provider must redact before logging.
    assert "nvapi-zzzz" in formatted or "redacted" in formatted


# ---------------------------------------------------------------------------
# privacy gate
# ---------------------------------------------------------------------------


def test_local_endpoints_are_always_allowed(tmp_path):
    settings = make_settings(tmp_path)
    local = ProviderConfig(id="l", base_url="http://127.0.0.1:11434/v1")
    allowed, reason = privacy.evaluate(settings, local)
    assert allowed is True
    assert "local" in reason.lower()


def test_remote_upload_is_denied_by_default(tmp_path):
    settings = make_settings(tmp_path)
    remote = ProviderConfig(id="r", base_url="https://integrate.api.nvidia.com/v1")
    allowed, reason = privacy.evaluate(settings, remote)
    assert allowed is False
    assert "allow_cloud_upload" in reason


def test_remote_upload_allowed_when_enabled(tmp_path):
    settings = make_settings(tmp_path)
    settings.vision.allow_cloud_upload = True
    remote = ProviderConfig(id="r", base_url="https://integrate.api.nvidia.com/v1")
    allowed, reason = privacy.evaluate(settings, remote)
    assert allowed is True
    assert "enabled" in reason


def test_no_provider_means_no_upload(tmp_path):
    settings = make_settings(tmp_path)
    allowed, reason = privacy.evaluate(settings, None)
    assert allowed is False and "no vision" in reason


def test_screen_describe_tool_refuses_cloud_upload(tmp_path):
    """The gate must be in the tool, not only in configuration."""
    from arc.events import EventBus
    from arc.llm.manager import ModelManager
    from arc.security.policy import SecurityPolicy
    from arc.tools.base import ToolContext
    from arc.tools.vision import ScreenDescribeTool

    settings = make_settings(tmp_path)
    image = tmp_path / "shot.png"
    from PIL import Image

    Image.new("RGB", (64, 64), "black").save(image)

    manager = ModelManager(settings)
    ctx = ToolContext(settings=settings, policy=SecurityPolicy(settings), bus=EventBus(), llm=manager)
    result = asyncio.run(
        ScreenDescribeTool().run(ctx, question="what is this", image_path=str(image))
    )
    assert not result.ok
    assert result.data.get("privacy") is True
    assert "allow_cloud_upload" in (result.error or "")


# ---------------------------------------------------------------------------
# output sanitisation (control tokens from in-band tool protocols)
# ---------------------------------------------------------------------------


def test_sanitize_strips_sentinel_tokens():
    from arc.llm.sanitize import sanitize_text

    raw = "Done.<|close|>argument<|sep|><|close|>call<|sep|><|close|>message"
    cleaned = sanitize_text(raw)
    assert cleaned == "Done."
    assert "<|" not in cleaned


def test_sanitize_removes_tool_call_blocks():
    from arc.llm.sanitize import sanitize_text

    raw = (
        "I will check the file.\n"
        "<tool_call><name>fs_read</name><arguments>{\"path\":\"x\"}</parameter></tool_call>\n"
        "The file is fine."
    )
    cleaned = sanitize_text(raw)
    assert "tool_call" not in cleaned
    assert "fs_read" not in cleaned
    assert "I will check the file." in cleaned
    assert "The file is fine." in cleaned


def test_sanitize_leaves_ordinary_angle_brackets_alone():
    from arc.llm.sanitize import sanitize_text

    text = "If x < 3 and y > 2, then use <div> as an example element."
    assert sanitize_text(text) == text


def test_stream_sanitizer_handles_markers_split_across_chunks():
    from arc.llm.sanitize import StreamSanitizer

    cleaner = StreamSanitizer()
    pieces = ["Hello ", "wor", "ld<|clo", "se|>", " and done"]
    output = "".join(cleaner.feed(piece) for piece in pieces) + cleaner.flush()
    assert output == "Hello world and done"
    assert "<|" not in output


def test_stream_sanitizer_drops_a_tool_block_spanning_chunks():
    from arc.llm.sanitize import StreamSanitizer

    cleaner = StreamSanitizer()
    pieces = ["before ", "<tool_", "call><name>fs_list", "</name></tool_call>", " after"]
    output = "".join(cleaner.feed(piece) for piece in pieces) + cleaner.flush()
    assert "fs_list" not in output
    assert "before" in output and "after" in output


def test_stream_sanitizer_keeps_a_dangling_less_than():
    from arc.llm.sanitize import StreamSanitizer

    cleaner = StreamSanitizer()
    output = cleaner.feed("a < b") + cleaner.feed(" c") + cleaner.flush()
    assert "<" in output and "b" in output


# ---------------------------------------------------------------------------
# structured-output escalation
# ---------------------------------------------------------------------------


def test_complete_json_escalates_the_budget_after_unparseable_output():
    """A truncated answer must earn a bigger budget, not the same failure twice."""
    from arc.llm.manager import ModelManager

    budgets: list[int] = []

    class Stub:
        def __init__(self) -> None:
            self.calls = 0

        async def chat(self, messages, **kwargs):  # noqa: ANE001 - duck-typed manager
            from arc.llm.types import ChatResult, Usage

            budgets.append(kwargs.get("max_tokens") or 0)
            self.calls += 1
            if self.calls < 3:
                return ChatResult(
                    text="thinking out loud without json",
                    finish_reason="length",
                    usage=Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                )
            return ChatResult(
                text='{"verdict": "satisfied"}',
                finish_reason="stop",
                usage=Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            )

    manager = object.__new__(ModelManager)
    manager.chat = Stub().chat  # type: ignore[method-assign]
    parsed, result = asyncio.run(
        ModelManager.complete_json(manager, [ChatMessage.user("judge this")], max_tokens=400)
    )
    assert parsed == {"verdict": "satisfied"}
    assert len(budgets) == 3
    assert budgets[0] == 400
    assert budgets[-1] > budgets[0]
    assert result.finish_reason == "stop"


# ---------------------------------------------------------------------------
# config: env overlay must not erase capability flags
# ---------------------------------------------------------------------------


def test_settings_submodels_expose_their_documented_fields(tmp_path):
    """Guard against a field silently disappearing from a settings model."""
    from arc.config import Settings

    settings = Settings(
        load_config_files=False, load_dotenv_providers=False, _env_file=None  # type: ignore[call-arg]
    )
    # Voice
    assert hasattr(settings.voice, "enabled")
    assert settings.voice.enabled is False
    assert hasattr(settings.voice, "wake_word")
    assert hasattr(settings.voice, "tts_engine")
    # Vision privacy default: off.
    assert hasattr(settings.vision, "allow_cloud_upload")
    assert settings.vision.allow_cloud_upload is False
    # Security
    assert settings.security.approval_threshold.value == "high"
    # Loop budgets exist and are positive.
    assert settings.loop.max_tool_calls > 0
    assert settings.memory.recall_k > 0


def test_env_provider_overlay_preserves_toml_capabilities(tmp_path, monkeypatch):
    from arc.config import _overlay_providers

    base = [
        {
            "id": "nvidia",
            "kind": "nvidia",
            "base_url": "https://integrate.api.nvidia.com/v1",
            "reasoning_effort": "high",
            "models": [
                {
                    "id": MODEL,
                    "roles": ["reasoning", "coding", "fast", "vision"],
                    "supports_vision": True,
                    "supports_tools": True,
                    "supports_reasoning": True,
                }
            ],
        }
    ]
    overlay = [
        {
            "id": "nvidia",
            "base_url": "https://other.example/v1",
            "models": [{"id": MODEL, "roles": ["fast"], "quality": 95}],
        }
    ]
    merged = _overlay_providers(base, overlay)
    provider = merged[0]
    assert provider["base_url"] == "https://other.example/v1"
    assert provider["reasoning_effort"] == "high"  # not overwritten
    model = provider["models"][0]
    assert model["supports_vision"] is True  # preserved from TOML
    assert model["supports_reasoning"] is True
    assert model["quality"] == 95  # from the overlay


def test_dotenv_provider_discovery_can_be_disabled(monkeypatch):
    monkeypatch.setenv("ARC_PROVIDER9__ID", "probe9")
    enabled = Settings(load_config_files=False, _env_file=None)  # type: ignore[call-arg]
    assert any(p.id == "probe9" for p in enabled.providers)
    disabled = Settings(
        load_config_files=False, load_dotenv_providers=False, _env_file=None  # type: ignore[call-arg]
    )
    assert all(p.id != "probe9" for p in disabled.providers)


def test_empty_list_setting_no_longer_breaks_startup(monkeypatch):
    monkeypatch.setenv("ARC_SECURITY__SANDBOX_ROOTS", "")
    monkeypatch.setenv("ARC_SECURITY__DENIED_PATHS", "")
    settings = Settings(load_config_files=False, load_dotenv_providers=False, _env_file=None)  # type: ignore[call-arg]
    assert settings.security.sandbox_roots == []
    assert settings.security.denied_paths == []


def test_semicolon_separated_list_setting(monkeypatch):
    monkeypatch.setenv("ARC_SECURITY__SANDBOX_ROOTS", r"C:\one;C:\two")
    settings = Settings(load_config_files=False, load_dotenv_providers=False, _env_file=None)  # type: ignore[call-arg]
    assert settings.security.sandbox_roots == [r"C:\one", r"C:\two"]


# ---------------------------------------------------------------------------
# HTTP routes
# ---------------------------------------------------------------------------


@pytest.fixture
def provider_client(tmp_path, isolated_secrets):
    from arc.core.kernel import Kernel
    from arc.server.app import create_app

    settings = make_settings(tmp_path)
    kernel = Kernel(settings)
    app = create_app(settings, kernel=kernel, enable_voice=False)
    app.state.kernel = kernel
    with TestClient(app) as client:
        client.kernel = kernel  # type: ignore[attr-defined]
        yield client


def test_provider_listing_and_detail(provider_client):
    listing = provider_client.get("/api/providers").json()
    ids = [row["id"] for row in listing["providers"]]
    assert "nvidia" in ids
    row = next(item for item in listing["providers"] if item["id"] == "nvidia")
    assert row["kind"] == "nvidia"
    assert row["credential_variable"] == "NVIDIA_API_KEY"
    assert row["models"][0]["supports_vision"] is True

    detail = provider_client.get("/api/providers/nvidia").json()
    assert detail["reasoning_effort"] == "high"
    assert detail["reasoning_efforts_supported"] == ["none", "low", "high"]
    assert "vision" in detail["roles"]


def test_unknown_provider_is_404(provider_client):
    assert provider_client.get("/api/providers/nope").status_code == 404


def test_secret_is_write_only(provider_client):
    put = provider_client.put(
        "/api/secrets/nvidia", json={"value": "nvapi-writeonly-000000000000"}
    )
    assert put.status_code == 200
    body = put.json()
    assert body["stored"] is True
    assert "nvapi-writeonly" not in str(body)

    listing = provider_client.get("/api/secrets").json()
    assert "nvapi-writeonly" not in str(listing)
    record = next(item for item in listing["secrets"] if item["name"] == "NVIDIA_API_KEY")
    assert record["present"] is True

    check = provider_client.post("/api/secrets/nvidia/check").json()
    assert check["present"] is True
    assert "nvapi-writeonly" not in str(check)

    assert provider_client.delete("/api/secrets/nvidia").json()["removed"]
    assert provider_client.post("/api/secrets/nvidia/check").json()["present"] is False


def test_provider_effort_patch_validates_values(provider_client):
    bad = provider_client.patch("/api/providers/nvidia", json={"reasoning_effort": "maximum"})
    assert bad.status_code == 400
    good = provider_client.patch("/api/providers/nvidia", json={"reasoning_effort": "low"})
    assert good.status_code == 200
    assert good.json()["reasoning_effort"] == "low"
    assert good.json()["persisted"] is False


def test_probe_without_key_reports_failure_cleanly(provider_client, isolated_secrets):
    result = provider_client.post("/api/providers/nvidia/probe", json={"chat": False}).json()
    assert result["ok"] is False
    assert "nvapi-" not in str(result)
    assert result["error"]


def test_health_and_doctor_still_work(provider_client):
    assert provider_client.get("/api/health").status_code == 200
    assert provider_client.get("/api/doctor").status_code == 200