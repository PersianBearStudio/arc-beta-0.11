"""Memory subsystem tests.

These exercise the real SQLite schema, the real embeddings service (local hashing
backend), the real FTS index and the real fusion ranking.
"""

from __future__ import annotations

import time

import pytest

from arc.memory import open_memory
from arc.memory.schema import SCHEMA_VERSION
from arc.memory.store import build_fts_query
from arc.types import MissionStatus, Risk, TaskStatus

# ---------------------------------------------------------------------------
# schema and lifecycle
# ---------------------------------------------------------------------------


def test_schema_is_created_and_versioned(settings):
    service = open_memory(settings)
    try:
        stats = service.store.stats()
        assert stats["schema_version"] == SCHEMA_VERSION
        assert stats["tables"]["notes"] == 0
        ok, detail = service.store.integrity_check()
        assert ok, detail
    finally:
        service.store.close()


def test_fts_index_is_synchronised_by_triggers(memory):
    note, created = memory.store.add_note("the deploy key lives in the vault", title="Deploy")
    assert created

    hits = memory.store.search_notes_lexical("vault")
    assert [n.id for n, _ in hits] == [note.id]

    memory.store.update_note(note.id, content="the deploy key moved to the safe")
    assert memory.store.search_notes_lexical("vault") == []
    assert memory.store.search_notes_lexical("safe")[0][0].id == note.id

    memory.store.delete_note(note.id)
    assert memory.store.search_notes_lexical("safe") == []


def test_fts_query_is_injection_safe():
    assert build_fts_query("") == ""
    # FTS syntax characters must never reach the parser verbatim.
    query = build_fts_query('drop" OR "table* NEAR(')
    assert query
    assert "NEAR(" not in query
    assert query.count('"') % 2 == 0


# ---------------------------------------------------------------------------
# sessions and messages
# ---------------------------------------------------------------------------


def test_session_and_message_roundtrip(memory):
    session = memory.store.ensure_session(title="First")
    assert memory.store.get_session(session.id).title == "First"

    memory.store.add_message(session.id, "user", "hello")
    memory.store.add_message(session.id, "assistant", "hi there", model="test-model")

    messages = memory.store.messages(session.id)
    assert [m.role for m in messages] == ["user", "assistant"]
    assert messages[1].model == "test-model"
    assert memory.store.message_count(session.id) == 2

    recent = memory.store.recent_messages(session.id, turns=5)
    assert len(recent) == 2

    memory.store.delete_session(session.id)
    assert memory.store.messages(session.id) == []


def test_message_cascade_on_session_delete(memory):
    session = memory.store.ensure_session()
    memory.store.add_message(session.id, "user", "x")
    memory.store.delete_session(session.id)
    assert memory.store.db.scalar("SELECT COUNT(*) FROM messages", default=0) == 0


# ---------------------------------------------------------------------------
# missions and tasks
# ---------------------------------------------------------------------------


def test_mission_lifecycle_and_task_graph(memory):
    session = memory.store.ensure_session()
    mission = memory.store.create_mission("tidy downloads", session_id=session.id)
    assert mission.status == MissionStatus.PENDING.value

    memory.store.set_mission_status(mission.id, MissionStatus.RUNNING)
    first = memory.store.add_task(mission.id, "scan folder", tool="fs_list", seq=0)
    second = memory.store.add_task(
        mission.id, "move files", tool="fs_move", seq=1, depends_on=[first.id]
    )

    tasks = memory.store.tasks_for_mission(mission.id)
    assert [t.title for t in tasks] == ["scan folder", "move files"]
    assert second.depends_on == [first.id]

    memory.store.set_task_status(first.id, TaskStatus.DONE, result="12 items", evidence="12 files")
    memory.store.set_task_status(second.id, TaskStatus.FAILED, error="permission denied")
    progress = memory.store.task_progress(mission.id)
    assert progress == {"done": 1, "failed": 1}

    memory.store.update_mission(mission.id, plan={"steps": 2}, rationale="because")
    reloaded = memory.store.get_mission(mission.id)
    assert reloaded.plan == {"steps": 2}
    assert reloaded.rationale == "because"

    memory.store.accumulate_mission_usage(mission.id, tokens_in=10, tokens_out=20, cost_usd=0.5, tool_calls=2)
    reloaded = memory.store.get_mission(mission.id)
    assert (reloaded.tokens_in, reloaded.tokens_out) == (10, 20)
    assert reloaded.cost_usd == pytest.approx(0.5)
    assert reloaded.tool_calls == 2

    memory.store.set_mission_status(mission.id, MissionStatus.COMPLETED)
    assert memory.store.get_mission(mission.id).finished_at is not None
    assert memory.store.unfinished_missions() == []


