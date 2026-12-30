"""Proactivity tests: phrase parsing, durability, firing, notifications and recovery.

The scheduler is exercised for real: jobs are created in a real SQLite file, the due
query is driven with explicit timestamps, and a firing runs a real kernel turn with the
scripted provider.
"""

from __future__ import annotations

import asyncio
import time

import pytest
from scripted_provider import ScriptedProvider

from arc.config import Settings
from arc.core.kernel import Kernel
from arc.llm.manager import ModelManager
from arc.memory import open_memory
from arc.memory.schema import SCHEMA_VERSION
from arc.schedule import compute_next, parse_when
from arc.types import MissionStatus, Risk


def build_kernel(tmp_path, *, threshold: Risk = Risk.CRITICAL):
    settings = Settings(
        data_dir=tmp_path / "data",
        providers=[
            {
                "id": "stub",
                "base_url": "http://stub.invalid/v1",
                "api_key": "x",
                "models": [
                    {
                        "id": "stub-model",
                        "roles": ["reasoning", "coding", "fast", "vision"],
                        "supports_tools": True,
                        "supports_vision": True,
                    }
                ],
            }
        ],
        routing={},
        load_dotenv_providers=False,
        load_config_files=False,
        _env_file=None,  # type: ignore[call-arg]
    )
    settings.security.approval_threshold = threshold
    settings.loop.adaptive_planning = False
    settings.ensure_dirs()
    provider = ScriptedProvider(settings.providers[0])
    llm = ModelManager(settings, providers={"stub": provider})
    memory = open_memory(settings)
    return Kernel(settings, memory=memory, llm=llm), provider


# ---------------------------------------------------------------------------
# phrase parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "phrase,kind,expected",
    [
        ("every 30m", "interval", {"seconds": 1800}),
        ("every 2h", "interval", {"seconds": 7200}),
        ("هر ۱۵ دقیقه", "interval", {"seconds": 900}),
        ("every 45s", "interval", {"seconds": 45}),
        ("daily 09:30", "daily", {"at": "09:30"}),
        ("هر روز 7:05", "daily", {"at": "07:05"}),
        ("in 15m", "once", {"seconds": 900}),
        ("بعد از 10 دقیقه", "once", {"seconds": 600}),
    ],
)
def test_when_phrases_are_understood(phrase, kind, expected):
    parsed = parse_when(phrase)
    assert parsed is not None, phrase
    assert parsed.kind == kind
    for key, value in expected.items():
        assert parsed.spec[key] == value


def test_watch_phrase_captures_the_path():
    parsed = parse_when(r"watch C:\Users\me\Downloads")
    assert parsed is not None
    assert parsed.kind == "watch"
    assert parsed.spec["path"] == r"C:\Users\me\Downloads"


def test_unreadable_phrase_returns_none():
    assert parse_when("whenever you feel like it") is None
    assert parse_when("") is None


def test_compute_next_is_in_the_future():
    now = time.time()
    assert compute_next("interval", {"seconds": 60}, now) == pytest.approx(now + 60)
    assert compute_next("once", {"seconds": 30}, now) == pytest.approx(now + 30)
    daily = compute_next("daily", {"at": "23:59"}, now)
    assert daily is not None and daily > now


def test_daily_schedule_rolls_to_tomorrow_when_past():
    now = time.time()
    # A time already gone today must fire tomorrow, not immediately.
    past = time.strftime("%H:%M", time.localtime(now - 3600))
    nxt = compute_next("daily", {"at": past}, now)
    assert nxt is not None and nxt > now + 60


# ---------------------------------------------------------------------------
# storage and lifecycle
# ---------------------------------------------------------------------------


def test_schedules_survive_a_reopen(tmp_path):
    kernel, _ = build_kernel(tmp_path)
    created = kernel.scheduler.create(
        name="tidy", prompt="tidy downloads", kind="interval", spec={"seconds": 900}
    )
    kernel.memory.store.close()

    reopened = open_memory(kernel.settings)
    try:
        schedule = reopened.store.get_schedule(created.id)
        assert schedule is not None
        assert schedule.name == "tidy"
        assert schedule.spec["seconds"] == 900
        assert schedule.next_run_at is not None
        assert reopened.store.stats()["schema_version"] == SCHEMA_VERSION
    finally:
        reopened.store.close()


def test_due_query_respects_time_and_enabled(tmp_path):
    kernel, _ = build_kernel(tmp_path)
    store = kernel.memory.store
    past = store.add_schedule("past", "p", next_run_at=time.time() - 10)
    future = store.add_schedule("future", "f", next_run_at=time.time() + 3600)
    off = store.add_schedule("off", "o", next_run_at=time.time() - 10, enabled=False)

    due = {schedule.id for schedule in store.due_schedules()}
    assert past.id in due
    assert future.id not in due
    assert off.id not in due


def test_disabling_clears_the_next_run(tmp_path):
    kernel, _ = build_kernel(tmp_path)
    schedule = kernel.scheduler.create(
        name="x", prompt="p", kind="interval", spec={"seconds": 600}
    )
    paused = kernel.scheduler.set_enabled(schedule.id, False)
    assert paused is not None and paused.enabled == 0 and paused.next_run_at is None
    resumed = kernel.scheduler.set_enabled(schedule.id, True)
    assert resumed is not None and resumed.enabled == 1 and resumed.next_run_at is not None


# ---------------------------------------------------------------------------
# firing — a real kernel turn with a notification
# ---------------------------------------------------------------------------


