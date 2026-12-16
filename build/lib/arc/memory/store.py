"""The memory store: synchronous, thread-safe, single choke point for persistence.

Every read and write that must survive a restart goes through here. Methods are
intentionally small and explicit â€” no ORM, no hidden queries â€” so the audit trail
in the database is exactly what the code did.

Async callers should use :class:`arc.memory.service.MemoryService`, which wraps
this object and runs calls on the blocking pool.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from arc.errors import MemoryStoreError
from arc.logging_setup import get_logger
from arc.memory.db import Database
from arc.memory.embeddings import blob_to_vector, vector_to_blob
from arc.memory.models import (
    ApprovalRecord,
    Artifact,
    ErrorPattern,
    Experience,
    Message,
    Mission,
    Note,
    Notification,
    Observation,
    Preference,
    Project,
    Schedule,
    Session,
    Task,
    ToolCallRecord,
)
from arc.types import MissionStatus, Risk, TaskStatus
from arc.util import iso_now, new_id, normalize_for_match, stable_fingerprint, tokenize, truncate

log = get_logger(__name__)

#: Tool output stored verbatim is capped; the artifacts table holds the rest.
MAX_STORED_OUTPUT = 20_000
MAX_STORED_ERROR = 4_000


def _now() -> float:
    return time.time()


def _json(value: Any, default: str = "{}") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


# ---------------------------------------------------------------------------
# whitelisted column sets for UPDATE helpers
# ---------------------------------------------------------------------------

_MISSION_COLUMNS = {
    "session_id", "parent_id", "goal", "intent", "kind", "status", "phase", "complexity",
    "model_role", "plan", "rationale", "summary", "context", "iterations", "tool_calls",
    "replans", "tokens_in", "tokens_out", "cost_usd", "error", "started_at", "finished_at",
}
_MISSION_JSON = {"plan", "context"}

_TASK_COLUMNS = {
    "seq", "title", "description", "tool", "args", "depends_on", "acceptance", "status",
    "attempts", "result", "evidence", "error", "artifacts", "started_at", "finished_at",
}
_TASK_JSON = {"args", "depends_on", "artifacts"}

_NOTE_COLUMNS = {
    "kind", "scope", "title", "content", "tags", "salience", "source", "mission_id",
    "pinned", "archived", "use_count", "last_used_at", "fingerprint",
}
_NOTE_JSON = {"tags"}

_SESSION_COLUMNS = {"title", "summary", "active_model", "message_count", "archived"}
_PROJECT_COLUMNS = {"name", "path", "kind", "stack", "description", "meta", "last_opened"}
_PROJECT_JSON = {"stack", "meta"}


class MemoryStore:
    """All durable state. Construct with a database path, then :meth:`open`."""

    def __init__(self, path: Path | str, *, auto_open: bool = True) -> None:
        self.db = Database(path)
        if auto_open:
            self.open()

    # -- lifecycle ---------------------------------------------------------

    def open(self) -> MemoryStore:
        self.db.connect()
        return self

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> MemoryStore:
        return self.open()

    def __exit__(self, *exc: object) -> None:
        self.close()

    def stats(self) -> dict[str, Any]:
        return self.db.stats()

    def integrity_check(self) -> tuple[bool, str]:
        try:
            result = self.db.scalar("PRAGMA integrity_check", default="unknown")
        except MemoryStoreError as exc:  # pragma: no cover
            return False, str(exc)
        return (str(result).lower() == "ok"), str(result)

    # =====================================================================
    # sessions
    # =====================================================================

    def ensure_session(self, session_id: str | None = None, title: str = "") -> Session:
        sid = session_id or new_id("ses_")
        existing = self.get_session(sid)
        if existing is not None:
            if title and not existing.title:
                self.update_session(sid, title=title)
                existing.title = title
            return existing
        now = _now()
        self.db.execute(
            "INSERT INTO sessions(id, title, created_at, updated_at) VALUES(?,?,?,?)",
            (sid, title, now, now),
        )
        return Session(id=sid, title=title, created_at=now, updated_at=now)

    def get_session(self, session_id: str) -> Session | None:
        row = self.db.query_one("SELECT * FROM sessions WHERE id = ?", (session_id,))
        return Session.from_row(row) if row else None

    def list_sessions(self, limit: int = 50, *, include_archived: bool = False) -> list[Session]:
        clause = "" if include_archived else "WHERE archived = 0"
        rows = self.db.query(
            f"SELECT * FROM sessions {clause} ORDER BY updated_at DESC LIMIT ?", (max(1, limit),)
        )
        return [Session.from_row(row) for row in rows]

    def latest_session(self, *, include_archived: bool = False) -> Session | None:
        clause = "" if include_archived else "WHERE archived = 0"
        row = self.db.query_one(f"SELECT * FROM sessions {clause} ORDER BY updated_at DESC LIMIT 1")
        return Session.from_row(row) if row else None

    def update_session(self, session_id: str, **fields: Any) -> None:
        self._update("sessions", session_id, fields, _SESSION_COLUMNS, set())

    def touch_session(self, session_id: str) -> None:
        self.db.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (_now(), session_id))

    def bump_message_count(self, session_id: str, delta: int = 1) -> None:
        self.db.execute(
            "UPDATE sessions SET message_count = MAX(0, message_count + ?), updated_at = ? WHERE id = ?",
            (delta, _now(), session_id),
        )

    def set_session_summary(self, session_id: str, summary: str, model: str | None = None) -> None:
        self.db.execute(
            "UPDATE sessions SET summary = ?, active_model = COALESCE(?, active_model), updated_at = ? "
            "WHERE id = ?",
            (summary, model, _now(), session_id),
        )

    def delete_session(self, session_id: str) -> None:
        self.db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))

    # =====================================================================
    # messages
    # =====================================================================

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        reasoning: str = "",
        mission_id: str | None = None,
        tool_name: str | None = None,
        tool_call_id: str | None = None,
        model: str | None = None,
        tokens_in: int = 0,
        tokens_out: int = 0,
        meta: dict[str, Any] | None = None,
        message_id: str | None = None,
    ) -> Message:
        message = Message(
            id=message_id or new_id("msg_"),
            session_id=session_id,
            role=role,
            content=content,
            reasoning=reasoning,
            mission_id=mission_id,
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            model=model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            created_at=_now(),
            meta=meta or {},
        )
        self.db.execute(
            "INSERT INTO messages(id, session_id, role, content, reasoning, mission_id, tool_name,"
            " tool_call_id, model, tokens_in, tokens_out, created_at, meta)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                message.id, message.session_id, message.role, message.content, message.reasoning,
                message.mission_id, message.tool_name, message.tool_call_id, message.model,
                message.tokens_in, message.tokens_out, message.created_at, _json(message.meta),
            ),
        )
        self.bump_message_count(session_id)
        return message

    def messages(
        self,
        session_id: str,
        *,
        limit: int = 200,
        before: float | None = None,
        roles: Sequence[str] | None = None,
    ) -> list[Message]:
        sql = "SELECT * FROM messages WHERE session_id = ?"
        params: list[Any] = [session_id]
        if before is not None:
            sql += " AND created_at < ?"
            params.append(before)
        if roles:
            sql += f" AND role IN ({','.join('?' * len(roles))})"
            params.extend(roles)
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(max(1, limit))
        rows = self.db.query(sql, params)
        return [Message.from_row(row) for row in reversed(rows)]

    def recent_messages(self, session_id: str, turns: int = 12) -> list[Message]:
        """The last ``turns`` user/assistant exchanges, assistant/tool noise excluded."""
        rows = self.db.query(
            "SELECT * FROM messages WHERE session_id = ? AND role IN ('user','assistant')"
            " ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (session_id, max(2, turns * 2)),
        )
        return [Message.from_row(row) for row in reversed(rows)]

    def message_count(self, session_id: str) -> int:
        return int(self.db.scalar("SELECT COUNT(*) FROM messages WHERE session_id = ?", (session_id,), 0) or 0)

    def delete_message(self, message_id: str) -> None:
        self.db.execute("DELETE FROM messages WHERE id = ?", (message_id,))

    def search_messages(self, query: str, *, limit: int = 30) -> list[Message]:
        needle = f"%{query.strip()}%"
        rows = self.db.query(
            "SELECT * FROM messages WHERE content LIKE ? AND role IN ('user','assistant')"
            " ORDER BY created_at DESC LIMIT ?",
            (needle, max(1, limit)),
        )
        return [Message.from_row(row) for row in rows]

    # =====================================================================
    # missions
    # =====================================================================

    def create_mission(
        self,
        goal: str,
        *,
        session_id: str | None = None,
        kind: str = "mission",
        intent: str = "",
        complexity: str = "moderate",
        model_role: str = "reasoning",
        parent_id: str | None = None,
        context: dict[str, Any] | None = None,
        status: MissionStatus = MissionStatus.PENDING,
        mission_id: str | None = None,
    ) -> Mission:
        now = _now()
        mission = Mission(
            id=mission_id or new_id("msn_"),
            goal=goal,
            session_id=session_id,
            parent_id=parent_id,
            intent=intent,
            kind=kind,
            status=status.value,
            complexity=complexity,
            model_role=model_role,
            context=context or {},
            created_at=now,
            updated_at=now,
        )
        self.db.execute(
            "INSERT INTO missions(id, session_id, parent_id, goal, intent, kind, status, phase,"
            " complexity, model_role, plan, rationale, summary, context, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                mission.id, mission.session_id, mission.parent_id, mission.goal, mission.intent,
                mission.kind, mission.status, mission.phase, mission.complexity, mission.model_role,
                "{}", "", "", _json(mission.context), now, now,
            ),
        )
        return mission

    def get_mission(self, mission_id: str) -> Mission | None:
        row = self.db.query_one("SELECT * FROM missions WHERE id = ?", (mission_id,))
        return Mission.from_row(row) if row else None

    def list_missions(
        self,
        *,
        limit: int = 50,
        status: str | None = None,
        session_id: str | None = None,
        include_terminal: bool = True,
    ) -> list[Mission]:
        sql = "SELECT * FROM missions WHERE 1=1"
        params: list[Any] = []
        if status:
            sql += " AND status = ?"
            params.append(status)
        if session_id:
            sql += " AND session_id = ?"
            params.append(session_id)
        if not include_terminal:
            sql += " AND status NOT IN (?, ?, ?)"
            params.extend(
                [
                    MissionStatus.COMPLETED.value,
                    MissionStatus.FAILED.value,
                    MissionStatus.CANCELLED.value,
                ]
            )
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, limit))
        return [Mission.from_row(row) for row in self.db.query(sql, params)]

    def unfinished_missions(self, limit: int = 20) -> list[Mission]:
        placeholders = ",".join("?" * 3)
        rows = self.db.query(
            f"SELECT * FROM missions WHERE status NOT IN ({placeholders})"
            " ORDER BY updated_at DESC LIMIT ?",
            (
                MissionStatus.COMPLETED.value,
                MissionStatus.FAILED.value,
                MissionStatus.CANCELLED.value,
                max(1, limit),
            ),
        )
        return [Mission.from_row(row) for row in rows]

    def update_mission(self, mission_id: str, **fields: Any) -> None:
        self._update("missions", mission_id, fields, _MISSION_COLUMNS, _MISSION_JSON)

    def set_mission_status(
        self,
        mission_id: str,
        status: MissionStatus,
        *,
        error: str | None = None,
        phase: str | None = None,
    ) -> None:
        now = _now()
        sets = ["status = ?", "updated_at = ?"]
        params: list[Any] = [status.value, now]
        if status == MissionStatus.RUNNING:
            sets.append("started_at = COALESCE(started_at, ?)")
            params.append(now)
        if status.is_terminal:
            sets.append("finished_at = ?")
            params.append(now)
        if error is not None:
            sets.append("error = ?")
            params.append(truncate(error, MAX_STORED_ERROR))
        if phase is not None:
            sets.append("phase = ?")
            params.append(phase)
        params.append(mission_id)
        self.db.execute(f"UPDATE missions SET {', '.join(sets)} WHERE id = ?", params)

    def accumulate_mission_usage(
        self,
        mission_id: str,
        *,
        tokens_in: int = 0,
        tokens_out: int = 0,
        cost_usd: float = 0.0,
        tool_calls: int = 0,
        iterations: int = 0,
        replans: int = 0,
    ) -> None:
        self.db.execute(
            "UPDATE missions SET tokens_in = tokens_in + ?, tokens_out = tokens_out + ?,"
            " cost_usd = cost_usd + ?, tool_calls = tool_calls + ?, iterations = iterations + ?,"
            " replans = replans + ?, updated_at = ? WHERE id = ?",
            (tokens_in, tokens_out, cost_usd, tool_calls, iterations, replans, _now(), mission_id),
        )

    def delete_mission(self, mission_id: str) -> None:
        self.db.execute("DELETE FROM missions WHERE id = ?", (mission_id,))

    # =====================================================================
    # tasks
    # =====================================================================

    def add_task(
        self,
        mission_id: str,
        title: str,
        *,
        seq: int = 0,
        description: str = "",
        tool: str | None = None,
        args: dict[str, Any] | None = None,
        depends_on: list[str] | None = None,
        acceptance: str = "",
        task_id: str | None = None,
        status: TaskStatus = TaskStatus.PENDING,
    ) -> Task:
        now = _now()
        task = Task(
            id=task_id or new_id("tsk_"),
            mission_id=mission_id,
            title=title,
            seq=seq,
            description=description,
            tool=tool,
            args=args or {},
            depends_on=depends_on or [],
            acceptance=acceptance,
            status=status.value,
            updated_at=now,
        )
        self.db.execute(
            "INSERT INTO tasks(id, mission_id, seq, title, description, tool, args, depends_on,"
            " acceptance, status, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                task.id, task.mission_id, task.seq, task.title, task.description, task.tool,
                _json(task.args), _json(task.depends_on, "[]"), task.acceptance, task.status, now,
            ),
        )
        return task

    def get_task(self, task_id: str) -> Task | None:
        row = self.db.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        return Task.from_row(row) if row else None

    def tasks_for_mission(self, mission_id: str) -> list[Task]:
        rows = self.db.query("SELECT * FROM tasks WHERE mission_id = ? ORDER BY seq, rowid", (mission_id,))
        return [Task.from_row(row) for row in rows]

    def next_seq(self, mission_id: str) -> int:
        value = self.db.scalar("SELECT MAX(seq) FROM tasks WHERE mission_id = ?", (mission_id,), None)
        return int(value) + 1 if value is not None else 0

    def update_task(self, task_id: str, **fields: Any) -> None:
        self._update("tasks", task_id, fields, _TASK_COLUMNS, _TASK_JSON)

    def set_task_status(
        self,
        task_id: str,
        status: TaskStatus,
        *,
        result: str | None = None,
        error: str | None = None,
        evidence: str | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        increment_attempts: bool = False,
    ) -> None:
        now = _now()
        sets = ["status = ?", "updated_at = ?"]
        params: list[Any] = [status.value, now]
        if status == TaskStatus.RUNNING:
            sets.append("started_at = COALESCE(started_at, ?)")
            params.append(now)
        if status in (TaskStatus.DONE, TaskStatus.FAILED, TaskStatus.SKIPPED):
            sets.append("finished_at = ?")
            params.append(now)
        if result is not None:
            sets.append("result = ?")
            params.append(truncate(result, MAX_STORED_OUTPUT))
        if error is not None:
            sets.append("error = ?")
            params.append(truncate(error, MAX_STORED_ERROR))
        if evidence is not None:
            sets.append("evidence = ?")
            params.append(truncate(evidence, 8_000))
        if artifacts is not None:
            sets.append("artifacts = ?")
            params.append(_json(artifacts, "[]"))
        if increment_attempts:
            sets.append("attempts = attempts + 1")
        params.append(task_id)
        self.db.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id = ?", params)

    def delete_task(self, task_id: str) -> None:
        self.db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))

    def task_progress(self, mission_id: str) -> dict[str, int]:
        rows = self.db.query(
            "SELECT status, COUNT(*) AS n FROM tasks WHERE mission_id = ? GROUP BY status", (mission_id,)
        )
        return {row["status"]: int(row["n"]) for row in rows}

    # =====================================================================
    # observations
    # =====================================================================

    def add_observation(
        self,
        kind: str,
        summary: str,
        *,
        data: dict[str, Any] | None = None,
        mission_id: str | None = None,
        session_id: str | None = None,
    ) -> Observation:
        observation = Observation(
            id=new_id("obs_"),
            kind=kind,
            summary=truncate(summary, 4_000),
            mission_id=mission_id,
            session_id=session_id,
            data=data or {},
            created_at=_now(),
        )
        self.db.execute(
            "INSERT INTO observations(id, mission_id, session_id, kind, summary, data, created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (
                observation.id, observation.mission_id, observation.session_id, observation.kind,
                observation.summary, _json(observation.data), observation.created_at,
            ),
        )
        return observation

    def observations_for(self, mission_id: str, limit: int = 100) -> list[Observation]:
        rows = self.db.query(
            "SELECT * FROM observations WHERE mission_id = ? ORDER BY created_at LIMIT ?",
            (mission_id, max(1, limit)),
        )
        return [Observation.from_row(row) for row in rows]

    # =====================================================================
    # notes (long-term memory)
    # =====================================================================

    def add_note(
        self,
        content: str,
        *,
        kind: str = "fact",
        scope: str = "global",
        title: str = "",
        tags: Sequence[str] | None = None,
        salience: float = 0.5,
        source: str = "agent",
        mission_id: str | None = None,
        pinned: bool = False,
        note_id: str | None = None,
        dedupe: bool = True,
    ) -> tuple[Note, bool]:
        """Insert a note. Returns ``(note, created)``.

        When an equivalent note already exists (same normalised content and scope),
        the existing row is reinforced instead of duplicated: salience rises and the
        timestamp refreshes. This is what keeps long-term memory from silting up.
        """
        fingerprint = stable_fingerprint("note", scope, kind, normalize_for_match(content))
        if dedupe:
            row = self.db.query_one("SELECT * FROM notes WHERE fingerprint = ?", (fingerprint,))
            if row is not None:
                existing = Note.from_row(row)
                reinforced = min(1.0, max(existing.salience, salience) + 0.05)
                self.db.execute(
                    "UPDATE notes SET salience = ?, updated_at = ?, use_count = use_count + 1,"
                    " archived = 0 WHERE id = ?",
                    (reinforced, _now(), existing.id),
                )
                existing.salience = reinforced
                existing.archived = 0
                existing.use_count += 1
                return existing, False
        now = _now()
        note = Note(
            id=note_id or new_id("note_"),
            content=content,
            kind=kind,
            scope=scope,
            title=title,
            tags=list(tags or []),
            salience=max(0.0, min(1.0, salience)),
            source=source,
            mission_id=mission_id,
            pinned=1 if pinned else 0,
            created_at=now,
            updated_at=now,
            fingerprint=fingerprint,
        )
        self.db.execute(
            "INSERT INTO notes(id, kind, scope, title, content, tags, salience, source, mission_id,"
            " pinned, archived, use_count, created_at, updated_at, fingerprint)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,0,0,?,?,?)",
            (
                note.id, note.kind, note.scope, note.title, note.content, _json(note.tags, "[]"),
                note.salience, note.source, note.mission_id, note.pinned, note.created_at,
                note.updated_at, note.fingerprint,
            ),
        )
        return note, True

    def get_note(self, note_id: str) -> Note | None:
        row = self.db.query_one("SELECT * FROM notes WHERE id = ?", (note_id,))
        return Note.from_row(row) if row else None

    def list_notes(
        self,
        *,
        scope: str | None = None,
        kind: str | None = None,
        limit: int = 100,
        offset: int = 0,
        include_archived: bool = False,
        order: str = "recent",
    ) -> list[Note]:
        sql = "SELECT * FROM notes WHERE 1=1"
        params: list[Any] = []
        if scope:
            sql += " AND scope = ?"
            params.append(scope)
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        if not include_archived:
            sql += " AND archived = 0"
        order_sql = {
            "recent": "updated_at DESC",
            "salience": "pinned DESC, salience DESC, updated_at DESC",
            "created": "created_at DESC",
            "used": "use_count DESC, last_used_at DESC",
        }.get(order, "updated_at DESC")
        sql += f" ORDER BY pinned DESC, {order_sql} LIMIT ? OFFSET ?"
        params.extend([max(1, limit), max(0, offset)])
        return [Note.from_row(row) for row in self.db.query(sql, params)]

    def search_notes_lexical(
        self, query: str, *, limit: int = 20, scopes: Sequence[str] | None = None
    ) -> list[tuple[Note, float]]:
        """BM25 keyword search. Returns ``(note, rank)`` sorted best-first."""
        match = build_fts_query(query)
        if not match:
            return []
        sql = (
            "SELECT n.*, bm25(notes_fts) AS rank FROM notes_fts"
            " JOIN notes n ON n.rowid = notes_fts.rowid"
            " WHERE notes_fts MATCH ? AND n.archived = 0"
        )
        params: list[Any] = [match]
        if scopes:
            sql += f" AND n.scope IN ({','.join('?' * len(scopes))})"
            params.extend(scopes)
        sql += " ORDER BY rank LIMIT ?"
        params.append(max(1, limit))
        try:
            rows = self.db.query(sql, params)
        except MemoryStoreError as exc:
            log.warning("lexical note search failed: %s", exc)
            return []
        return [(Note.from_row(row), float(row["rank"])) for row in rows]

    def update_note(self, note_id: str, **fields: Any) -> None:
        self._update("notes", note_id, fields, _NOTE_COLUMNS, _NOTE_JSON)

    def touch_notes(self, note_ids: Iterable[str]) -> None:
        ids = [note_id for note_id in note_ids if note_id]
        if not ids:
            return
        now = _now()
        self.db.executemany(
            "UPDATE notes SET use_count = use_count + 1, last_used_at = ? WHERE id = ?",
            [(now, note_id) for note_id in ids],
        )

    def archive_note(self, note_id: str, archived: bool = True) -> None:
        self.db.execute(
            "UPDATE notes SET archived = ?, updated_at = ? WHERE id = ?",
            (1 if archived else 0, _now(), note_id),
        )

    def delete_note(self, note_id: str) -> None:
        self.db.execute("DELETE FROM notes WHERE id = ?", (note_id,))

    def delete_notes(self, note_ids: Iterable[str]) -> int:
        ids = [note_id for note_id in note_ids if note_id]
        if not ids:
            return 0
        deleted = self.db.insert_many("DELETE FROM notes WHERE id = ?", [(note_id,) for note_id in ids])
        return deleted

    # -- embeddings --------------------------------------------------------

    def get_notes(self, note_ids: Sequence[str]) -> dict[str, Note]:
        ids = [note_id for note_id in note_ids if note_id]
        if not ids:
            return {}
        placeholders = ",".join("?" * len(ids))
        rows = self.db.query(f"SELECT * FROM notes WHERE id IN ({placeholders})", ids)
        return {note.id: note for note in (Note.from_row(row) for row in rows)}

    def notes_for_semantic(
        self,
        *,
        scopes: Sequence[str] | None = None,
        kinds: Sequence[str] | None = None,
        limit: int = 2_000,
        backend: str | None = None,
    ) -> list[tuple[Note, list[float]]]:
        """Candidate pool for vector search: notes joined with their vectors."""
        sql = (
            "SELECT n.*, e.vector AS _vector, e.backend AS _backend FROM notes n"
            " LEFT JOIN note_embeddings e ON e.note_id = n.id WHERE n.archived = 0"
        )
        params: list[Any] = []
        if scopes:
            sql += f" AND n.scope IN ({','.join('?' * len(scopes))})"
            params.extend(scopes)
        if kinds:
            sql += f" AND n.kind IN ({','.join('?' * len(kinds))})"
            params.extend(kinds)
        if backend:
            sql += " AND e.backend = ?"
            params.append(backend)
        sql += " ORDER BY n.pinned DESC, n.salience DESC LIMIT ?"
        params.append(max(1, limit))
        out: list[tuple[Note, list[float]]] = []
        for row in self.db.query(sql, params):
            vector = blob_to_vector(row["_vector"]) if row["_vector"] is not None else []
            out.append((Note.from_row(row), vector))
        return out

    def put_note_embedding(self, note_id: str, backend: str, vector: Sequence[float]) -> None:
        self.db.execute(
            "INSERT INTO note_embeddings(note_id, backend, dim, vector, created_at) VALUES(?,?,?,?,?)"
            " ON CONFLICT(note_id) DO UPDATE SET backend = excluded.backend, dim = excluded.dim,"
            " vector = excluded.vector, created_at = excluded.created_at",
            (note_id, backend, len(vector), vector_to_blob(vector), _now()),
        )

    def get_note_embedding(self, note_id: str) -> tuple[str, list[float]] | None:
        row = self.db.query_one("SELECT backend, vector FROM note_embeddings WHERE note_id = ?", (note_id,))
        if row is None:
            return None
        return str(row["backend"]), blob_to_vector(row["vector"])

    def notes_missing_embeddings(self, backend: str, limit: int = 200) -> list[Note]:
        rows = self.db.query(
            "SELECT n.* FROM notes n LEFT JOIN note_embeddings e ON e.note_id = n.id"
            " WHERE n.archived = 0 AND (e.note_id IS NULL OR e.backend != ?) LIMIT ?",
            (backend, max(1, limit)),
        )
        return [Note.from_row(row) for row in rows]

    def all_embeddings(self, backend: str | None = None) -> list[tuple[str, list[float]]]:
        sql = "SELECT note_id, vector FROM note_embeddings"
        params: tuple[Any, ...] = ()
        if backend:
            sql += " WHERE backend = ?"
            params = (backend,)
        return [(str(row["note_id"]), blob_to_vector(row["vector"])) for row in self.db.query(sql, params)]

    def drop_note_embedding(self, note_id: str) -> None:
        self.db.execute("DELETE FROM note_embeddings WHERE note_id = ?", (note_id,))

    # -- maintenance -------------------------------------------------------

    def decay_notes(
        self,
        *,
        half_life_days: float = 30.0,
        min_salience: float = 0.03,
        archive: bool = True,
        now: float | None = None,
    ) -> dict[str, int]:
        """Apply time decay to unpinned notes, archiving what falls below the floor.

        Salience halves every ``half_life_days`` of disuse. Pinned notes are exempt.
        Archived notes are recoverable â€” retention never silently destroys memory.
        """
        reference = now if now is not None else _now()
        rows = self.db.query(
            "SELECT id, salience, last_used_at, created_at FROM notes"
            " WHERE pinned = 0 AND archived = 0"
        )
        decayed = 0
        to_archive: list[str] = []
        updates: list[tuple[float, float, str]] = []
        for row in rows:
            last = row["last_used_at"] or row["created_at"]
            age_days = max(0.0, (reference - float(last)) / 86_400.0)
            if age_days <= 0:
                continue
            factor = 0.5 ** (age_days / max(1.0, half_life_days))
            new_salience = float(row["salience"]) * factor
            if abs(new_salience - float(row["salience"])) < 1e-4:
                continue
            decayed += 1
            if new_salience < min_salience:
                to_archive.append(str(row["id"]))
            else:
                updates.append((new_salience, reference, str(row["id"])))
        if updates:
            self.db.executemany(
                "UPDATE notes SET salience = ?, updated_at = ? WHERE id = ?", updates
            )
        if archive and to_archive:
            self.db.executemany(
                "UPDATE notes SET archived = 1, updated_at = ? WHERE id = ?",
                [(reference, note_id) for note_id in to_archive],
            )
        return {"decayed": decayed, "archived": len(to_archive) if archive else 0}

    def prune_history(self, *, days: float = 90.0, now: float | None = None) -> dict[str, int]:
        """Drop old audit rows. Conversation and memory are never touched here."""
        reference = now if now is not None else _now()
        cutoff = reference - days * 86_400.0
        removed = {}
        for table, column in (
            ("tool_calls", "created_at"),
            ("observations", "created_at"),
            ("approvals", "requested_at"),
        ):
            count = int(
                self.db.scalar(f"SELECT COUNT(*) FROM {table} WHERE {column} < ?", (cutoff,), 0) or 0
            )
            if count:
                self.db.execute(f"DELETE FROM {table} WHERE {column} < ?", (cutoff,))
            removed[table] = count
        return removed

    # =====================================================================
    # preferences
    # =====================================================================

    def set_preference(
        self,
        key: str,
        value: Any,
        *,
        kind: str | None = None,
        confidence: float = 0.8,
        provenance: str = "user",
    ) -> Preference:
        if kind is None:
            if isinstance(value, bool):
                kind = "bool"
            elif isinstance(value, (int, float)):
                kind = "number"
            elif isinstance(value, (dict, list)):
                kind = "json"
            else:
                kind = "string"
        stored = json.dumps(value, ensure_ascii=False) if kind == "json" else str(value)
        now = _now()
        self.db.execute(
            "INSERT INTO preferences(key, value, kind, confidence, provenance, updated_at)"
            " VALUES(?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET value = excluded.value,"
            " kind = excluded.kind, confidence = excluded.confidence,"
            " provenance = excluded.provenance, updated_at = excluded.updated_at",
            (key, stored, kind, confidence, provenance, now),
        )
        return Preference(
            key=key, value=stored, kind=kind, confidence=confidence, provenance=provenance, updated_at=now
        )

    def get_preference(self, key: str) -> Preference | None:
        row = self.db.query_one("SELECT * FROM preferences WHERE key = ?", (key,))
        return Preference.from_row(row) if row else None

    def list_preferences(self) -> list[Preference]:
        rows = self.db.query("SELECT * FROM preferences ORDER BY key")
        return [Preference.from_row(row) for row in rows]

    def delete_preference(self, key: str) -> None:
        self.db.execute("DELETE FROM preferences WHERE key = ?", (key,))

    # =====================================================================
    # experiences (learning)
    # =====================================================================

    def add_experience(
        self,
        signature: str,
        goal: str,
        *,
        strategy: str = "",
        tools: Sequence[str] | None = None,
        outcome: str = "unknown",
        success: bool = False,
        score: float = 0.0,
        lessons: str = "",
        failures: list[dict[str, Any]] | None = None,
        duration_s: float = 0.0,
        cost_usd: float = 0.0,
        tool_calls: int = 0,
        mission_id: str | None = None,
        reusable: bool = True,
    ) -> Experience:
        experience = Experience(
            id=new_id("exp_"),
            signature=signature,
            goal=goal,
            strategy=strategy,
            tools=list(tools or []),
            outcome=outcome,
            success=1 if success else 0,
            score=score,
            lessons=lessons,
            failures=failures or [],
            duration_s=duration_s,
            cost_usd=cost_usd,
            tool_calls=tool_calls,
            mission_id=mission_id,
            reusable=1 if reusable else 0,
            created_at=_now(),
        )
        self.db.execute(
            "INSERT INTO experiences(id, signature, goal, strategy, tools, outcome, success, score,"
            " lessons, failures, duration_s, cost_usd, tool_calls, mission_id, reusable, created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                experience.id, experience.signature, experience.goal, experience.strategy,
                _json(experience.tools, "[]"), experience.outcome, experience.success, experience.score,
                experience.lessons, _json(experience.failures, "[]"), experience.duration_s,
                experience.cost_usd, experience.tool_calls, experience.mission_id,
                experience.reusable, experience.created_at,
            ),
        )
        return experience

    def find_experiences(self, signature: str, limit: int = 5) -> list[Experience]:
        rows = self.db.query(
            "SELECT * FROM experiences WHERE signature = ? ORDER BY created_at DESC LIMIT ?",
            (signature, max(1, limit)),
        )
        return [Experience.from_row(row) for row in rows]

    def successful_experiences(self, limit: int = 20, *, min_score: float = 0.0) -> list[Experience]:
        rows = self.db.query(
            "SELECT * FROM experiences WHERE success = 1 AND reusable = 1 AND score >= ?"
            " ORDER BY score DESC, created_at DESC LIMIT ?",
            (min_score, max(1, limit)),
        )
        return [Experience.from_row(row) for row in rows]

    def mark_experience_used(self, experience_id: str) -> None:
        self.db.execute(
            "UPDATE experiences SET use_count = use_count + 1, last_used_at = ? WHERE id = ?",
            (_now(), experience_id),
        )

    def experience_stats(self) -> dict[str, Any]:
        total = int(self.db.scalar("SELECT COUNT(*) FROM experiences", default=0) or 0)
        successes = int(self.db.scalar("SELECT COUNT(*) FROM experiences WHERE success = 1", default=0) or 0)
        avg = self.db.scalar("SELECT AVG(score) FROM experiences", default=0.0) or 0.0
        return {
            "total": total,
            "successes": successes,
            "success_rate": round(successes / total, 3) if total else 0.0,
            "avg_score": round(float(avg), 3),
        }

    # =====================================================================
    # error patterns
    # =====================================================================

    def record_error(
        self,
        signature: str,
        *,
        message: str = "",
        tool: str | None = None,
        error_type: str | None = None,
    ) -> ErrorPattern:
        now = _now()
        existing = self.db.query_one("SELECT * FROM error_patterns WHERE signature = ?", (signature,))
        if existing is not None:
            self.db.execute(
                "UPDATE error_patterns SET occurrences = occurrences + 1, last_seen = ?, message = ?"
                " WHERE signature = ?",
                (now, truncate(message, 1_000), signature),
            )
            pattern = ErrorPattern.from_row(existing)
            pattern.occurrences += 1
            pattern.last_seen = now
            return pattern
        pattern = ErrorPattern(
            id=new_id("err_"),
            signature=signature,
            message=truncate(message, 1_000),
            tool=tool,
            error_type=error_type,
            occurrences=1,
            first_seen=now,
            last_seen=now,
        )
        self.db.execute(
            "INSERT INTO error_patterns(id, signature, tool, error_type, message, occurrences,"
            " first_seen, last_seen) VALUES(?,?,?,?,?,?,?,?)",
            (
                pattern.id, pattern.signature, pattern.tool, pattern.error_type, pattern.message,
                pattern.occurrences, pattern.first_seen, pattern.last_seen,
            ),
        )
        return pattern

    def resolve_error(self, signature: str, resolution: str) -> bool:
        cursor = self.db.execute(
            "UPDATE error_patterns SET resolution = ?, resolved = 1 WHERE signature = ?",
            (truncate(resolution, 1_000), signature),
        )
        return bool(cursor.rowcount)

    def recurring_errors(self, limit: int = 20, *, min_occurrences: int = 2) -> list[ErrorPattern]:
        rows = self.db.query(
            "SELECT * FROM error_patterns WHERE resolved = 0 AND occurrences >= ?"
            " ORDER BY occurrences DESC, last_seen DESC LIMIT ?",
            (min_occurrences, max(1, limit)),
        )
        return [ErrorPattern.from_row(row) for row in rows]

    # =====================================================================
    # tool call audit trail
    # =====================================================================

    def record_tool_call(
        self,
        tool: str,
        *,
        ok: bool,
        args: dict[str, Any] | None = None,
        output: str = "",
        error: str | None = None,
        duration_ms: float = 0.0,
        risk: str = Risk.LOW.value,
        mission_id: str | None = None,
        task_id: str | None = None,
        session_id: str | None = None,
        approved: bool | None = None,
        approval_id: str | None = None,
    ) -> ToolCallRecord:
        record = ToolCallRecord(
            id=new_id("tc_"),
            tool=tool,
            mission_id=mission_id,
            task_id=task_id,
            session_id=session_id,
            args=args or {},
            ok=1 if ok else 0,
            risk=risk,
            output=truncate(output, MAX_STORED_OUTPUT),
            error=truncate(error, MAX_STORED_ERROR) if error else None,
            duration_ms=round(duration_ms, 2),
            approved=None if approved is None else (1 if approved else 0),
            approval_id=approval_id,
            created_at=_now(),
        )
        self.db.execute(
            "INSERT INTO tool_calls(id, mission_id, task_id, session_id, tool, args, ok, risk, output,"
            " error, duration_ms, approved, approval_id, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                record.id, record.mission_id, record.task_id, record.session_id, record.tool,
                _json(record.args), record.ok, record.risk, record.output, record.error,
                record.duration_ms, record.approved, record.approval_id, record.created_at,
            ),
        )
        return record

    def tool_history(
        self,
        *,
        limit: int = 100,
        tool: str | None = None,
        mission_id: str | None = None,
        only_failures: bool = False,
    ) -> list[ToolCallRecord]:
        sql = "SELECT * FROM tool_calls WHERE 1=1"
        params: list[Any] = []
        if tool:
            sql += " AND tool = ?"
            params.append(tool)
        if mission_id:
            sql += " AND mission_id = ?"
            params.append(mission_id)
        if only_failures:
            sql += " AND ok = 0"
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, limit))
        return [ToolCallRecord.from_row(row) for row in self.db.query(sql, params)]

    def tool_stats(self) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT tool, COUNT(*) AS calls, SUM(ok) AS ok_calls, AVG(duration_ms) AS avg_ms,"
            " MAX(created_at) AS last_at FROM tool_calls GROUP BY tool ORDER BY calls DESC"
        )
        out: list[dict[str, Any]] = []
        for row in rows:
            calls = int(row["calls"] or 0)
            ok_calls = int(row["ok_calls"] or 0)
            out.append(
                {
                    "tool": row["tool"],
                    "calls": calls,
                    "ok": ok_calls,
                    "failures": calls - ok_calls,
                    "success_rate": round(ok_calls / calls, 3) if calls else 0.0,
                    "avg_ms": round(float(row["avg_ms"] or 0.0), 1),
                    "last_used": float(row["last_at"] or 0.0),
                }
            )
        return out

    # =====================================================================
    # approvals
    # =====================================================================

    def create_approval(
        self,
        tool: str,
        risk: Risk | str,
        summary: str,
        *,
        args: dict[str, Any] | None = None,
        mission_id: str | None = None,
        task_id: str | None = None,
        expires_at: float | None = None,
        approval_id: str | None = None,
    ) -> ApprovalRecord:
        record = ApprovalRecord(
            id=approval_id or new_id("apr_"),
            tool=tool,
            risk=risk.value if isinstance(risk, Risk) else str(risk),
            summary=summary,
            mission_id=mission_id,
            task_id=task_id,
            args=args or {},
            status="pending",
            requested_at=_now(),
            expires_at=expires_at,
        )
        self.db.execute(
            "INSERT INTO approvals(id, mission_id, task_id, tool, risk, summary, args, status,"
            " requested_at, expires_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                record.id, record.mission_id, record.task_id, record.tool, record.risk,
                record.summary, _json(record.args), record.status, record.requested_at,
                record.expires_at,
            ),
        )
        return record

    def get_approval(self, approval_id: str) -> ApprovalRecord | None:
        row = self.db.query_one("SELECT * FROM approvals WHERE id = ?", (approval_id,))
        return ApprovalRecord.from_row(row) if row else None

    def decide_approval(
        self, approval_id: str, status: str, *, reason: str = "", decided_by: str = "user"
    ) -> ApprovalRecord | None:
        if status not in {"approved", "denied", "timeout", "cancelled"}:
            raise ValueError(f"invalid approval status: {status}")
        self.db.execute(
            "UPDATE approvals SET status = ?, reason = ?, decided_by = ?, decided_at = ? WHERE id = ?",
            (status, reason, decided_by, _now(), approval_id),
        )
        return self.get_approval(approval_id)

    def pending_approvals(self) -> list[ApprovalRecord]:
        rows = self.db.query("SELECT * FROM approvals WHERE status = 'pending' ORDER BY requested_at")
        return [ApprovalRecord.from_row(row) for row in rows]

    def list_approvals(self, limit: int = 100, *, status: str | None = None) -> list[ApprovalRecord]:
        if status:
            rows = self.db.query(
                "SELECT * FROM approvals WHERE status = ? ORDER BY requested_at DESC LIMIT ?",
                (status, max(1, limit)),
            )
        else:
            rows = self.db.query("SELECT * FROM approvals ORDER BY requested_at DESC LIMIT ?", (max(1, limit),))
        return [ApprovalRecord.from_row(row) for row in rows]

    # =====================================================================
    # projects and artifacts
    # =====================================================================

    def upsert_project(
        self,
        path: str | Path,
        *,
        name: str = "",
        kind: str = "",
        stack: Sequence[str] | None = None,
        description: str = "",
        meta: dict[str, Any] | None = None,
    ) -> Project:
        resolved = str(Path(path))
        now = _now()
        row = self.db.query_one("SELECT * FROM projects WHERE path = ?", (resolved,))
        if row is not None:
            project = Project.from_row(row)
            self.db.execute(
                "UPDATE projects SET name = COALESCE(NULLIF(?, ''), name), kind = ?, stack = ?,"
                " description = COALESCE(NULLIF(?, ''), description), meta = ?, updated_at = ?,"
                " last_opened = ? WHERE id = ?",
                (
                    name, kind or project.kind, _json(list(stack or project.stack), "[]"), description,
                    _json(meta if meta is not None else project.meta), now, now, project.id,
                ),
            )
            refreshed = self.get_project(project.id)
            assert refreshed is not None
            return refreshed
        project = Project(
            id=new_id("prj_"),
            name=name or Path(resolved).name,
            path=resolved,
            kind=kind,
            stack=list(stack or []),
            description=description,
            meta=meta or {},
            created_at=now,
            updated_at=now,
            last_opened=now,
        )
        self.db.execute(
            "INSERT INTO projects(id, name, path, kind, stack, description, meta, created_at,"
            " updated_at, last_opened) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                project.id, project.name, project.path, project.kind, _json(project.stack, "[]"),
                project.description, _json(project.meta), project.created_at, project.updated_at,
                project.last_opened,
            ),
        )
        return project

    def get_project(self, project_id: str) -> Project | None:
        row = self.db.query_one("SELECT * FROM projects WHERE id = ?", (project_id,))
        return Project.from_row(row) if row else None

    def get_project_by_path(self, path: str | Path) -> Project | None:
        row = self.db.query_one("SELECT * FROM projects WHERE path = ?", (str(Path(path)),))
        return Project.from_row(row) if row else None

    def list_projects(self, limit: int = 50) -> list[Project]:
        rows = self.db.query("SELECT * FROM projects ORDER BY last_opened DESC LIMIT ?", (max(1, limit),))
        return [Project.from_row(row) for row in rows]

    def update_project(self, project_id: str, **fields: Any) -> None:
        self._update("projects", project_id, fields, _PROJECT_COLUMNS, _PROJECT_JSON)

    def delete_project(self, project_id: str) -> None:
        self.db.execute("DELETE FROM projects WHERE id = ?", (project_id,))

    def add_artifact(
        self,
        kind: str,
        *,
        path: str | None = None,
        label: str = "",
        mission_id: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> Artifact:
        artifact = Artifact(
            id=new_id("art_"),
            kind=kind,
            mission_id=mission_id,
            path=str(path) if path else None,
            label=label,
            meta=meta or {},
            created_at=_now(),
        )
        self.db.execute(
            "INSERT INTO artifacts(id, mission_id, kind, path, label, meta, created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (
                artifact.id, artifact.mission_id, artifact.kind, artifact.path, artifact.label,
                _json(artifact.meta), artifact.created_at,
            ),
        )
        return artifact

    def artifacts_for_mission(self, mission_id: str) -> list[Artifact]:
        rows = self.db.query(
            "SELECT * FROM artifacts WHERE mission_id = ? ORDER BY created_at", (mission_id,)
        )
        return [Artifact.from_row(row) for row in rows]

    def recent_artifacts(self, limit: int = 50) -> list[Artifact]:
        rows = self.db.query("SELECT * FROM artifacts ORDER BY created_at DESC LIMIT ?", (max(1, limit),))
        return [Artifact.from_row(row) for row in rows]

    # =====================================================================
    # schedules and notifications (proactivity)
    # =====================================================================

    def add_schedule(
        self,
        name: str,
        prompt: str,
        *,
        kind: str = "interval",
        spec: dict[str, Any] | None = None,
        cwd: str | None = None,
        session_id: str | None = None,
        next_run_at: float | None = None,
        schedule_id: str | None = None,
        enabled: bool = True,
    ) -> Schedule:
        now = _now()
        schedule = Schedule(
            id=schedule_id or new_id("sch_"),
            name=truncate(name, 200),
            prompt=prompt,
            kind=kind,
            spec=spec or {},
            enabled=1 if enabled else 0,
            session_id=session_id,
            cwd=cwd,
            next_run_at=next_run_at,
            created_at=now,
            updated_at=now,
        )
        self.db.execute(
            "INSERT INTO schedules(id, name, prompt, kind, spec, enabled, session_id, cwd,"
            " next_run_at, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                schedule.id, schedule.name, schedule.prompt, schedule.kind, _json(schedule.spec),
                schedule.enabled, schedule.session_id, schedule.cwd, schedule.next_run_at, now, now,
            ),
        )
        return schedule

    def get_schedule(self, schedule_id: str) -> Schedule | None:
        row = self.db.query_one("SELECT * FROM schedules WHERE id = ?", (schedule_id,))
        return Schedule.from_row(row) if row else None

    def list_schedules(self, *, enabled_only: bool = False, limit: int = 100) -> list[Schedule]:
        clause = "WHERE enabled = 1" if enabled_only else ""
        rows = self.db.query(
            f"SELECT * FROM schedules {clause} ORDER BY created_at DESC LIMIT ?", (max(1, limit),)
        )
        return [Schedule.from_row(row) for row in rows]

    def due_schedules(self, now: float | None = None, limit: int = 10) -> list[Schedule]:
        reference = now if now is not None else _now()
        rows = self.db.query(
            "SELECT * FROM schedules WHERE enabled = 1 AND next_run_at IS NOT NULL"
            " AND next_run_at <= ? ORDER BY next_run_at LIMIT ?",
            (reference, max(1, limit)),
        )
        return [Schedule.from_row(row) for row in rows]

    def update_schedule(self, schedule_id: str, **fields: Any) -> None:
        allowed = {
            "name", "prompt", "kind", "spec", "enabled", "session_id", "cwd", "run_count",
            "last_run_at", "last_status", "last_error", "next_run_at", "misses",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        sets: list[str] = []
        params: list[Any] = []
        for key, value in updates.items():
            sets.append(f"{key} = ?")
            params.append(_json(value) if key == "spec" and not isinstance(value, str) else value)
        sets.append("updated_at = ?")
        params.extend([_now(), schedule_id])
        self.db.execute(f"UPDATE schedules SET {', '.join(sets)} WHERE id = ?", params)

    def record_schedule_run(
        self,
        schedule_id: str,
        *,
        status: str,
        error: str | None = None,
        next_run_at: float | None = None,
        session_id: str | None = None,
    ) -> None:
        self.db.execute(
            "UPDATE schedules SET run_count = run_count + 1, last_run_at = ?, last_status = ?,"
            " last_error = ?, next_run_at = ?, session_id = COALESCE(?, session_id), updated_at = ?"
            " WHERE id = ?",
            (
                _now(), status, truncate(error, 1_000) if error else None, next_run_at,
                session_id, _now(), schedule_id,
            ),
        )

    def delete_schedule(self, schedule_id: str) -> None:
        self.db.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))

    # -- notifications -----------------------------------------------------

    def add_notification(
        self,
        title: str,
        body: str = "",
        *,
        kind: str = "info",
        urgency: str = "normal",
        mission_id: str | None = None,
        session_id: str | None = None,
        schedule_id: str | None = None,
        notification_id: str | None = None,
    ) -> Notification:
        notification = Notification(
            id=notification_id or new_id("ntf_"),
            title=truncate(title, 300),
            body=truncate(body, 4_000),
            kind=kind,
            urgency=urgency,
            mission_id=mission_id,
            session_id=session_id,
            schedule_id=schedule_id,
            created_at=_now(),
        )
        self.db.execute(
            "INSERT INTO notifications(id, kind, title, body, mission_id, session_id, schedule_id,"
            " urgency, read, created_at) VALUES(?,?,?,?,?,?,?,?,0,?)",
            (
                notification.id, notification.kind, notification.title, notification.body,
                notification.mission_id, notification.session_id, notification.schedule_id,
                notification.urgency, notification.created_at,
            ),
        )
        return notification

    def list_notifications(self, *, limit: int = 50, unread_only: bool = False) -> list[Notification]:
        clause = "WHERE read = 0" if unread_only else ""
        rows = self.db.query(
            f"SELECT * FROM notifications {clause} ORDER BY created_at DESC LIMIT ?",
            (max(1, limit),),
        )
        return [Notification.from_row(row) for row in rows]

    def unread_notification_count(self) -> int:
        return int(self.db.scalar("SELECT COUNT(*) FROM notifications WHERE read = 0", default=0) or 0)

    def mark_notification_read(self, notification_id: str, read: bool = True) -> None:
        self.db.execute(
            "UPDATE notifications SET read = ? WHERE id = ?", (1 if read else 0, notification_id)
        )

    def mark_all_notifications_read(self) -> int:
        cursor = self.db.execute("UPDATE notifications SET read = 1 WHERE read = 0")
        return int(cursor.rowcount or 0)

    def delete_notification(self, notification_id: str) -> None:
        self.db.execute("DELETE FROM notifications WHERE id = ?", (notification_id,))


    # =====================================================================
    # reporting
    # =====================================================================

    def mission_report(self, mission_id: str) -> dict[str, Any] | None:
        mission = self.get_mission(mission_id)
        if mission is None:
            return None
        tasks = self.tasks_for_mission(mission_id)
        return {
            "mission": mission.to_dict(),
            "steps": [task.to_dict() for task in tasks],
            "progress": self.task_progress(mission_id),
            "observations": [observation.to_dict() for observation in self.observations_for(mission_id, 50)],
            "tool_calls": [
                record.to_dict() for record in self.tool_history(mission_id=mission_id, limit=100)
            ],
            "artifacts": [artifact.to_dict() for artifact in self.artifacts_for_mission(mission_id)],
        }

    def overview(self) -> dict[str, Any]:
        stats = self.db.stats()
        counts = stats.get("tables", {})
        active_row = self.db.query(
            "SELECT status, COUNT(*) AS n FROM missions GROUP BY status"
        )
        return {
            "generated_at": iso_now(),
            "database": stats,
            "sessions": counts.get("sessions", 0),
            "messages": counts.get("messages", 0),
            "missions": counts.get("missions", 0),
            "missions_by_status": {row["status"]: int(row["n"]) for row in active_row},
            "notes": counts.get("notes", 0),
            "experiences": counts.get("experiences", 0),
            "tool_calls": counts.get("tool_calls", 0),
            "pending_approvals": len(self.pending_approvals()),
        }

    # =====================================================================
    # internal
    # =====================================================================

    def _update(
        self,
        table: str,
        row_id: str,
        fields: dict[str, Any],
        allowed: set[str],
        json_fields: set[str],
    ) -> None:
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        sets: list[str] = []
        params: list[Any] = []
        for key, value in updates.items():
            sets.append(f"{key} = ?")
            params.append(_json(value) if key in json_fields and not isinstance(value, str) else value)
        if table != "meta":
            sets.append("updated_at = ?")
            params.append(_now())
        params.append(row_id)
        self.db.execute(f"UPDATE {table} SET {', '.join(sets)} WHERE id = ?", params)


# ---------------------------------------------------------------------------
# FTS helpers
# ---------------------------------------------------------------------------


def build_fts_query(text: str, *, max_terms: int = 12, prefix: bool = True) -> str:
    """Turn free text into a safe FTS5 MATCH expression.

    Every term is quoted, so user punctuation can never be interpreted as FTS
    syntax. Terms are OR-ed to keep recall high; BM25 then ranks.
    """
    tokens = tokenize(text)[:max_terms]
    if not tokens:
        return ""
    parts: list[str] = []
    for token in tokens:
        clean = token.replace('"', "").replace("*", "")
        if not clean:
            continue
        parts.append(f'"{clean}"*' if prefix else f'"{clean}"')
    return " OR ".join(parts)


__all__ = ["MemoryStore", "build_fts_query", "MAX_STORED_OUTPUT", "MAX_STORED_ERROR"]
