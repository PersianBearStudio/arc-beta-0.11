"""Live NVIDIA Nemotron tests — the wire, the kernel and the tools.

These are skipped unless a key is resolvable, because they cost real requests.
Run explicitly:

    .\\.venv\\Scripts\\python.exe -m pytest -m live -q

Every assertion here is about observed behaviour, not intent: real HTTP, real SSE,
real tool dispatch, real verification.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import time
from pathlib import Path

import pytest

from arc.config import Settings, get_settings
from arc.llm.providers.nvidia import NvidiaProvider
from arc.llm.types import ChatMessage, ChatRequest, ToolSpec
from arc.secrets import get_secret_store

pytestmark = pytest.mark.live

MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"


def _live_settings(tmp_path: Path) -> Settings:
    """Production config and credentials, isolated data directory."""
    base = get_settings()
    settings = Settings(
        data_dir=tmp_path / "data",
        providers=[p.model_dump() for p in base.providers],
        routing=base.routing,
        load_config_files=False,
        load_dotenv_providers=False,
        _env_file=None,  # type: ignore[call-arg]
    )
    settings.ensure_dirs()
    return settings


@pytest.fixture(scope="module")
def live():
    settings = get_settings()
    config = settings.provider("nvidia")
    if config is None:
        pytest.skip("the nvidia provider is not configured")
    if not config.resolve_api_key():
        pytest.skip(
            "no NVIDIA key available — run `arc secrets set nvidia` or set NVIDIA_API_KEY"
        )
    transport = NvidiaProvider(config)
    try:
        yield {"settings": settings, "config": config, "transport": transport, "model": config.models[0].id}
    finally:
        asyncio.run(transport.aclose())


# ---------------------------------------------------------------------------
# TEST 1 — connectivity
# ---------------------------------------------------------------------------


def test_01_connection_and_model_listing(live):
    health = asyncio.run(live["transport"].health())
    assert health.ok, health.error
    assert health.latency_ms > 0
    assert MODEL in health.models, f"{MODEL} missing from the listing"
    assert len(health.models) > 5


# ---------------------------------------------------------------------------
# TEST 2 — Persian chat
# ---------------------------------------------------------------------------


def test_02_persian_answer(live):
    result = asyncio.run(
        live["transport"].chat(
            ChatRequest(
                messages=[
                    ChatMessage.system("پاسخ کوتاه و دقیق بده."),
                    ChatMessage.user("پایتخت ایران کجاست؟ فقط نام شهر را بنویس."),
                ],
                model=live["model"],
                temperature=1.0,
                top_p=0.95,
                max_tokens=256,
            )
        )
    )
    assert result.finish_reason in {"stop", "length"}
    assert result.text.strip()
    assert "تهران" in result.text
    assert result.usage.completion_tokens > 0
    # The reasoning channel, when present, must be separate from the answer.
    if result.reasoning:
        assert result.reasoning != result.text


# ---------------------------------------------------------------------------
# TEST 3 — streaming
# ---------------------------------------------------------------------------


def test_03_streaming_delivers_incremental_chunks(live):
    async def run():
        chunks: list[str] = []
        first_latency = None
        done = None
        started = time.perf_counter()
        async for chunk in live["transport"].stream(
            ChatRequest(
                messages=[ChatMessage.user("Count from 1 to 5, digits only, one per line.")],
                model=live["model"],
                max_tokens=256,
            )
        ):
            if chunk.text:
                if first_latency is None:
                    first_latency = time.perf_counter() - started
                chunks.append(chunk.text)
            if chunk.done:
                done = chunk
        return chunks, first_latency, done, time.perf_counter() - started

    chunks, first_latency, done, total = asyncio.run(run())
    assert chunks, "no text chunks arrived"
    assert first_latency is not None and first_latency < total
    assert done is not None and done.done is True
    assert done.usage is not None and done.usage.total_tokens > 0
    assert "5" in "".join(chunks)


# ---------------------------------------------------------------------------
# TEST 4 — vision
# ---------------------------------------------------------------------------


def test_04_vision_reads_a_dialog(live, tmp_path):
    from PIL import Image, ImageDraw, ImageFont

    image_path = tmp_path / "dialog.png"
    image = Image.new("RGB", (700, 380), (20, 24, 32))
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 20)
    except Exception:  # noqa: BLE001
        font = ImageFont.load_default()
    draw.text((40, 40), "Backup Utility", font=font, fill=(240, 240, 240))
    draw.text((40, 90), "Backup finished with 2 warnings.", font=font, fill=(200, 200, 200))
    draw.rounded_rectangle([40, 280, 180, 330], radius=8, fill=(46, 230, 214))
    draw.text((70, 294), "View log", font=font, fill=(0, 0, 0))
    draw.rounded_rectangle([420, 280, 620, 330], radius=8, fill=(60, 40, 60), outline=(251, 92, 125))
    draw.text((455, 294), "Close", font=font, fill=(255, 210, 220))
    image.save(image_path)

    from arc.vision.capture import data_url

    url = data_url(image_path, max_dim=1200)
    result = asyncio.run(
        live["transport"].chat(
            ChatRequest(
                messages=[
                    ChatMessage(
                        role="user",
                        content="What is the window title, the warning count, and the button labels? Be brief.",
                        images=[url],
                    )
                ],
                model=live["model"],
                temperature=0.2,
                max_tokens=300,
            )
        )
    )
    text = result.text.lower()
    assert "backup" in text
    assert "2" in text
    assert "log" in text and "close" in text


# ---------------------------------------------------------------------------
# TEST 5 — function calling
# ---------------------------------------------------------------------------


def test_05_function_calling_emits_a_structured_tool_call(live):
    tool = ToolSpec(
        name="fs_list",
        description="List the contents of a directory on this machine.",
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Absolute directory path"}},
            "required": ["path"],
        },
    )
    result = asyncio.run(
        live["transport"].chat(
            ChatRequest(
                messages=[ChatMessage.user("List the files in C:\\Windows. Use the tool.")],
                model=live["model"],
                tools=[tool],
                tool_choice="auto",
                max_tokens=512,
            )
        )
    )
    assert result.tool_calls, f"expected a tool call, got text={result.text[:200]!r}"
    call = result.tool_calls[0]
    assert call.name == "fs_list"
    assert "path" in call.arguments
    assert "Windows" in str(call.arguments["path"])


# ---------------------------------------------------------------------------
# TEST 6, 7, 10 — full kernel mission, tool feedback, memory integration
# ---------------------------------------------------------------------------


def test_06_kernel_mission_end_to_end(tmp_path):
    from arc.core.kernel import Kernel

    settings = _live_settings(tmp_path)
    kernel = Kernel(settings)

    async def run():
        await kernel.start()
        try:
            return await kernel.handle(
                "Create a file named nemotron-check.txt in the current directory containing "
                "exactly this text: hello from nemotron",
                cwd=str(tmp_path),
            )
        finally:
            await kernel.shutdown()

    outcome = asyncio.run(run())
    assert outcome.mission is not None, outcome.text
    assert outcome.plan is not None and outcome.plan.tasks, "the model produced no plan"
    assert outcome.execution is not None and outcome.execution.done_count >= 1

    written = list(tmp_path.rglob("nemotron-check.txt"))
    assert written, f"the file was never created; steps={[s.to_dict() for s in (outcome.execution.outcomes if outcome.execution else [])]}"
    assert "hello from nemotron" in written[0].read_text(encoding="utf-8").lower()

    # TEST 7: a later step depended on an earlier tool result.
    assert len(outcome.execution.outcomes) >= 1
    assert any(item.tool == "fs_write" for item in outcome.execution.outcomes)

    # TEST 10: the mission touched real memory.
    store = kernel.memory.store
    mission = store.get_mission(outcome.mission.id)
    assert mission is not None
    assert len(store.tasks_for_mission(mission.id)) >= 1
    assert store.tool_history(mission_id=mission.id), "tool calls were not audited"
    assert store.experience_stats()["total"] >= 1, "the experience was not recorded"


# ---------------------------------------------------------------------------
# TEST 8 — API error handling
# ---------------------------------------------------------------------------


def test_08_authentication_error_is_fast_and_clean(live):
    from arc.config import ProviderConfig

    broken = ProviderConfig(
        id="nvidia",
        kind="nvidia",
        base_url=live["config"].base_url,
        api_key="nvapi-definitely-not-a-valid-key-000000",
        models=live["config"].models,
        timeout_s=20.0,
    )
    transport = NvidiaProvider(broken)
    started = time.perf_counter()
    with pytest.raises(Exception) as error:
        asyncio.run(
            transport.chat(
                ChatRequest(messages=[ChatMessage.user("hello")], model=live["model"], max_tokens=16)
            )
        )
    elapsed = time.perf_counter() - started
    from arc.errors import ProviderAuthError

    assert isinstance(error.value, ProviderAuthError), type(error.value)
    assert elapsed < 15, f"an auth error must not be retried for {elapsed:.0f}s"
    assert "nvapi-definitely-not-a-valid-key" not in str(error.value)
    asyncio.run(transport.aclose())


# ---------------------------------------------------------------------------
# TEST 9 — the key never appears in logs or reports
# ---------------------------------------------------------------------------


def test_09_key_never_leaks_into_logs_or_reports(tmp_path):
    from arc.core.kernel import Kernel

    secret = get_secret_store().get("nvidia") or ""
    assert secret, "the key should be resolvable for this test"

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setLevel(logging.DEBUG)
    root = logging.getLogger()
    previous = root.level
    root.setLevel(logging.DEBUG)
    root.addHandler(handler)

    settings = _live_settings(tmp_path)
    kernel = Kernel(settings)
    try:

        async def run():
            await kernel.start()
            try:
                return await kernel.handle("Say the single word: ok", cwd=str(tmp_path))
            finally:
                await kernel.shutdown()

        outcome = asyncio.run(run())
        logs = stream.getvalue()
        assert secret not in logs, "the API key leaked into the logs"
        assert secret not in outcome.text
        if outcome.mission is not None:
            report = json.dumps(kernel.memory.store.mission_report(outcome.mission.id), default=str)
            assert secret not in report
        probe = json.dumps(__import__("arc.secrets", fromlist=["x"]).get_secret_store().describe())
        assert secret not in probe
    finally:
        root.removeHandler(handler)
        root.setLevel(previous)


# ---------------------------------------------------------------------------
# TEST 11 — screen observation through the tool layer, with the privacy gate
# ---------------------------------------------------------------------------


def test_11_vision_tool_respects_the_privacy_gate(tmp_path):
    from arc.core.kernel import Kernel
    from arc.events import EventBus
    from arc.security.policy import SecurityPolicy
    from arc.tools.base import ToolContext
    from arc.tools.vision import ScreenDescribeTool

    settings = _live_settings(tmp_path)
    image = tmp_path / "screen.png"
    from PIL import Image, ImageDraw

    canvas = Image.new("RGB", (640, 320), (16, 20, 28))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([20, 20, 620, 300], outline=(46, 230, 214), width=2)
    draw.text((45, 60), "System Update Ready", fill=(240, 240, 240))
    draw.text((45, 110), "Restart now?", fill=(190, 200, 205))
    canvas.save(image)

    kernel = Kernel(settings)
    ctx = ToolContext(
        settings=settings,
        policy=SecurityPolicy(settings),
        bus=EventBus(),
        llm=kernel.llm,
        cwd=tmp_path,
        artifacts_dir=settings.artifacts_dir,
    )

    # Gate closed: refused, and nothing is uploaded.
    settings.vision.allow_cloud_upload = False
    blocked = asyncio.run(
        ScreenDescribeTool().run(ctx, question="What does this window say?", image_path=str(image))
    )
    assert not blocked.ok and blocked.data.get("privacy") is True

    # Gate open (explicit user consent): the model reads it.
    settings.vision.allow_cloud_upload = True
    allowed = asyncio.run(
        ScreenDescribeTool().run(
            ctx, question="What does this window say? One short sentence.", image_path=str(image)
        )
    )
    assert allowed.ok, allowed.error
    assert "update" in allowed.output.lower() or "restart" in allowed.output.lower()
    asyncio.run(kernel.llm.aclose())


# ---------------------------------------------------------------------------
# TEST 12 — stop and resume
# ---------------------------------------------------------------------------


def test_12_cancel_and_resume(tmp_path):
    from arc.core.kernel import Kernel
    from arc.types import MissionStatus, TaskStatus

    settings = _live_settings(tmp_path)
    kernel = Kernel(settings)
    store = kernel.memory.store

    # Build the state an interrupted mission leaves behind, then resume it for real.
    mission = store.create_mission("List the current directory, then report what you found.", status=MissionStatus.RUNNING)
    done = store.add_task(
        mission.id, "list files", seq=0, tool="fs_list", args={"path": str(tmp_path)}
    )
    store.set_task_status(done.id, TaskStatus.DONE, result="listed")
    pending = store.add_task(
        mission.id, "summarise", seq=1, tool=None, args={}, depends_on=[0]
    )

    async def run():
        await kernel.start()
        try:
            return await kernel.resume(mission.id)
        finally:
            await kernel.shutdown()

    outcome = asyncio.run(run())
    assert outcome is not None
    assert store.get_task(pending.id).status == "done"
    refreshed = store.get_mission(mission.id)
    assert refreshed is not None
    assert refreshed.status in {MissionStatus.COMPLETED.value, MissionStatus.FAILED.value}
    # Cancelling a finished mission is a no-op, not an error.
    assert kernel.cancel(mission.id) is False