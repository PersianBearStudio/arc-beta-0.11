"""End-to-end kernel tests.

The full loop runs for real: observation, understanding, planning, the tool
registry with policy enforcement, SQLite persistence, verification, and the
learning record. Only the remote model is scripted.
"""

from __future__ import annotations

import asyncio

from scripted_provider import ScriptedProvider

from arc.config import Settings
from arc.core.kernel import Kernel
from arc.llm.manager import ModelManager
from arc.memory import open_memory
from arc.types import MissionStatus, Risk, TaskStatus


def build_settings(tmp_path) -> Settings:
    settings = Settings(
        data_dir=tmp_path / "data",
        providers=[
            {
                "id": "stub",
                "label": "Stub",
                "base_url": "http://stub.invalid/v1",
                "api_key": "x",
                "models": [
                    {
                        "id": "stub-model",
                        "roles": ["reasoning", "coding", "fast", "vision"],
                        "supports_tools": True,
                        "supports_vision": True,
                        "context_window": 32_768,
                    }
                ],
            }
        ],
        routing={},
        load_dotenv_providers=False,
        load_config_files=False,
        _env_file=None,  # type: ignore[call-arg]
    )
    settings.ensure_dirs()
    return settings


def build_kernel(tmp_path, *, approvals=None, threshold: Risk = Risk.CRITICAL, adaptive: bool = False):
    settings = build_settings(tmp_path)
    # Tests that are not about approvals should not be blocked by them; the
    # approval gate itself is covered by dedicated tests.
    settings.security.approval_threshold = threshold
    # These tests assert the plan-graph executor (plan tasks persisted with their
    # dependencies, verdicts per mission). The adaptive loop is covered on its own.
    settings.loop.adaptive_planning = adaptive
    provider = ScriptedProvider(settings.providers[0])
    llm = ModelManager(settings, providers={"stub": provider})
    memory = open_memory(settings)
    kernel = Kernel(
        settings,
        memory=memory,
        llm=llm,
        approvals=approvals,
    )
    return kernel, provider, settings


# ---------------------------------------------------------------------------
# conversational turn
# ---------------------------------------------------------------------------


def test_conversational_turn_does_not_create_a_mission(tmp_path):
    kernel, provider, _ = build_kernel(tmp_path)

    async def go():
        await kernel.start()
        return await kernel.handle("hello there")

    outcome = asyncio.run(go())
    assert outcome.intent.kind.value == "chat"
    assert outcome.text
    assert outcome.mission is None
    assert kernel.memory.store.list_missions() == []


def test_messages_are_persisted(tmp_path):
    kernel, _, _ = build_kernel(tmp_path)

    async def go():
        outcome = await kernel.handle("hello there")
        return outcome

    outcome = asyncio.run(go())
    messages = kernel.memory.store.messages(outcome.session_id)
    assert [m.role for m in messages] == ["user", "assistant"]
    assert messages[1].content == outcome.text


# ---------------------------------------------------------------------------
# full mission
# ---------------------------------------------------------------------------


def test_mission_runs_all_phases_and_persists(tmp_path):
    kernel, provider, _ = build_kernel(tmp_path)

    async def go():
        await kernel.start()
        return await kernel.handle("please write arc-test-output.txt", cwd=str(tmp_path))

    outcome = asyncio.run(go())

    assert outcome.mission is not None
    assert outcome.plan is not None and len(outcome.plan.tasks) == 2
    assert outcome.execution is not None
    assert outcome.execution.done_count == 2
    assert outcome.verdict is not None and outcome.verdict.satisfied
    assert outcome.ok is True

    # phase trace must cover the whole loop
    for phase in ("observe", "understand", "plan", "execute", "verify", "learn"):
        assert phase in outcome.phase_trace

    # mission persisted as completed
    mission = kernel.memory.store.get_mission(outcome.mission.id)
    assert mission.status == MissionStatus.COMPLETED.value
    assert mission.finished_at is not None

    # tasks persisted and marked done
    tasks = kernel.memory.store.tasks_for_mission(mission.id)
    assert len(tasks) == 2
    assert all(task.status == TaskStatus.DONE.value for task in tasks)
    assert tasks[1].depends_on == [0]

    # the file really exists on disk
    target = tmp_path / "arc-test-output.txt"
    assert target.exists()
    assert target.read_text(encoding="utf-8") == "hello from arc"

    # audit trail recorded both tool calls
    history = kernel.memory.store.tool_history(mission_id=mission.id)
    assert {record.tool for record in history} == {"system_info", "fs_write"}