def test_unfinished_missions_are_discoverable_for_resume(memory):
    running = memory.store.create_mission("half done")
    memory.store.set_mission_status(running.id, MissionStatus.RUNNING)
    memory.store.set_mission_status(memory.store.create_mission("finished").id, MissionStatus.COMPLETED)

    pending = memory.store.unfinished_missions()
    assert [m.id for m in pending] == [running.id]


# ---------------------------------------------------------------------------
# notes: dedupe, decay, embeddings
# ---------------------------------------------------------------------------


def test_note_dedupe_reinforces_instead_of_duplicating(memory):
    first, created_first = memory.store.add_note("User prefers dark mode", kind="preference")
    again, created_again = memory.store.add_note("user   PREFERS dark mode!", kind="preference")

    assert created_first and not created_again
    assert first.id == again.id
    assert memory.store.db.scalar("SELECT COUNT(*) FROM notes", default=0) == 1
    assert memory.store.get_note(first.id).salience > first.salience


def test_note_decay_archives_stale_low_salience_notes(memory):
    old, _ = memory.store.add_note("a fleeting observation", salience=0.5)
    pinned, _ = memory.store.add_note("always remember this", salience=0.05, pinned=True)
    now = time.time()
    # Age the non-pinned note by two half-lives.
    memory.store.db.execute(
        "UPDATE notes SET created_at = ?, last_used_at = ? WHERE id = ?",
        (now - 60 * 86_400, now - 60 * 86_400, old.id),
    )
    result = memory.store.decay_notes(half_life_days=30.0, min_salience=0.2, now=now)
    assert result["archived"] == 1
    assert memory.store.get_note(old.id).archived == 1
    assert memory.store.get_note(pinned.id).archived == 0


@pytest.mark.asyncio
async def test_remember_indexes_and_recall_finds_it(memory):
    note, created = await memory.remember(
        "The build pipeline runs `npm run build` from the desktop directory",
        title="Build",
        tags=["build", "npm"],
        scope="global",
    )
    assert created
    backend, vector = memory.store.get_note_embedding(note.id)
    assert backend == memory.embeddings.backend.name
    assert len(vector) > 0

    hits = await memory.recall("how do I build the desktop app?", k=5)
    assert hits, "recall returned nothing"
    assert note.id in {hit.note.id for hit in hits}


@pytest.mark.asyncio
async def test_recall_ranks_exact_identifier_highest(memory):
    await memory.remember("Report coverage lives in PROJECT_STATUS.md", kind="fact")
    await memory.remember("The user's cat is called Pixel", kind="fact")
    await memory.remember("Backups run nightly at 03:00", kind="fact")

    hits = await memory.recall("PROJECT_STATUS.md", k=4)
    assert hits
    assert "PROJECT_STATUS" in hits[0].note.content


@pytest.mark.asyncio
async def test_recall_respects_scope(memory):
    await memory.remember("global truth", scope="global")
    await memory.remember("project only secret", scope="project:abc")

    global_hits = await memory.recall("truth", scopes=["global"])
    assert global_hits and all(h.note.scope == "global" for h in global_hits)

    project_hits = await memory.recall("secret", scopes=["global", "project:abc"])
    assert any(h.note.scope == "project:abc" for h in project_hits)

    isolated = await memory.recall("secret", scopes=["global"])
    assert all(h.note.scope == "global" for h in isolated)


@pytest.mark.asyncio
async def test_recall_touches_used_notes(memory):
    note, _ = await memory.remember("remember me", dedupe=True)
    assert memory.store.get_note(note.id).use_count == 0
    before = memory.store.get_note(note.id).use_count
    await memory.recall("remember me", k=1)
    assert memory.store.get_note(note.id).use_count > before
    assert memory.store.get_note(note.id).last_used_at is not None


