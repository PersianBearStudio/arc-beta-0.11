//! SQLite storage — the same `data/arc.db` schema the Python core used, so the
//! existing conversations, artifacts and memories stay readable and writable.

use crate::bus::now;
use rusqlite::{params, Connection, OptionalExtension};
use serde::Serialize;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::Path;
use std::sync::Mutex;

#[derive(Clone, Debug, Serialize)]
pub struct Session {
    pub id: String,
    pub title: String,
    pub summary: String,
    pub active_model: Option<String>,
    pub message_count: i64,
    pub archived: i64,
    pub created_at: f64,
    pub updated_at: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct Message {
    pub id: String,
    pub session_id: String,
    pub role: String,
    pub content: String,
    pub reasoning: String,
    pub mission_id: Option<String>,
    pub tool_name: Option<String>,
    pub tool_call_id: Option<String>,
    pub model: Option<String>,
    pub tokens_in: i64,
    pub tokens_out: i64,
    pub created_at: f64,
    pub meta: Value,
}

#[derive(Clone, Debug, Serialize)]
pub struct Artifact {
    pub id: String,
    pub mission_id: Option<String>,
    pub kind: String,
    pub path: Option<String>,
    pub label: String,
    pub meta: Value,
    pub created_at: f64,
}

#[derive(Clone, Debug, Serialize)]
pub struct ToolStatsRow {
    pub calls: i64,
    pub successes: i64,
    pub failures: i64,
    pub blocked: i64,
    pub success_rate: f64,
    pub avg_ms: f64,
}

impl Default for ToolStatsRow {
    fn default() -> Self {
        Self {
            calls: 0,
            successes: 0,
            failures: 0,
            blocked: 0,
            success_rate: 0.0,
            avg_ms: 0.0,
        }
    }
}

pub fn new_id(prefix: &str) -> String {
    let id = uuid::Uuid::new_v4().simple().to_string();
    format!("{prefix}{}", &id[..id.len().min(20)])
}

pub struct Store {
    conn: Mutex<Connection>,
}

fn json_text(value: &Value) -> String {
    serde_json::to_string(value).unwrap_or_else(|_| "{}".to_string())
}

fn parse_json(text: Option<String>) -> Value {
    text.and_then(|t| serde_json::from_str(&t).ok()).unwrap_or(Value::Null)
}

const SCHEMA: &str = r#"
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
CREATE TABLE IF NOT EXISTS artifacts (
    id              TEXT PRIMARY KEY,
    mission_id      TEXT,
    kind            TEXT NOT NULL,
    path            TEXT,
    label           TEXT NOT NULL DEFAULT '',
    meta            TEXT NOT NULL DEFAULT '{}',
    created_at      REAL NOT NULL
);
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
CREATE TABLE IF NOT EXISTS observations (
    id              TEXT PRIMARY KEY,
    mission_id      TEXT,
    session_id      TEXT,
    kind            TEXT NOT NULL,
    summary         TEXT NOT NULL,
    data            TEXT NOT NULL DEFAULT '{}',
    created_at      REAL NOT NULL
);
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
CREATE TABLE IF NOT EXISTS note_embeddings (
    note_id         TEXT PRIMARY KEY REFERENCES notes(id) ON DELETE CASCADE,
    backend         TEXT NOT NULL,
    dim             INTEGER NOT NULL,
    vector          BLOB NOT NULL,
    created_at      REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS preferences (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'string',
    confidence      REAL NOT NULL DEFAULT 0.5,
    provenance      TEXT NOT NULL DEFAULT '',
    updated_at      REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
    id              TEXT PRIMARY KEY,
    kind            TEXT NOT NULL DEFAULT 'info',
    title           TEXT NOT NULL,
    body            TEXT NOT NULL DEFAULT '',
    mission_id      TEXT,
    session_id      TEXT,
    schedule_id     TEXT,
    urgency         TEXT NOT NULL DEFAULT 'normal',
    read            INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS schedules (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    prompt          TEXT NOT NULL,
    kind            TEXT NOT NULL,
    spec            TEXT NOT NULL DEFAULT '{}',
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
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_mission ON messages(mission_id);
CREATE INDEX IF NOT EXISTS idx_missions_session ON missions(session_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_missions_status ON missions(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_mission ON tasks(mission_id, seq);
CREATE INDEX IF NOT EXISTS idx_tool_calls_mission ON tool_calls(mission_id, created_at);
CREATE INDEX IF NOT EXISTS idx_tool_calls_tool ON tool_calls(tool, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_artifacts_mission ON artifacts(mission_id, created_at);
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status, requested_at DESC);
CREATE INDEX IF NOT EXISTS idx_observations_mission ON observations(mission_id, created_at);
CREATE INDEX IF NOT EXISTS idx_notes_kind ON notes(kind, archived);
CREATE INDEX IF NOT EXISTS idx_notes_recall ON notes(salience DESC, last_used_at DESC);
CREATE INDEX IF NOT EXISTS idx_notes_scope ON notes(scope, archived, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_note_embeddings_backend ON note_embeddings(backend);
CREATE INDEX IF NOT EXISTS idx_notifications_unread ON notifications(read, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_schedules_due ON schedules(enabled, next_run_at);
CREATE INDEX IF NOT EXISTS idx_schedules_created ON schedules(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_projects_opened ON projects(last_opened DESC);
CREATE INDEX IF NOT EXISTS idx_experiences_sig ON experiences(signature, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_experiences_success ON experiences(success DESC, score DESC);
CREATE INDEX IF NOT EXISTS idx_error_patterns_count ON error_patterns(occurrences DESC, last_seen DESC);
"#;

const SCHEMA_FTS: &str = r#"
CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
    title, content, tags, content='notes', content_rowid='rowid',
    tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
    INSERT INTO notes_fts(rowid, title, content, tags) VALUES (new.rowid, new.title, new.content, new.tags);
END;
CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, title, content, tags) VALUES ('delete', old.rowid, old.title, old.content, old.tags);
END;
CREATE TRIGGER IF NOT EXISTS notes_au AFTER UPDATE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, title, content, tags) VALUES ('delete', old.rowid, old.title, old.content, old.tags);
    INSERT INTO notes_fts(rowid, title, content, tags) VALUES (new.rowid, new.title, new.content, new.tags);
END;
"#;

impl Store {
    pub fn open(path: &Path) -> Result<Store, String> {
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let conn = Connection::open(path).map_err(|e| format!("cannot open database: {e}"))?;
        let _ = conn.busy_timeout(std::time::Duration::from_millis(5000));
        let _ = conn.pragma_update(None, "journal_mode", "WAL");
        if let Err(error) = conn.execute_batch(SCHEMA) {
            return Err(format!("cannot prepare the database schema: {error}"));
        }
        let _ = conn.execute_batch(SCHEMA_FTS);
        Ok(Store {
            conn: Mutex::new(conn),
        })
    }

    fn with<T>(&self, f: impl FnOnce(&Connection) -> rusqlite::Result<T>) -> Option<T> {
        let guard = self.conn.lock().ok()?;
        f(&guard).ok()
    }

    // -- sessions -------------------------------------------------------

    fn row_to_session(row: &rusqlite::Row<'_>) -> rusqlite::Result<Session> {
        Ok(Session {
            id: row.get("id")?,
            title: row.get("title")?,
            summary: row.get("summary")?,
            active_model: row.get("active_model")?,
            message_count: row.get("message_count")?,
            archived: row.get("archived")?,
            created_at: row.get("created_at")?,
            updated_at: row.get("updated_at")?,
        })
    }

    pub fn ensure_session(&self, session_id: Option<&str>, title: &str) -> Session {
        let id = match session_id {
            Some(value) if !value.is_empty() => value.to_string(),
            _ => new_id("ses_"),
        };
        if let Some(existing) = self.get_session(&id) {
            if !title.is_empty() && existing.title.is_empty() {
                self.update_session_title(&id, title);
                if let Some(updated) = self.get_session(&id) {
                    return updated;
                }
            }
            return existing;
        }
        let ts = now();
        let _ = self.with(|c| {
            c.execute(
                "INSERT OR IGNORE INTO sessions(id, title, created_at, updated_at) VALUES(?,?,?,?)",
                params![id, title, ts, ts],
            )
        });
        Session {
            id,
            title: title.to_string(),
            summary: String::new(),
            active_model: None,
            message_count: 0,
            archived: 0,
            created_at: ts,
            updated_at: ts,
        }
    }

    pub fn get_session(&self, session_id: &str) -> Option<Session> {
        self.with(|c| {
            c.query_row(
                "SELECT * FROM sessions WHERE id = ?",
                params![session_id],
                Self::row_to_session,
            )
            .optional()
        })
        .flatten()
    }

    pub fn list_sessions(&self, limit: usize) -> Vec<Session> {
        self.with(|c| {
            let mut stmt = c.prepare(
                "SELECT * FROM sessions WHERE archived = 0 ORDER BY updated_at DESC LIMIT ?",
            )?;
            let rows = stmt.query_map(params![limit as i64], Self::row_to_session)?;
            Ok(rows.filter_map(|r| r.ok()).collect())
        })
        .unwrap_or_default()
    }

    pub fn update_session_title(&self, session_id: &str, title: &str) {
        let _ = self.with(|c| {
            c.execute(
                "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
                params![title, now(), session_id],
            )
        });
    }

    pub fn delete_session(&self, session_id: &str) {
        let _ = self.with(|c| {
            c.execute("DELETE FROM messages WHERE session_id = ?", params![session_id])?;
            c.execute("DELETE FROM sessions WHERE id = ?", params![session_id])
        });
    }

    pub fn touch_session(&self, session_id: &str) {
        let _ = self.with(|c| {
            c.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                params![now(), session_id],
            )
        });
    }

    pub fn bump_message_count(&self, session_id: &str, delta: i64) {
        let _ = self.with(|c| {
            c.execute(
                "UPDATE sessions SET message_count = MAX(0, message_count + ?), updated_at = ? WHERE id = ?",
                params![delta, now(), session_id],
            )
        });
    }

    // -- messages -------------------------------------------------------

    fn row_to_message(row: &rusqlite::Row<'_>) -> rusqlite::Result<Message> {
        let meta_text: Option<String> = row.get("meta")?;
        Ok(Message {
            id: row.get("id")?,
            session_id: row.get("session_id")?,
            role: row.get("role")?,
            content: row.get("content")?,
            reasoning: row.get("reasoning")?,
            mission_id: row.get("mission_id")?,
            tool_name: row.get("tool_name")?,
            tool_call_id: row.get("tool_call_id")?,
            model: row.get("model")?,
            tokens_in: row.get("tokens_in")?,
            tokens_out: row.get("tokens_out")?,
            created_at: row.get("created_at")?,
            meta: parse_json(meta_text).as_object().cloned().map(Value::Object).unwrap_or_else(|| json!({})),
        })
    }

    pub fn add_message(
        &self,
        session_id: &str,
        role: &str,
        content: &str,
        reasoning: &str,
        mission_id: Option<&str>,
        model: Option<&str>,
        tokens_in: i64,
        tokens_out: i64,
        meta: &Value,
    ) -> Message {
        let message = Message {
            id: new_id("msg_"),
            session_id: session_id.to_string(),
            role: role.to_string(),
            content: content.to_string(),
            reasoning: reasoning.to_string(),
            mission_id: mission_id.map(String::from),
            tool_name: None,
            tool_call_id: None,
            model: model.map(String::from),
            tokens_in,
            tokens_out,
            created_at: now(),
            meta: if meta.is_null() { json!({}) } else { meta.clone() },
        };
        let meta_text = json_text(&message.meta);
        let _ = self.with(|c| {
            c.execute(
                "INSERT INTO messages(id, session_id, role, content, reasoning, mission_id, model, tokens_in, tokens_out, created_at, meta) \
                 VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                params![
                    message.id,
                    message.session_id,
                    message.role,
                    message.content,
                    message.reasoning,
                    message.mission_id,
                    message.model,
                    message.tokens_in,
                    message.tokens_out,
                    message.created_at,
                    meta_text
                ],
            )
        });
        self.bump_message_count(session_id, 1);
        message
    }

    pub fn messages(&self, session_id: &str, limit: usize) -> Vec<Message> {
        self.with(|c| {
            let mut stmt = c.prepare(
                "SELECT * FROM messages WHERE session_id = ? ORDER BY created_at ASC, rowid ASC LIMIT ?",
            )?;
            let rows = stmt.query_map(params![session_id, limit as i64], Self::row_to_message)?;
            Ok(rows.filter_map(|r| r.ok()).collect())
        })
        .unwrap_or_default()
    }

    pub fn recent_messages(&self, session_id: &str, limit: usize) -> Vec<Message> {
        let mut all = self.messages(session_id, 2000);
        if all.len() > limit {
            all = all.split_off(all.len() - limit);
        }
        all
    }

    pub fn message_count(&self, session_id: &str) -> i64 {
        self.with(|c| {
            c.query_row(
                "SELECT COUNT(*) FROM messages WHERE session_id = ?",
                params![session_id],
                |r| r.get(0),
            )
        })
        .unwrap_or(0)
    }

    // -- artifacts ------------------------------------------------------

    fn row_to_artifact(row: &rusqlite::Row<'_>) -> rusqlite::Result<Artifact> {
        let meta_text: Option<String> = row.get("meta")?;
        Ok(Artifact {
            id: row.get("id")?,
            mission_id: row.get("mission_id")?,
            kind: row.get("kind")?,
            path: row.get("path")?,
            label: row.get("label")?,
            meta: parse_json(meta_text).as_object().cloned().map(Value::Object).unwrap_or_else(|| json!({})),
            created_at: row.get("created_at")?,
        })
    }

    pub fn add_artifact(&self, kind: &str, path: Option<&str>, label: &str, mission_id: Option<&str>, meta: &Value) -> Artifact {
        let artifact = Artifact {
            id: new_id("art_"),
            mission_id: mission_id.map(String::from),
            kind: kind.to_string(),
            path: path.map(String::from),
            label: label.to_string(),
            meta: if meta.is_null() { json!({}) } else { meta.clone() },
            created_at: now(),
        };
        let meta_text = json_text(&artifact.meta);
        let _ = self.with(|c| {
            c.execute(
                "INSERT INTO artifacts(id, mission_id, kind, path, label, meta, created_at) VALUES(?,?,?,?,?,?,?)",
                params![artifact.id, artifact.mission_id, artifact.kind, artifact.path, artifact.label, meta_text, artifact.created_at],
            )
        });
        artifact
    }

    pub fn artifact(&self, artifact_id: &str) -> Option<Artifact> {
        self.with(|c| {
            c.query_row(
                "SELECT * FROM artifacts WHERE id = ?",
                params![artifact_id],
                Self::row_to_artifact,
            )
            .optional()
        })
        .flatten()
    }

    pub fn recent_artifacts(&self, limit: usize) -> Vec<Artifact> {
        self.with(|c| {
            let mut stmt = c.prepare("SELECT * FROM artifacts ORDER BY created_at DESC LIMIT ?")?;
            let rows = stmt.query_map(params![limit as i64], Self::row_to_artifact)?;
            Ok(rows.filter_map(|r| r.ok()).collect())
        })
        .unwrap_or_default()
    }

    pub fn artifacts_for_mission(&self, mission_id: &str) -> Vec<Artifact> {
        self.with(|c| {
            let mut stmt = c.prepare(
                "SELECT * FROM artifacts WHERE mission_id = ? ORDER BY created_at ASC LIMIT 100",
            )?;
            let rows = stmt.query_map(params![mission_id], Self::row_to_artifact)?;
            Ok(rows.filter_map(|r| r.ok()).collect())
        })
        .unwrap_or_default()
    }

    // -- missions -------------------------------------------------------

    pub fn create_mission(&self, id: &str, session_id: &str, goal: &str) -> Value {
        let ts = now();
        let _ = self.with(|c| {
            c.execute(
                "INSERT OR REPLACE INTO missions(id, session_id, goal, intent, kind, status, phase, complexity, model_role, plan, rationale, summary, context, iterations, tool_calls, replans, tokens_in, tokens_out, cost_usd, error, created_at, started_at, finished_at, updated_at) \
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,0,0,0,0,0,0,NULL,?,?,NULL,?)",
                params![id, session_id, goal, "mission", "mission", "running", "execute", "moderate", "reasoning", "{}", "", "", "{}", ts, ts, ts],
            )
        });
        self.get_mission(id).unwrap_or_else(|| json!({ "id": id, "goal": goal, "status": "running" }))
    }

    pub fn finish_mission(
        &self,
        id: &str,
        status: &str,
        summary: &str,
        kind: &str,
        iterations: i64,
        tool_calls: i64,
        tokens_in: i64,
        tokens_out: i64,
        error: Option<&str>,
    ) {
        let ts = now();
        let _ = self.with(|c| {
            c.execute(
                "UPDATE missions SET status = ?, summary = ?, kind = ?, iterations = ?, tool_calls = ?, tokens_in = ?, tokens_out = ?, error = ?, finished_at = ?, updated_at = ?, phase = 'done' WHERE id = ?",
                params![status, summary, kind, iterations, tool_calls, tokens_in, tokens_out, error, ts, ts, id],
            )
        });
    }

    pub fn fail_stale_missions(&self, reason: &str) -> usize {
        let ts = now();
        self.with(|c| {
            c.execute(
                "UPDATE missions SET status = 'failed', error = ?, finished_at = ?, updated_at = ?, phase = 'done' WHERE status = 'running'",
                params![reason, ts, ts],
            )
        })
        .unwrap_or(0)
    }

    fn row_to_mission(row: &rusqlite::Row<'_>) -> rusqlite::Result<Value> {
        let plan_text: Option<String> = row.get("plan")?;
        let context_text: Option<String> = row.get("context")?;
        Ok(json!({
            "id": row.get::<_, String>("id")?,
            "session_id": row.get::<_, Option<String>>("session_id")?,
            "parent_id": row.get::<_, Option<String>>("parent_id")?,
            "goal": row.get::<_, String>("goal")?,
            "intent": row.get::<_, String>("intent")?,
            "kind": row.get::<_, String>("kind")?,
            "status": row.get::<_, String>("status")?,
            "phase": row.get::<_, String>("phase")?,
            "complexity": row.get::<_, String>("complexity")?,
            "model_role": row.get::<_, String>("model_role")?,
            "plan": parse_json(plan_text),
            "rationale": row.get::<_, String>("rationale")?,
            "summary": row.get::<_, String>("summary")?,
            "context": parse_json(context_text),
            "iterations": row.get::<_, i64>("iterations")?,
            "tool_calls": row.get::<_, i64>("tool_calls")?,
            "replans": row.get::<_, i64>("replans")?,
            "tokens_in": row.get::<_, i64>("tokens_in")?,
            "tokens_out": row.get::<_, i64>("tokens_out")?,
            "cost_usd": row.get::<_, f64>("cost_usd")?,
            "error": row.get::<_, Option<String>>("error")?,
            "created_at": row.get::<_, f64>("created_at")?,
            "started_at": row.get::<_, Option<f64>>("started_at")?,
            "finished_at": row.get::<_, Option<f64>>("finished_at")?,
            "updated_at": row.get::<_, f64>("updated_at")?,
        }))
    }

    pub fn get_mission(&self, id: &str) -> Option<Value> {
        self.with(|c| {
            c.query_row("SELECT * FROM missions WHERE id = ?", params![id], Self::row_to_mission)
                .optional()
        })
        .flatten()
    }

    pub fn list_missions(&self, limit: usize, status: Option<&str>) -> Vec<Value> {
        self.with(|c| {
            let rows: Vec<Value> = match status {
                Some(value) => {
                    let mut stmt = c.prepare(
                        "SELECT * FROM missions WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                    )?;
                    let mapped = stmt.query_map(params![value, limit as i64], Self::row_to_mission)?;
                    mapped.filter_map(|r| r.ok()).collect()
                }
                None => {
                    let mut stmt = c.prepare("SELECT * FROM missions ORDER BY updated_at DESC LIMIT ?")?;
                    let mapped = stmt.query_map(params![limit as i64], Self::row_to_mission)?;
                    mapped.filter_map(|r| r.ok()).collect()
                }
            };
            Ok(rows)
        })
        .unwrap_or_default()
    }

    // -- tool calls -----------------------------------------------------

    #[allow(clippy::too_many_arguments)]
    pub fn record_tool_call(
        &self,
        id: &str,
        mission_id: Option<&str>,
        task_id: Option<&str>,
        session_id: Option<&str>,
        tool: &str,
        args: &Value,
        ok: bool,
        risk: &str,
        output: &str,
        error: Option<&str>,
        duration_ms: f64,
        approved: Option<bool>,
    ) {
        let _ = self.with(|c| {
            c.execute(
                "INSERT OR REPLACE INTO tool_calls(id, mission_id, task_id, session_id, tool, args, ok, risk, output, error, duration_ms, approved, approval_id, created_at) \
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,NULL,?)",
                params![
                    id,
                    mission_id,
                    task_id,
                    session_id,
                    tool,
                    json_text(args),
                    if ok { 1 } else { 0 },
                    risk,
                    output,
                    error,
                    duration_ms,
                    approved.map(|v| if v { 1 } else { 0 }),
                    now()
                ],
            )
        });
    }

    pub fn tool_history(&self, limit: usize, tool: Option<&str>, mission_id: Option<&str>) -> Vec<Value> {
        self.with(|c| {
            let mut stmt = c.prepare(
                "SELECT * FROM tool_calls WHERE (?1 IS NULL OR tool = ?1) AND (?2 IS NULL OR mission_id = ?2) ORDER BY created_at DESC LIMIT ?3",
            )?;
            let rows = stmt.query_map(params![tool, mission_id, limit as i64], |row| {
                let args_text: Option<String> = row.get("args")?;
                Ok(json!({
                    "id": row.get::<_, String>("id")?,
                    "tool": row.get::<_, String>("tool")?,
                    "mission_id": row.get::<_, Option<String>>("mission_id")?,
                    "task_id": row.get::<_, Option<String>>("task_id")?,
                    "args": parse_json(args_text),
                    "ok": row.get::<_, i64>("ok")?,
                    "risk": row.get::<_, String>("risk")?,
                    "output": row.get::<_, String>("output")?,
                    "error": row.get::<_, Option<String>>("error")?,
                    "duration_ms": row.get::<_, f64>("duration_ms")?,
                    "approved": row.get::<_, Option<i64>>("approved")?,
                    "created_at": row.get::<_, f64>("created_at")?,
                }))
            })?;
            Ok(rows.filter_map(|r| r.ok()).collect())
        })
        .unwrap_or_default()
    }

    pub fn tool_stats(&self) -> HashMap<String, ToolStatsRow> {
        let mut out: HashMap<String, ToolStatsRow> = HashMap::new();
        if let Some(rows) = self.with(|c| {
            let mut stmt = c.prepare(
                "SELECT tool, COUNT(*) AS calls, SUM(ok) AS ok, AVG(duration_ms) AS avg_ms FROM tool_calls GROUP BY tool",
            )?;
            let mapped = stmt.query_map([], |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, i64>(1)?,
                    row.get::<_, i64>(2)?,
                    row.get::<_, f64>(3)?,
                ))
            })?;
            Ok(mapped.filter_map(|r| r.ok()).collect::<Vec<_>>())
        }) {
            for (tool, calls, ok, avg_ms) in rows {
                let successes = ok.max(0);
                out.insert(
                    tool,
                    ToolStatsRow {
                        calls,
                        successes,
                        failures: calls - successes,
                        blocked: 0,
                        success_rate: if calls > 0 { successes as f64 / calls as f64 } else { 0.0 },
                        avg_ms,
                    },
                );
            }
        }
        out
    }

    // -- notes (long-term memory) --------------------------------------

    pub fn add_note(&self, content: &str, kind: &str, title: &str, tags: &[String], salience: f64, mission_id: Option<&str>) -> String {
        let fingerprint = format!("{:x}", {
            use std::hash::{Hash, Hasher};
            let mut hasher = std::collections::hash_map::DefaultHasher::new();
            content.trim().to_lowercase().hash(&mut hasher);
            hasher.finish()
        });
        let ts = now();
        if let Some(existing) = self.with(|c| {
            c.query_row(
                "SELECT id FROM notes WHERE fingerprint = ?",
                params![fingerprint],
                |r| r.get::<_, String>(0),
            )
            .optional()
        })
        .flatten()
        {
            let _ = self.with(|c| {
                c.execute(
                    "UPDATE notes SET updated_at = ?, use_count = use_count + 1, salience = MAX(salience, ?) WHERE id = ?",
                    params![ts, salience, existing],
                )
            });
            return existing;
        }
        let id = new_id("note_");
        let tags_text = serde_json::to_string(tags).unwrap_or_else(|_| "[]".into());
        let _ = self.with(|c| {
            c.execute(
                "INSERT INTO notes(id, kind, scope, title, content, tags, salience, source, mission_id, pinned, archived, use_count, last_used_at, created_at, updated_at, fingerprint) \
                 VALUES(?,?,?,?,?,?,?,?,?,0,0,0,NULL,?,?,?)",
                params![id, kind, "global", title, content, tags_text, salience, "agent", mission_id, ts, ts, fingerprint],
            )
        });
        id
    }

    pub fn search_notes(&self, query: &str, limit: usize, scope: Option<&str>) -> Vec<Value> {
        let pattern = format!("%{}%", query.trim());
        let words: Vec<String> = query
            .split_whitespace()
            .filter(|w| w.len() > 2)
            .map(|w| format!("%{w}%"))
            .collect();
        self.with(|c| {
            let mut stmt = c.prepare(
                "SELECT * FROM notes WHERE archived = 0 AND (?1 IS NULL OR scope = ?1) ORDER BY salience DESC, updated_at DESC LIMIT 200",
            )?;
            let rows = stmt.query_map(params![scope], |row| {
                let tags_text: Option<String> = row.get("tags")?;
                Ok(json!({
                    "id": row.get::<_, String>("id")?,
                    "kind": row.get::<_, String>("kind")?,
                    "scope": row.get::<_, String>("scope")?,
                    "title": row.get::<_, String>("title")?,
                    "content": row.get::<_, String>("content")?,
                    "tags": parse_json(tags_text),
                    "salience": row.get::<_, f64>("salience")?,
                    "source": row.get::<_, String>("source")?,
                    "pinned": row.get::<_, i64>("pinned")?,
                    "archived": row.get::<_, i64>("archived")?,
                    "use_count": row.get::<_, i64>("use_count")?,
                    "last_used_at": row.get::<_, Option<f64>>("last_used_at")?,
                    "created_at": row.get::<_, f64>("created_at")?,
                    "updated_at": row.get::<_, f64>("updated_at")?,
                }))
            })?;
            let mut scored: Vec<(i64, Value)> = Vec::new();
            for row in rows.filter_map(|r| r.ok()) {
                let haystack = format!(
                    "{} {} {}",
                    row["title"].as_str().unwrap_or(""),
                    row["content"].as_str().unwrap_or(""),
                    row["tags"].as_array().map(|a| a.iter().filter_map(|t| t.as_str()).collect::<Vec<_>>().join(" ")).unwrap_or_default()
                )
                .to_lowercase();
                let mut score = 0i64;
                if haystack.contains(&query.trim().to_lowercase()) {
                    score += 10;
                }
                for word in &words {
                    let needle = word.trim_matches('%').to_lowercase();
                    if haystack.contains(&needle) {
                        score += 3;
                    }
                }
                if score > 0 {
                    score += row["salience"].as_f64().unwrap_or(0.5) as i64;
                    if row["pinned"].as_i64().unwrap_or(0) > 0 {
                        score += 2;
                    }
                    scored.push((score, row));
                }
            }
            scored.sort_by(|a, b| b.0.cmp(&a.0));
            Ok(scored.into_iter().take(limit).map(|(_, row)| row).collect::<Vec<_>>())
        })
        .unwrap_or_default()
    }

    pub fn delete_notes(&self, ids: &[String]) -> i64 {
        let mut removed = 0;
        for id in ids {
            if let Some(n) = self.with(|c| c.execute("DELETE FROM notes WHERE id = ?", params![id])) {
                removed += n as i64;
            }
        }
        removed
    }

    pub fn notes_count(&self) -> i64 {
        self.with(|c| c.query_row("SELECT COUNT(*) FROM notes WHERE archived = 0", [], |r| r.get(0)))
            .unwrap_or(0)
    }

    pub fn recent_notes(&self, limit: usize) -> Vec<Value> {
        self.with(|c| {
            let mut stmt = c.prepare("SELECT * FROM notes WHERE archived = 0 ORDER BY updated_at DESC LIMIT ?")?;
            let rows = stmt.query_map(params![limit as i64], |row| {
                let tags_text: Option<String> = row.get("tags")?;
                Ok(json!({
                    "id": row.get::<_, String>("id")?,
                    "kind": row.get::<_, String>("kind")?,
                    "scope": row.get::<_, String>("scope")?,
                    "title": row.get::<_, String>("title")?,
                    "content": row.get::<_, String>("content")?,
                    "tags": parse_json(tags_text),
                    "salience": row.get::<_, f64>("salience")?,
                    "source": row.get::<_, String>("source")?,
                    "pinned": row.get::<_, i64>("pinned")?,
                    "archived": row.get::<_, i64>("archived")?,
                    "use_count": row.get::<_, i64>("use_count")?,
                    "last_used_at": row.get::<_, Option<f64>>("last_used_at")?,
                    "created_at": row.get::<_, f64>("created_at")?,
                    "updated_at": row.get::<_, f64>("updated_at")?,
                }))
            })?;
            Ok(rows.filter_map(|r| r.ok()).collect())
        })
        .unwrap_or_default()
    }

    // -- notifications --------------------------------------------------

    pub fn add_notification(&self, title: &str, body: &str, urgency: &str, mission_id: Option<&str>, session_id: Option<&str>) -> Value {
        let id = new_id("ntf_");
        let ts = now();
        let _ = self.with(|c| {
            c.execute(
                "INSERT INTO notifications(id, kind, title, body, mission_id, session_id, schedule_id, urgency, read, created_at) VALUES(?,?,?,?,?,?,NULL,?,0,?)",
                params![id, "info", title, body, mission_id, session_id, urgency, ts],
            )
        });
        json!({
            "id": id, "kind": "info", "title": title, "body": body, "mission_id": mission_id,
            "session_id": session_id, "urgency": urgency, "read": 0, "created_at": ts,
        })
    }

    pub fn notifications(&self, limit: usize) -> (Vec<Value>, i64) {
        let rows = self
            .with(|c| {
                let mut stmt = c.prepare("SELECT * FROM notifications ORDER BY created_at DESC LIMIT ?")?;
                let mapped = stmt.query_map(params![limit as i64], |row| {
                    Ok(json!({
                        "id": row.get::<_, String>("id")?,
                        "kind": row.get::<_, String>("kind")?,
                        "title": row.get::<_, String>("title")?,
                        "body": row.get::<_, String>("body")?,
                        "mission_id": row.get::<_, Option<String>>("mission_id")?,
                        "session_id": row.get::<_, Option<String>>("session_id")?,
                        "urgency": row.get::<_, String>("urgency")?,
                        "read": row.get::<_, i64>("read")?,
                        "created_at": row.get::<_, f64>("created_at")?,
                    }))
                })?;
                Ok(mapped.filter_map(|r| r.ok()).collect::<Vec<_>>())
            })
            .unwrap_or_default();
        let unread = self
            .with(|c| c.query_row("SELECT COUNT(*) FROM notifications WHERE read = 0", [], |r| r.get(0)))
            .unwrap_or(0);
        (rows, unread)
    }

    pub fn mark_notification(&self, id: &str, read: bool) {
        let _ = self.with(|c| {
            c.execute("UPDATE notifications SET read = ? WHERE id = ?", params![if read { 1 } else { 0 }, id])
        });
    }

    pub fn mark_all_notifications_read(&self) {
        let _ = self.with(|c| c.execute("UPDATE notifications SET read = 1 WHERE read = 0", []));
    }

    pub fn delete_notification(&self, id: &str) {
        let _ = self.with(|c| c.execute("DELETE FROM notifications WHERE id = ?", params![id]));
    }
}