def test_adaptive_loop_decides_its_own_steps(tmp_path):
    """The default runtime asks the model for each next action instead of running a fixed graph."""
    kernel, _, _ = build_kernel(tmp_path, adaptive=True)

    async def go():
        return await kernel.handle("please write adaptive.txt", cwd=str(tmp_path))

    outcome = asyncio.run(go())
    assert outcome.ok is True
    assert outcome.execution is not None
    assert "fs_write" in [step.tool for step in outcome.execution.outcomes]
    assert (tmp_path / "adaptive.txt").read_text(encoding="utf-8") == "hello from arc"


def test_mission_records_a_learning_experience(tmp_path):
    kernel, _, _ = build_kernel(tmp_path)

    async def go():
        return await kernel.handle("please write learned.txt")

    outcome = asyncio.run(go())
    assert outcome.mission is not None
    experiences = kernel.memory.store.successful_experiences()
    assert experiences, "a successful mission must be recorded for strategy reuse"
    assert "fs_write" in experiences[0].tools
    assert experiences[0].mission_id == outcome.mission.id


def test_learning_reuses_strategy_on_a_similar_goal(tmp_path):
    kernel, provider, _ = build_kernel(tmp_path)

    async def go():
        first = await kernel.handle("please write alpha.txt", cwd=str(tmp_path))
        second = await kernel.handle("please write alpha.txt", cwd=str(tmp_path))
        return first, second

    first, second = asyncio.run(go())
    assert first.ok and second.ok
    # The planner prompt for the second mission must carry the learned strategy.
    planning_calls = [call for call in provider.calls if "planning a mission" in call["system"]]
    assert len(planning_calls) >= 2
    assert "Strategies that worked" in planning_calls[1]["user"]


# ---------------------------------------------------------------------------
# failure paths
# ---------------------------------------------------------------------------


def test_invalid_plan_is_rejected_and_reported(tmp_path):
    kernel, provider, _ = build_kernel(tmp_path)
    provider.plan_payload = {
        "rationale": "use a tool that does not exist",
        "success_criteria": "n/a",
        "tasks": [
            {
                "title": "Impossible",
                "tool": "teleport_files",
                "args": {},
                "depends_on": [],
            }
        ],
    }

    async def go():
        return await kernel.handle("please create something impossible", cwd=str(tmp_path))

    outcome = asyncio.run(go())
    assert outcome.mission is not None
    assert outcome.error
    assert not outcome.ok
    mission = kernel.memory.store.get_mission(outcome.mission.id)
    assert mission.status == MissionStatus.FAILED.value


def test_failed_tool_marks_mission_failed(tmp_path):
    kernel, provider, _ = build_kernel(tmp_path)
    provider.plan_payload = {
        "rationale": "read a file that does not exist",
        "success_criteria": "file content returned",
        "tasks": [
            {
                "title": "Read missing file",
                "tool": "fs_read",
                "args": {"path": "definitely-missing.txt"},
                "depends_on": [],
            }
        ],
    }
    provider.verdict_payload = {"verdict": "failed", "reason": "the file could not be read", "evidence": []}

    async def go():
        return await kernel.handle("please read definitely-missing.txt", cwd=str(tmp_path))

    outcome = asyncio.run(go())
    assert outcome.verdict is not None
    assert not outcome.verdict.satisfied
    assert not outcome.ok
    assert kernel.memory.store.recurring_errors(min_occurrences=1)


def test_hallucinated_tool_name_is_rejected_by_the_registry(tmp_path):
    kernel, _, _ = build_kernel(tmp_path)

    async def go():
        return await kernel.registry.invoke("teleport_files", {})

    result = asyncio.run(go())
    assert not result.ok
    assert "unknown tool" in result.error


def test_approval_denial_skips_the_step(tmp_path):
    """A HIGH-risk step must not run when no approver answers."""
    kernel, provider, settings = build_kernel(tmp_path, threshold=Risk.MEDIUM)
    # Rebuild policy so the new threshold is in force.
    from arc.security.policy import SecurityPolicy

    kernel.policy = SecurityPolicy(settings)
    kernel.registry.policy = kernel.policy
    provider.plan_payload = {
        "rationale": "delete something",
        "success_criteria": "file deleted",
        "tasks": [
            {
                "title": "Delete a file",
                "tool": "fs_delete",
                "args": {"paths": ["arvan.txt"], "confirm": True},
                "depends_on": [],
            }
        ],
    }

    async def go():
        return await kernel.handle("please delete arvan.txt", cwd=str(tmp_path))

    outcome = asyncio.run(go())
    assert outcome.execution is not None
    assert outcome.execution.failed_count == 1
    assert not outcome.ok