@pytest.mark.asyncio
async def test_forget_removes_note_and_vector(memory):
    note, _ = await memory.remember("ephemeral", kind="fact")
    assert memory.store.get_note_embedding(note.id) is not None
    await memory.forget([note.id])
    assert memory.store.get_note(note.id) is None
    assert memory.store.get_note_embedding(note.id) is None
    assert memory.store.search_notes_lexical("ephemeral") == []


@pytest.mark.asyncio
async def test_embed_pending_backfills_after_backend_change(memory):
    note, _ = await memory.remember("needs indexing", kind="fact")
    memory.store.drop_note_embedding(note.id)
    assert memory.store.get_note_embedding(note.id) is None

    result = await memory.embed_pending()
    assert result["indexed"] >= 1
    assert memory.store.get_note_embedding(note.id) is not None


# ---------------------------------------------------------------------------
# preferences, experiences, errors, audit
# ---------------------------------------------------------------------------


def test_preferences_typed_roundtrip(memory):
    memory.store.set_preference("theme", "dark")
    memory.store.set_preference("autonomy", True)
    memory.store.set_preference("budget", 1.5)
    memory.store.set_preference("routing", {"reasoning": ["a/b"]})

    assert memory.store.get_preference("theme").parsed() == "dark"
    assert memory.store.get_preference("autonomy").parsed() is True
    assert memory.store.get_preference("budget").parsed() == pytest.approx(1.5)
    assert memory.store.get_preference("routing").parsed() == {"reasoning": ["a/b"]}
    assert len(memory.store.list_preferences()) == 4

    memory.store.set_preference("theme", "light")
    assert memory.store.get_preference("theme").parsed() == "light"
    memory.store.delete_preference("theme")
    assert memory.store.get_preference("theme") is None


def test_experiences_record_and_retrieve(memory):
    memory.store.add_experience(
        "tidy:<downloads>",
        "tidy downloads",
        strategy="classify by extension then age",
        tools=["fs_list", "fs_move"],
        outcome="success",
        success=True,
        score=0.9,
        lessons="ask before deleting",
        duration_s=12.0,
    )
    memory.store.add_experience(
        "tidy:<downloads>", "tidy downloads", outcome="failure", success=False, score=0.1
    )
    assert len(memory.store.find_experiences("tidy:<downloads>")) == 2
    assert len(memory.store.successful_experiences()) == 1
    stats = memory.store.experience_stats()
    assert stats["total"] == 2 and stats["successes"] == 1


def test_error_patterns_accumulate(memory):
    memory.store.record_error("shell:timeout", message="took too long", tool="shell_run")
    pattern = memory.store.record_error("shell:timeout", message="took too long again", tool="shell_run")
    assert pattern.occurrences == 2
    assert len(memory.store.recurring_errors(min_occurrences=2)) == 1

    assert memory.store.resolve_error("shell:timeout", "raise the timeout to 60s")
    assert memory.store.recurring_errors(min_occurrences=2) == []


def test_tool_call_audit_and_stats(memory):
    memory.store.record_tool_call("fs_list", ok=True, args={"path": "."}, duration_ms=4.2)
    memory.store.record_tool_call("fs_list", ok=False, error="boom", duration_ms=1.0, risk=Risk.HIGH.value)
    memory.store.record_tool_call("shell_run", ok=True, duration_ms=120.0)

    history = memory.store.tool_history(only_failures=True)
    assert len(history) == 1 and history[0].tool == "fs_list"

    stats = {row["tool"]: row for row in memory.store.tool_stats()}
    assert stats["fs_list"]["calls"] == 2
    assert stats["fs_list"]["failures"] == 1
    assert stats["shell_run"]["success_rate"] == 1.0


def test_tool_output_is_capped(memory):
    memory.store.record_tool_call("fs_read", ok=True, output="x" * 50_000)
    record = memory.store.tool_history(limit=1)[0]
    assert len(record.output) <= 20_000


