"""SQLite schema definition and forward-only migrations.

Design notes
------------
* One database file, WAL mode, foreign keys enforced.
* ``notes`` is the long-term semantic memory. It is mirrored into an FTS5
  external-content index via triggers so keyword search and structured queries
  never drift apart.
* Every table that a mission writes carries enough provenance (parent ids,
  timestamps, mission links) to reconstruct "what happened and why" after the
  fact — that is what the reports and the learning loop read.
* Migrations are forward-only and numbered. A database from the future is refused
  rather than half-read.
"""

from __future__ import annotations

SCHEMA_VERSION = 2

#: Applied in order, each exactly once, tracked in ``meta.schema_version``.
MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        r"""
-- ===========================================================================
--  meta
-- ===========================================================================
CREATE TABLE IF NOT EXISTS meta (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL
);

-- ===========================================================================
--  conversation
-- ===========================================================================
CREATE TABLE IF NOT EXISTS sessions (
    id              TEXT PRIMARY KEY,
    title           TEXT NOT NULL DEFAULT '',
    summary         TEXT NOT NULL DEFAULT '',
    active_model    TEXT,
    message_count   INTEGER NOT NULL DEFAULT 0,
    archived        INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    id              TEXT PRIMARY KEY,
    session_id      TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role            TEXT NOT NULL,
    content         TEXT NOT NULL DEFAULT '',
    reasoning       TEXT NOT NULL DEFAULT '',
    mission_id      TEXT,
    tool_name       TEXT,
    tool_call_id    TEXT,
    model           TEXT,
    tokens_in       INTEGER NOT NULL DEFAULT 0,
    tokens_out      INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL,
    meta            TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_mission ON messages(mission_id);

-- ===========================================================================
--  missions and their task graph
-- ===========================================================================
CREATE TABLE IF NOT EXISTS missions (
    id              TEXT PRIMARY KEY,
    session_id      TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    parent_id       TEXT,
    goal            TEXT NOT NULL,
    intent          TEXT NOT NULL DEFAULT '',
    kind            TEXT NOT NULL DEFAULT 'mission',
    status          TEXT NOT NULL DEFAULT 'pending',
    phase           TEXT NOT NULL DEFAULT 'observe',
    complexity      TEXT NOT NULL DEFAULT 'moderate',
    model_role      TEXT NOT NULL DEFAULT 'reasoning',
    plan            TEXT NOT NULL DEFAULT '{}',
    rationale       TEXT NOT NULL DEFAULT '',
    summary         TEXT NOT NULL DEFAULT '',
    context         TEXT NOT NULL DEFAULT '{}',
    iterations      INTEGER NOT NULL DEFAULT 0,
    tool_calls      INTEGER NOT NULL DEFAULT 0,
    replans         INTEGER NOT NULL DEFAULT 0,
    tokens_in       INTEGER NOT NULL DEFAULT 0,
    tokens_out      INTEGER NOT NULL DEFAULT 0,
    cost_usd        REAL NOT NULL DEFAULT 0,
    error           TEXT,
    created_at      REAL NOT NULL,
    started_at      REAL,
    finished_at     REAL,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_missions_status ON missions(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_missions_session ON missions(session_id, created_at DESC);

CREATE TABLE IF NOT EXISTS tasks (
    id              TEXT PRIMARY KEY,
    mission_id      TEXT NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
    seq             INTEGER NOT NULL DEFAULT 0,
    title           TEXT NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    tool            TEXT,
    args            TEXT NOT NULL DEFAULT '{}',
    depends_on      TEXT NOT NULL DEFAULT '[]',
    acceptance      TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'pending',
    attempts        INTEGER NOT NULL DEFAULT 0,
    result          TEXT,
    evidence        TEXT NOT NULL DEFAULT '',
    error           TEXT,
    artifacts       TEXT NOT NULL DEFAULT '[]',
    started_at      REAL,
    finished_at     REAL,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_mission ON tasks(mission_id, seq);

CREATE TABLE IF NOT EXISTS observations (
    id              TEXT PRIMARY KEY,
    mission_id      TEXT,
    session_id      TEXT,
    kind            TEXT NOT NULL,
    summary         TEXT NOT NULL,
    data            TEXT NOT NULL DEFAULT '{}',
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_observations_mission ON observations(mission_id, created_at);

-- ===========================================================================
--  long-term memory
-- ===========================================================================
CREATE TABLE IF NOT EXISTS notes (
    id              TEXT PRIMARY KEY,
    kind            TEXT NOT NULL DEFAULT 'fact',
    scope           TEXT NOT NULL DEFAULT 'global',
    title           TEXT NOT NULL DEFAULT '',
    content         TEXT NOT NULL,
    tags            TEXT NOT NULL DEFAULT '[]',
    salience        REAL NOT NULL DEFAULT 0.5,
    source          TEXT NOT NULL DEFAULT 'agent',
    mission_id      TEXT,
    pinned          INTEGER NOT NULL DEFAULT 0,
    archived        INTEGER NOT NULL DEFAULT 0,
    use_count       INTEGER NOT NULL DEFAULT 0,
    last_used_at    REAL,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL,
    fingerprint     TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_notes_scope ON notes(scope, archived, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_notes_recall ON notes(salience DESC, last_used_at DESC);
CREATE INDEX IF NOT EXISTS idx_notes_kind ON notes(kind, archived);

CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
    title,
    content,
    tags,
    content='notes',
    content_rowid='rowid',
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
    INSERT INTO notes_fts(rowid, title, content, tags)
    VALUES (new.rowid, new.title, new.content, new.tags);
END;

CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, title, content, tags)
    VALUES ('delete', old.rowid, old.title, old.content, old.tags);
END;

CREATE TRIGGER IF NOT EXISTS notes_au AFTER UPDATE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, title, content, tags)
    VALUES ('delete', old.rowid, old.title, old.content, old.tags);
    INSERT INTO notes_fts(rowid, title, content, tags)
    VALUES (new.rowid, new.title, new.content, new.tags);
END;

CREATE TABLE IF NOT EXISTS note_embeddings (
    note_id         TEXT PRIMARY KEY REFERENCES notes(id) ON DELETE CASCADE,
    backend         TEXT NOT NULL,
    dim             INTEGER NOT NULL,
    vector          BLOB NOT NULL,
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_note_embeddings_backend ON note_embeddings(backend);

CREATE TABLE IF NOT EXISTS preferences (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'string',
    confidence      REAL NOT NULL DEFAULT 0.5,
    provenance      TEXT NOT NULL DEFAULT '',
    updated_at      REAL NOT NULL
);

-- ===========================================================================
--  learning
-- ===========================================================================
CREATE TABLE IF NOT EXISTS experiences (
    id              TEXT PRIMARY KEY,
    signature       TEXT NOT NULL,
    goal            TEXT NOT NULL,
    strategy        TEXT NOT NULL DEFAULT '',
    tools           TEXT NOT NULL DEFAULT '[]',
    outcome         TEXT NOT NULL DEFAULT 'unknown',
    success         INTEGER NOT NULL DEFAULT 0,
    score           REAL NOT NULL DEFAULT 0,
    lessons         TEXT NOT NULL DEFAULT '',
    failures        TEXT NOT NULL DEFAULT '[]',
    duration_s      REAL NOT NULL DEFAULT 0,
    cost_usd        REAL NOT NULL DEFAULT 0,
    tool_calls      INTEGER NOT NULL DEFAULT 0,
    mission_id      TEXT,
    reusable        INTEGER NOT NULL DEFAULT 1,
    use_count       INTEGER NOT NULL DEFAULT 0,
    last_used_at    REAL,
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_experiences_sig ON experiences(signature, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_experiences_success ON experiences(success DESC, score DESC);

CREATE TABLE IF NOT EXISTS error_patterns (
    id              TEXT PRIMARY KEY,
    signature       TEXT NOT NULL UNIQUE,
    tool            TEXT,
    error_type      TEXT,
    message         TEXT NOT NULL DEFAULT '',
    occurrences     INTEGER NOT NULL DEFAULT 1,
    resolution      TEXT NOT NULL DEFAULT '',
    resolved        INTEGER NOT NULL DEFAULT 0,
    first_seen      REAL NOT NULL,
    last_seen       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_error_patterns_count ON error_patterns(occurrences DESC, last_seen DESC);

-- ===========================================================================
--  audit trail
-- ===========================================================================
CREATE TABLE IF NOT EXISTS tool_calls (
    id              TEXT PRIMARY KEY,
    mission_id      TEXT,
    task_id         TEXT,
    session_id      TEXT,
    tool            TEXT NOT NULL,
    args            TEXT NOT NULL DEFAULT '{}',
    ok              INTEGER NOT NULL DEFAULT 0,
    risk            TEXT NOT NULL DEFAULT 'low',
    output          TEXT NOT NULL DEFAULT '',
    error           TEXT,
    duration_ms     REAL NOT NULL DEFAULT 0,
    approved        INTEGER,
    approval_id     TEXT,
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tool_calls_tool ON tool_calls(tool, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_tool_calls_mission ON tool_calls(mission_id, created_at);

CREATE TABLE IF NOT EXISTS approvals (
    id              TEXT PRIMARY KEY,
    mission_id      TEXT,
    task_id         TEXT,
    tool            TEXT NOT NULL,
    risk            TEXT NOT NULL,
    summary         TEXT NOT NULL,
    args            TEXT NOT NULL DEFAULT '{}',
    status          TEXT NOT NULL DEFAULT 'pending',
    reason          TEXT NOT NULL DEFAULT '',
    decided_by      TEXT NOT NULL DEFAULT '',
    requested_at    REAL NOT NULL,
    expires_at      REAL,
    decided_at      REAL
);
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status, requested_at DESC);

-- ===========================================================================
--  projects and artifacts
-- ===========================================================================
CREATE TABLE IF NOT EXISTS projects (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    path            TEXT NOT NULL UNIQUE,
    kind            TEXT NOT NULL DEFAULT '',
    stack           TEXT NOT NULL DEFAULT '[]',
    description     TEXT NOT NULL DEFAULT '',
    meta            TEXT NOT NULL DEFAULT '{}',
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL,
    last_opened     REAL
);
CREATE INDEX IF NOT EXISTS idx_projects_opened ON projects(last_opened DESC);

CREATE TABLE IF NOT EXISTS artifacts (
    id              TEXT PRIMARY KEY,
    mission_id      TEXT,
    kind            TEXT NOT NULL,
    path            TEXT,
    label           TEXT NOT NULL DEFAULT '',
    meta            TEXT NOT NULL DEFAULT '{}',
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artifacts_mission ON artifacts(mission_id, created_at);
""",
    ),
    (
        # v2 — proactivity: scheduled work and the notifications it produces.
        2,
        r"""
CREATE TABLE IF NOT EXISTS schedules (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    prompt          TEXT NOT NULL,
    kind            TEXT NOT NULL,               -- interval | daily | once | watch
    spec            TEXT NOT NULL DEFAULT '{}',  -- {"seconds":900} | {"at":"09:00"} | {"epoch":..} | {"path":..}
    enabled         INTEGER NOT NULL DEFAULT 1,
    session_id      TEXT,
    cwd             TEXT,
    run_count       INTEGER NOT NULL DEFAULT 0,
    last_run_at     REAL,
    last_status     TEXT,
    last_error      TEXT,
    next_run_at     REAL,
    misses          INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_schedules_due ON schedules(enabled, next_run_at);
CREATE INDEX IF NOT EXISTS idx_schedules_created ON schedules(created_at DESC);

CREATE TABLE IF NOT EXISTS notifications (
    id              TEXT PRIMARY KEY,
    kind            TEXT NOT NULL DEFAULT 'info',    -- info | mission | approval | error | schedule
    title           TEXT NOT NULL,
    body            TEXT NOT NULL DEFAULT '',
    mission_id      TEXT,
    session_id      TEXT,
    schedule_id     TEXT,
    urgency         TEXT NOT NULL DEFAULT 'normal',  -- low | normal | high
    read            INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notifications_unread ON notifications(read, created_at DESC);
""",
    ),
]