def test_firing_runs_a_turn_and_notifies(tmp_path):
    kernel, _ = build_kernel(tmp_path)

    async def go():
        await kernel.start()
        try:
            schedule = kernel.scheduler.create(
                name="happy path",
                prompt="please write scheduled.txt",
                kind="interval",
                spec={"seconds": 3600},
                cwd=str(tmp_path),
            )
            result = await kernel.scheduler.run_now(schedule.id)
            return schedule, result
        finally:
            await kernel.shutdown()

    schedule, result = asyncio.run(go())
    assert result["ok"] is True, result

    store = kernel.memory.store
    refreshed = store.get_schedule(schedule.id)
    assert refreshed is not None
    assert refreshed.run_count == 1
    assert refreshed.last_status == "ok"
    assert refreshed.next_run_at is not None

    # The scheduled run behaved like any other turn: a session, a mission, a file.
    assert result["session_id"]
    messages = store.messages(result["session_id"])
    assert [m.role for m in messages][:2] == ["user", "assistant"]
    assert (tmp_path / "scheduled.txt").exists()

    notifications = store.list_notifications()
    assert notifications, "a firing must leave a notification"
    assert notifications[0].schedule_id == schedule.id
    assert notifications[0].title == "happy path"
    assert store.unread_notification_count() >= 1


def test_once_schedule_does_not_recur(tmp_path):
    kernel, _ = build_kernel(tmp_path)

    async def go():
        schedule = kernel.scheduler.create(
            name="one shot", prompt="say hi", kind="once", spec={"seconds": 5}
        )
        await kernel.scheduler.run_now(schedule.id)
        return schedule

    schedule = asyncio.run(go())
    refreshed = kernel.memory.store.get_schedule(schedule.id)
    assert refreshed is not None
    assert refreshed.next_run_at is None, "a one-shot must not be rescheduled"
    assert refreshed.run_count == 1


def test_watch_schedule_only_fires_on_change(tmp_path):
    watched = tmp_path / "watched"
    watched.mkdir()
    target = watched / "file.txt"
    target.write_text("one", encoding="utf-8")

    kernel, _ = build_kernel(tmp_path)
    schedule = kernel.scheduler.create(
        name="watcher", prompt="look", kind="watch", spec={"path": str(watched), "seconds": 30}
    )

    async def first_probe() -> bool:
        # Baseline observation must not fire.
        return await kernel.scheduler._should_fire(schedule)

    assert asyncio.run(first_probe()) is False

    target.write_text("two", encoding="utf-8")
    import os

    os.utime(target, (time.time() + 5, time.time() + 5))

    async def second_probe() -> bool:
        return await kernel.scheduler._should_fire(schedule)

    assert asyncio.run(second_probe()) is True


def test_notifications_mark_read_and_clear(tmp_path):
    kernel, _ = build_kernel(tmp_path)
    store = kernel.memory.store
    first = store.add_notification("a", "1")
    store.add_notification("b", "2", urgency="high")
    assert store.unread_notification_count() == 2

    store.mark_notification_read(first.id)
    assert store.unread_notification_count() == 1

    assert store.mark_all_notifications_read() == 1
    assert store.unread_notification_count() == 0
    assert len(store.list_notifications()) == 2
    store.delete_notification(first.id)
    assert len(store.list_notifications()) == 1


# ---------------------------------------------------------------------------
# crash recovery
# ---------------------------------------------------------------------------


def test_interrupted_missions_are_paused_on_start(tmp_path):
    kernel, _ = build_kernel(tmp_path)
    store = kernel.memory.store

    # A mission from a process that no longer exists.
    stale = store.create_mission("interrupted work", status=MissionStatus.RUNNING)
    store.add_task(stale.id, "step one", seq=0)
    finished = store.create_mission("already done", status=MissionStatus.COMPLETED)

    reconciled = kernel.reconcile_orphans()
    assert reconciled >= 1
    assert store.get_mission(stale.id).status == MissionStatus.PAUSED.value
    assert "resume" in (store.get_mission(stale.id).error or "")
    # Terminal missions are untouched.
    assert store.get_mission(finished.id).status == MissionStatus.COMPLETED.value
    # Nothing claims to be running; paused-and-resumable is the honest state.
    assert all(
        mission.status != MissionStatus.RUNNING.value for mission in store.unfinished_missions()
    )


def test_expired_approvals_are_closed_on_start(tmp_path):
    kernel, _ = build_kernel(tmp_path)
    store = kernel.memory.store
    request = store.create_approval(
        "fs_delete", Risk.HIGH, "delete something", expires_at=time.time() - 60
    )
    kernel.reconcile_orphans()
    refreshed = store.get_approval(request.id)
    assert refreshed is not None and refreshed.status == "timeout"


def test_scheduler_tools_are_registered(tmp_path):
    kernel, _ = build_kernel(tmp_path)
    names = set(kernel.registry.names)
    assert {"schedule_create", "schedule_list", "schedule_delete", "notify"} <= names


def test_notify_tool_writes_a_notification(tmp_path):
    from arc.events import EventBus
    from arc.security.policy import SecurityPolicy
    from arc.tools.base import ToolContext
    from arc.tools.schedule_tools import NotifyTool

    kernel, _ = build_kernel(tmp_path)
    ctx = ToolContext(
        settings=kernel.settings,
        policy=SecurityPolicy(kernel.settings),
        bus=EventBus(),
        memory=kernel.memory,
        scheduler=kernel.scheduler,
    )
    result = asyncio.run(NotifyTool().run(ctx, title="Build finished", body="all green"))
    assert result.ok
    notifications = kernel.memory.store.list_notifications()
    assert notifications[0].title == "Build finished"