# ---------------------------------------------------------------------------
# control
# ---------------------------------------------------------------------------


def test_cancel_stops_a_running_mission(tmp_path):
    kernel, provider, _ = build_kernel(tmp_path)
    provider.plan_payload = {
        "rationale": "many steps",
        "success_criteria": "all done",
        "tasks": [
            {"title": f"step {index}", "tool": "system_info", "args": {"section": "os"}, "depends_on": []}
            for index in range(6)
        ],
    }
    provider.verdict_payload = {"verdict": "failed", "reason": "cancelled", "evidence": []}

    async def go():
        await kernel.start()
        task = asyncio.create_task(kernel.handle("please run many steps", cwd=str(tmp_path)))
        for _ in range(400):
            if kernel._cancel_events:
                for mission_id in list(kernel._cancel_events):
                    kernel.cancel(mission_id)
                break
            await asyncio.sleep(0.005)
        return await task

    outcome = asyncio.run(go())
    assert outcome.mission is not None
    assert not outcome.ok


def test_resume_continues_unfinished_tasks(tmp_path):
    kernel, provider, _ = build_kernel(tmp_path)
    store = kernel.memory.store
    mission = store.create_mission("resume me", status=MissionStatus.RUNNING)
    done = store.add_task(mission.id, "already done", tool="system_info", args={"section": "os"}, seq=0)
    store.set_task_status(done.id, TaskStatus.DONE, result="ok")
    pending = store.add_task(mission.id, "still pending", tool="system_info", args={"section": "os"}, seq=1)
    provider.verdict_payload = {"verdict": "satisfied", "reason": "resumed fine", "evidence": ["ok"]}

    async def go():
        return await kernel.resume(mission.id)

    outcome = asyncio.run(go())
    assert outcome is not None
    assert store.get_task(pending.id).status == TaskStatus.DONE.value
    refreshed = store.get_mission(mission.id)
    assert refreshed.status == MissionStatus.COMPLETED.value


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------


def test_status_and_capabilities_are_reported(tmp_path):
    kernel, _, _ = build_kernel(tmp_path)
    status = kernel.status()
    assert status["tools"] > 20
    assert status["providers"] == ["stub"]
    assert status["memory"]["mode"] in {"local-hash", "provider"}

    report = kernel.capability_report()
    assert "capabilities" in report
    assert report["capabilities"]["model"]["state"] in {"ready", "unverified"}


# ---------------------------------------------------------------------------
# transcript fidelity: persisted answers, visible traces, per-chat memory
# ---------------------------------------------------------------------------


def test_mission_answer_is_persisted_with_a_visible_trace(tmp_path):
    """A mission reply must survive a reload, together with what it did.

    Before this, mission answers existed only as live events: reloading the
    transcript made them vanish, which looked like messages "jumping".
    """
    kernel, _, _ = build_kernel(tmp_path)

    async def go():
        return await kernel.handle("please write trace-check.txt", cwd=str(tmp_path))

    outcome = asyncio.run(go())
    messages = kernel.memory.store.messages(outcome.session_id)
    assert [m.role for m in messages] == ["user", "assistant"]

    assistant = messages[-1]
    assert assistant.content.strip()
    trace = (assistant.meta or {}).get("trace")
    assert trace, "the assistant message must carry its trace"

    assert "plan" in trace and "execute" in trace["phases"]
    assert trace["steps"], "tool steps must be recorded"
    assert any(step["tool"] == "fs_write" for step in trace["steps"])
    assert trace["verdict"]["kind"] == "satisfied"
    assert trace["usage"]["out"] > 0


def test_each_conversation_builds_its_own_memory(tmp_path):
    kernel, _, _ = build_kernel(tmp_path)

    async def go():
        first = await kernel.handle("please write alpha.txt", cwd=str(tmp_path))
        second = await kernel.handle(
            "please write beta.txt", session_id=first.session_id, cwd=str(tmp_path)
        )
        # The summary runs in the background; give it a beat inside this loop.
        for _ in range(40):
            await asyncio.sleep(0.05)
            session = kernel.memory.store.get_session(second.session_id)
            if session and session.summary:
                break
        return first, second

    first, second = asyncio.run(go())
    assert first.session_id == second.session_id

    session = kernel.memory.store.get_session(second.session_id)
    assert session is not None
    assert session.summary.strip(), "the conversation should summarise itself"

    # The summary is also stored as a note scoped to this conversation only.
    scoped = kernel.memory.store.list_notes(scope=f"session:{session.id}", limit=10)
    assert scoped, "a session-scoped memory note must exist"
    assert all(note.scope == f"session:{session.id}" for note in scoped)