def test_approvals_workflow(memory):
    request = memory.store.create_approval("fs_delete", Risk.HIGH, "delete 3 files", args={"paths": ["a"]})
    assert memory.store.pending_approvals()[0].id == request.id

    decided = memory.store.decide_approval(request.id, "denied", reason="not now")
    assert decided.status == "denied"
    assert decided.reason == "not now"
    assert memory.store.pending_approvals() == []
    assert memory.store.list_approvals(status="denied")[0].id == request.id

    with pytest.raises(ValueError):
        memory.store.decide_approval(request.id, "maybe")


def test_projects_and_artifacts(memory, tmp_path):
    project = memory.store.upsert_project(tmp_path, name="demo", kind="python", stack=["python"])
    assert project.name == "demo"
    again = memory.store.upsert_project(tmp_path, stack=["python", "pytest"])
    assert again.id == project.id
    assert again.stack == ["python", "pytest"]
    assert memory.store.get_project_by_path(tmp_path).id == project.id

    artifact = memory.store.add_artifact("report", path=str(tmp_path / "r.md"), label="Report", mission_id=None)
    assert memory.store.recent_artifacts()[0].id == artifact.id


# ---------------------------------------------------------------------------
# reporting and maintenance
# ---------------------------------------------------------------------------


def test_mission_report_aggregates_everything(memory):
    mission = memory.store.create_mission("do a thing")
    task = memory.store.add_task(mission.id, "step one", tool="fs_list")
    memory.store.set_task_status(task.id, TaskStatus.DONE, result="ok")
    memory.store.add_observation("env", "downloads has 40 files", mission_id=mission.id)
    memory.store.record_tool_call("fs_list", ok=True, mission_id=mission.id, task_id=task.id)
    memory.store.add_artifact("log", label="run log", mission_id=mission.id)

    report = memory.store.mission_report(mission.id)
    assert report["mission"]["id"] == mission.id
    assert len(report["steps"]) == 1
    assert len(report["observations"]) == 1
    assert len(report["tool_calls"]) == 1
    assert len(report["artifacts"]) == 1
    assert report["progress"] == {"done": 1}

    overview = memory.store.overview()
    assert overview["missions"] == 1
    assert overview["tool_calls"] == 1


def test_prune_history_only_touches_audit_tables(memory):
    session = memory.store.ensure_session()
    memory.store.add_message(session.id, "user", "keep me")
    mission = memory.store.create_mission("keep me too")
    memory.store.record_tool_call("fs_list", ok=True)
    old = time.time() - 400 * 86_400
    memory.store.db.execute("UPDATE tool_calls SET created_at = ?", (old,))

    removed = memory.store.prune_history(days=90)
    assert removed["tool_calls"] == 1
    assert memory.store.message_count(session.id) == 1
    assert memory.store.get_mission(mission.id) is not None


def test_database_is_usable_across_threads(memory):
    """The store must be safe for the blocking pool's threads."""
    import threading

    errors: list[BaseException] = []

    def writer(index: int) -> None:
        try:
            for i in range(20):
                memory.store.add_note(f"thread {index} note {i}", dedupe=False)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors, errors
    assert memory.store.db.scalar("SELECT COUNT(*) FROM notes", default=0) == 80


def test_embedding_service_degrades_to_local_backend(memory):
    describe = memory.embeddings.describe()
    assert describe["mode"] == "local-hash"
    assert describe["dim"] > 0
    assert "lexical" in describe["semantic_quality"]


def test_local_embedder_similarity_is_meaningful():
    from arc.memory.embeddings import HashingEmbedder, cosine, l2_normalize

    embedder = HashingEmbedder(dim=512)
    a = l2_normalize(embedder.embed_sync(["the deploy key lives in the vault"])[0])
    near = l2_normalize(embedder.embed_sync(["the deploy key is stored in the vault"])[0])
    far = l2_normalize(embedder.embed_sync(["my cat is called Pixel"])[0])

    assert cosine(a, near) > cosine(a, far)
    assert cosine(a, near) > 0.5


@pytest.mark.asyncio
async def test_recall_context_is_prompt_ready(memory):
    await memory.remember("The user works in PowerShell 5.1", kind="preference")
    context = await memory.recall_context("which shell does the user use?")
    assert "PowerShell" in context
