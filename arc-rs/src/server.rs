//! HTTP + WebSocket server. Same API surface the React UI already speaks, so the
//! UI works unchanged against the Rust core.

use crate::agent;
use crate::bus::now;
use crate::config::VERSION;
use crate::db::new_id;
use crate::tools::{self, AppState};
use axum::extract::ws::{Message, WebSocket, WebSocketUpgrade};
use axum::extract::{DefaultBodyLimit, Multipart, Path as AxumPath, Query, Request, State};
use axum::http::{header, StatusCode};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Redirect, Response};
use axum::routing::{delete, get, patch, post};
use axum::{Json, Router};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::Arc;
use std::time::Duration;
use tower_http::cors::CorsLayer;
use tower_http::services::ServeDir;

type Params = Query<HashMap<String, String>>;

fn ok_json(value: Value) -> Response {
    Json(value).into_response()
}

fn err_json(status: StatusCode, detail: impl Into<String>) -> Response {
    (status, Json(json!({ "detail": detail.into() }))).into_response()
}

fn q_usize(query: &HashMap<String, String>, key: &str, default: usize) -> usize {
    query.get(key).and_then(|v| v.parse::<usize>().ok()).unwrap_or(default)
}

fn human_bytes(bytes: u64) -> String {
    const UNITS: [&str; 5] = ["B", "KB", "MB", "GB", "TB"];
    let mut value = bytes as f64;
    let mut unit = 0;
    while value >= 1024.0 && unit < UNITS.len() - 1 {
        value /= 1024.0;
        unit += 1;
    }
    if unit == 0 {
        format!("{bytes} B")
    } else {
        format!("{value:.1} {}", UNITS[unit])
    }
}

fn mime_for(path: &std::path::Path) -> &'static str {
    match path.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default().as_str() {
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "webp" => "image/webp",
        "gif" => "image/gif",
        "svg" => "image/svg+xml",
        "json" => "application/json",
        "txt" | "md" | "log" => "text/plain; charset=utf-8",
        "html" | "htm" => "text/html; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        "js" | "mjs" => "text/javascript; charset=utf-8",
        "pdf" => "application/pdf",
        _ => "application/octet-stream",
    }
}

pub fn build_router(state: Arc<AppState>) -> Router {
    let dist = state.settings.get().dist_dir();
    Router::new()
        .route("/", get(|| async { Redirect::to("/ui/") }))
        .nest_service("/ui", ServeDir::new(dist))
        .route("/ws", get(ws_handler))
        .route("/ws/voice", get(voice_ws))
        .route("/api/health", get(health))
        .route("/api/status", get(status))
        .route("/api/doctor", get(doctor))
        .route("/api/events", get(recent_events))
        .route("/api/settings", get(read_settings).patch(patch_settings))
        .route("/api/fs/dirs", get(list_dirs))
        .route("/api/chat", post(chat))
        .route("/api/turns/active", get(active_turns))
        .route("/api/sessions", get(list_sessions).post(create_session))
        .route("/api/sessions/{session_id}", get(get_session).delete(delete_session))
        .route("/api/sessions/{session_id}/title", post(rename_session))
        .route("/api/missions", get(list_missions))
        .route("/api/missions/active", get(active_missions))
        .route("/api/missions/{mission_id}", get(get_mission).delete(delete_mission))
        .route("/api/missions/{mission_id}/cancel", post(cancel_mission))
        .route("/api/missions/{mission_id}/resume", post(resume_mission))
        .route("/api/artifacts", get(list_artifacts))
        .route("/api/artifacts/{artifact_id}", get(artifact_detail))
        .route("/api/artifacts/{artifact_id}/file", get(artifact_file))
        .route("/api/uploads", get(list_uploads).post(upload))
        .route("/api/uploads/{artifact_id}", delete(delete_upload))
        .route("/api/tools", get(list_tools))
        .route("/api/tools/history", get(tool_history))
        .route("/api/tools/{name}/run", post(run_tool))
        .route("/api/security/policy", get(security_policy))
        .route("/api/security/approvals", get(list_approvals))
        .route("/api/security/approvals/{approval_id}", post(decide_approval))
        .route("/api/questions/pending", get(list_questions))
        .route("/api/questions/{question_id}/answer", post(answer_question))
        .route("/api/sessions/{session_id}/todos", get(session_todos))
        .route("/api/security/audit", get(audit_log))
        .route("/api/models", get(list_models))
        .route("/api/models/routing", get(models_routing))
        .route("/api/models/catalog", get(models_catalog))
        .route("/api/models/profiles", get(models_profiles))
        .route("/api/models/available", get(models_available))
        .route("/api/providers", get(list_providers))
        .route("/api/providers/{provider_id}", get(get_provider))
        .route("/api/secrets", get(list_secrets))
        .route("/api/memory/stats", get(memory_stats))
        .route("/api/memory/notes", get(list_notes).post(add_note))
        .route("/api/memory/notes/{note_id}", delete(delete_note))
        .route("/api/memory/search", get(search_memory))
        .route("/api/memory/preferences", get(empty_preferences))
        .route("/api/schedules", get(empty_schedules))
        .route("/api/notifications", get(list_notifications))
        .route("/api/notifications/read-all", post(read_all_notifications))
        .route("/api/notifications/{notification_id}/read", post(read_notification))
        .route("/api/notifications/{notification_id}", delete(delete_notification))
        .route("/api/cursor", get(cursor_status))
        .route("/api/cursor/toggle", post(cursor_toggle))
        .route("/api/cursor/demo", post(cursor_demo))
        .route("/api/cursor/point", post(cursor_point))
        .route("/api/cursor/wiggle", post(cursor_wiggle))
        .route("/api/voice/status", get(voice_status))
        .route("/api/voice/devices", get(voice_devices))
        .route("/api/voice/transcribe", post(voice_transcribe))
        .route("/api/voice/speak", post(voice_speak))
        .route("/api/voice/prepare", post(voice_prepare))
        .route("/api/voice/import", post(voice_import).layer(DefaultBodyLimit::max(320 * 1024 * 1024)))
        .route("/api/voice/voices/{voice_id}", delete(voice_delete))
        .route("/api/reports/overview", get(reports_overview))
        .route("/api/reports/errors", get(empty_errors))
        .route("/api/reports/experience", get(empty_experience))
        .route("/api/projects", get(empty_projects))
        .layer(middleware::from_fn_with_state(state.clone(), auth_middleware))
        .layer(CorsLayer::permissive())
        .with_state(state)
}

async fn auth_middleware(State(state): State<Arc<AppState>>, req: Request, next: Next) -> Response {
    let token = state.settings.get().access_token;
    if token.is_empty() {
        return next.run(req).await;
    }
    let host = req
        .headers()
        .get(header::HOST)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    let host_only = host
        .split(':')
        .next()
        .unwrap_or("")
        .trim_matches(|c| c == '[' || c == ']')
        .to_lowercase();
    if matches!(host_only.as_str(), "127.0.0.1" | "localhost" | "::1") {
        return next.run(req).await;
    }
    let query_token = req
        .uri()
        .query()
        .map(|q| {
            q.split('&')
                .filter_map(|pair| pair.strip_prefix("token="))
                .next()
                .unwrap_or("")
                .to_string()
        })
        .unwrap_or_default();
    let header_token = req
        .headers()
        .get("x-arc-token")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .to_string();
    let cookie_token = req
        .headers()
        .get(header::COOKIE)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .split(';')
        .filter_map(|part| part.trim().strip_prefix("arc_token="))
        .next()
        .unwrap_or("")
        .to_string();
    let bearer = req
        .headers()
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "))
        .unwrap_or("")
        .to_string();
    let valid = [&query_token, &header_token, &cookie_token, &bearer].iter().any(|t| *t == &token);
    if !valid {
        return err_json(StatusCode::UNAUTHORIZED, "access token required");
    }
    let set_cookie = query_token == token;
    let mut response = next.run(req).await;
    if set_cookie {
        let cookie = format!("arc_token={}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800", token);
        if let Ok(value) = axum::http::HeaderValue::from_str(&cookie) {
            response.headers_mut().append(header::SET_COOKIE, value);
        }
    }
    response
}

// ---------------------------------------------------------------------------
// system
// ---------------------------------------------------------------------------

async fn health(State(state): State<Arc<AppState>>) -> Response {
    let settings = state.settings.get();
    ok_json(json!({
        "ok": true,
        "app": settings.app_name,
        "version": VERSION,
        "started": true,
        "tools": tools::definitions().len(),
        "providers": settings.providers.iter().filter(|p| p.enabled).map(|p| p.id.clone()).collect::<Vec<_>>(),
        "engine": "rust",
    }))
}

async fn status(State(state): State<Arc<AppState>>) -> Response {
    let settings = state.settings.get();
    let turns = state.turns.lock().await;
    ok_json(json!({
        "app": settings.app_name,
        "version": VERSION,
        "started": true,
        "tools": tools::definitions().len(),
        "providers": settings.providers.iter().filter(|p| p.enabled).map(|p| p.id.clone()).collect::<Vec<_>>(),
        "memory": { "mode": "keyword", "backend": "sqlite", "dim": 0, "semantic_quality": "lexical", "note": "native keyword recall" },
        "active_missions": turns.len(),
        "security": {
            "approval_threshold": settings.approval_threshold,
            "pending_approvals": state.approvals.pending_list().len(),
        },
        "cursor": { "enabled": settings.cursor_enabled, "available": crate::desktop::available() },
        "engine": "rust",
    }))
}

async fn doctor(State(state): State<Arc<AppState>>) -> Response {
    let settings = state.settings.get();
    let has_key = settings.providers.iter().any(|p| p.enabled && !p.api_key.is_empty());
    let has_browser = crate::tools::browser::find_browser_path().is_some();
    let caps = json!({
        "kernel": { "state": "ready", "label": "Kernel", "detail": format!("native Rust core {VERSION}"), "hint": "" },
        "providers": {
            "state": if has_key { "ready" } else { "unconfigured" },
            "label": "Models",
            "detail": if has_key { "API key present; routing configured" } else { "no API key found in .env or the environment" },
            "hint": if has_key { "" } else { "set NVIDIA_API_KEY in .env" }
        },
        "tools": { "state": "ready", "label": "Tools", "detail": format!("{} tools registered", tools::definitions().len()), "hint": "" },
        "browser": {
            "state": if has_browser { "ready" } else { "missing_dependency" },
            "label": "Browser automation",
            "detail": if has_browser { "Chrome/Edge/Chromium found; driven over CDP" } else { "no Chromium browser found" },
            "hint": if has_browser { "" } else if cfg!(windows) { "install Microsoft Edge or Google Chrome" } else if cfg!(target_os = "macos") { "install Google Chrome, Chromium or Microsoft Edge" } else { "install chromium, google-chrome or microsoft-edge" }
        },
        "vision": {
            "state": if settings.vision_allow_cloud_upload && has_key { "ready" } else { "degraded" },
            "label": "Screen vision",
            "detail": if settings.vision_allow_cloud_upload { "screen_capture + screen_describe available" } else { "cloud upload disabled; only screenshots work" },
            "hint": ""
        },
        "shell": { "state": "ready", "label": "Shell", "detail": if cfg!(windows) { "PowerShell and cmd.exe" } else if cfg!(target_os = "macos") { "bash and zsh" } else { "bash and sh" }, "hint": "" },
    });
    ok_json(json!({
        "generated_at": now(),
        "environment": { "os": if cfg!(windows) { "windows" } else if cfg!(target_os = "macos") { "macos" } else { "linux" }, "workspace": settings.workspace().to_string_lossy(), "engine": "rust" },
        "capabilities": caps,
        "providers": settings.provider_rows(),
        "tools": { "registered": tools::definitions().len() },
        "suggestions": [],
        "blockers": [],
        "can_run_missions": has_key,
    }))
}

async fn recent_events(State(state): State<Arc<AppState>>, Query(query): Params) -> Response {
    let limit = q_usize(&query, "limit", 100).clamp(1, 400);
    let events = state.bus.recent(limit);
    ok_json(json!({ "events": events, "subscribers": state.bus.subscriber_count() }))
}

async fn read_settings(State(state): State<Arc<AppState>>) -> Response {
    ok_json(state.settings.get().public_dict())
}

async fn patch_settings(State(state): State<Arc<AppState>>, Json(body): Json<Value>) -> Response {
    let mut changed: Vec<String> = Vec::new();
    if let Some(raw) = body.get("workspace_dir").and_then(|v| v.as_str()) {
        let trimmed = raw.trim().to_string();
        if trimmed.is_empty() {
            state.settings.update(|s| {
                s.workspace_dir = String::new();
                s.persist_local("workspace_dir", "");
            });
        } else {
            let target = tools::expand_home(&trimmed);
            let target = if target.is_absolute() {
                target
            } else {
                std::env::current_dir().unwrap_or_default().join(target)
            };
            if target.exists() && !target.is_dir() {
                return err_json(StatusCode::BAD_REQUEST, "the working folder must be a directory");
            }
            if let Err(error) = std::fs::create_dir_all(&target) {
                return err_json(StatusCode::BAD_REQUEST, format!("cannot create the working folder: {error}"));
            }
            let value = target.to_string_lossy().to_string();
            state.settings.update(|s| {
                s.workspace_dir = value.clone();
                s.persist_local("workspace_dir", &value);
            });
        }
        changed.push("workspace_dir".into());
    }
    if let Some(value) = body.get("vision_allow_cloud_upload").and_then(|v| v.as_bool()) {
        state.settings.update(|s| s.vision_allow_cloud_upload = value);
        changed.push("vision.allow_cloud_upload".into());
    }
    if let Some(value) = body.get("loop_max_tool_calls").and_then(|v| v.as_u64()) {
        state.settings.update(|s| s.max_tool_calls = (value as u32).clamp(1, 500));
        changed.push("loop.max_tool_calls".into());
    }
    if let Some(value) = body.get("loop_max_wall_clock_s").and_then(|v| v.as_f64()) {
        state.settings.update(|s| s.max_wall_clock_s = value.max(10.0));
        changed.push("loop.max_wall_clock_s".into());
    }
    if let Some(value) = body.get("browser_headless").and_then(|v| v.as_bool()) {
        state.settings.update(|s| s.browser_headless = value);
        changed.push("browser.headless".into());
    }
    if let Some(value) = body.get("cursor_enabled").and_then(|v| v.as_bool()) {
        state.settings.update(|s| s.cursor_enabled = value);
        changed.push("cursor.enabled".into());
    }
    if let Some(value) = body.get("cursor_color").and_then(|v| v.as_str()) {
        state.settings.update(|s| s.cursor_color = value.to_string());
        changed.push("cursor.color".into());
    }
    if let Some(value) = body.get("default_role").and_then(|v| v.as_str()) {
        if matches!(value, "reasoning" | "coding" | "vision" | "fast") {
            state.settings.update(|s| s.default_role = value.to_string());
            changed.push("default_role".into());
        }
    }
    if let Some(value) = body.get("log_level").and_then(|v| v.as_str()) {
        state.settings.update(|s| s.log_level = value.to_uppercase());
        changed.push("log_level".into());
    }
    ok_json(json!({ "ok": true, "changed": changed, "settings": state.settings.get().public_dict() }))
}

async fn list_dirs(State(state): State<Arc<AppState>>, Query(query): Params) -> Response {
    let settings = state.settings.get();
    let raw = query.get("path").cloned().unwrap_or_default();
    let target = if raw.trim().is_empty() {
        settings.workspace()
    } else {
        let expanded = tools::expand_home(&raw);
        if expanded.is_absolute() {
            expanded
        } else {
            std::env::current_dir().unwrap_or_default().join(expanded)
        }
    };
    let target = std::fs::canonicalize(&target).unwrap_or(target);
    if !target.is_dir() {
        return err_json(StatusCode::NOT_FOUND, format!("folder not found: {}", target.display()));
    }
    let mut dirs: Vec<Value> = Vec::new();
    if let Ok(read) = std::fs::read_dir(&target) {
        let mut entries: Vec<(String, std::path::PathBuf)> = read
            .flatten()
            .filter_map(|entry| {
                let path = entry.path();
                if !path.is_dir() {
                    return None;
                }
                let name = entry.file_name().to_string_lossy().to_string();
                Some((name, path))
            })
            .collect();
        entries.sort_by_key(|(name, _)| name.to_lowercase());
        for (name, path) in entries {
            if name.starts_with('$') || matches!(name.as_str(), "System Volume Information" | "node_modules" | ".git") {
                continue;
            }
            dirs.push(json!({ "name": name, "path": path.to_string_lossy() }));
        }
    }
    let mut drives: Vec<String> = Vec::new();
    if cfg!(windows) {
        for letter in b'A'..=b'Z' {
            let root = format!("{}:\\", letter as char);
            if std::path::Path::new(&root).exists() {
                drives.push(root);
            }
        }
    } else {
        drives.push("/".to_string());
    }
    let home = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .map(std::path::PathBuf::from)
        .unwrap_or_default();
    let mut quick: Vec<Value> = Vec::new();
    for (label, candidate) in [
        ("Home", home.clone()),
        ("Desktop", home.join("Desktop")),
        ("Downloads", home.join("Downloads")),
        ("Documents", home.join("Documents")),
    ] {
        if candidate.is_dir() {
            quick.push(json!({ "name": label, "path": candidate.to_string_lossy() }));
        }
    }
    let parent = target.parent().filter(|p| *p != target.as_path()).map(|p| p.to_string_lossy().to_string());
    ok_json(json!({
        "path": target.to_string_lossy(),
        "parent": parent,
        "dirs": dirs,
        "drives": drives,
        "quick": quick,
        "workspace": settings.workspace().to_string_lossy(),
        "workspace_dir": settings.workspace_dir,
    }))
}

// ---------------------------------------------------------------------------
// chat & sessions
// ---------------------------------------------------------------------------

async fn chat(State(state): State<Arc<AppState>>, Json(body): Json<Value>) -> Response {
    let text = body.get("text").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
    if text.is_empty() {
        return err_json(StatusCode::BAD_REQUEST, "text is required");
    }
    let requested_session = body.get("session_id").and_then(|v| v.as_str()).unwrap_or("").to_string();
    let title: String = text.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(60).collect();
    let session = state.db.ensure_session(
        if requested_session.is_empty() { None } else { Some(requested_session.as_str()) },
        &title,
    );
    let attachments: Vec<String> = body
        .get("attachments")
        .and_then(|v| v.as_array())
        .map(|arr| arr.iter().filter_map(|x| x.as_str().map(String::from)).collect())
        .unwrap_or_default();
    let cwd = body.get("cwd").and_then(|v| v.as_str()).map(String::from);
    let wait = body.get("wait").and_then(|v| v.as_bool()).unwrap_or(false);
    if wait {
        let timeout_s = body.get("timeout_s").and_then(|v| v.as_f64()).unwrap_or(900.0).clamp(1.0, 3600.0);
        let (tx, rx) = tokio::sync::oneshot::channel();
        let state2 = state.clone();
        let session_id = session.id.clone();
        tokio::spawn(async move {
            let outcome = agent::run_turn(state2, session_id, text, attachments, cwd, 0).await;
            let _ = tx.send(outcome);
        });
        match tokio::time::timeout(Duration::from_secs_f64(timeout_s), rx).await {
            Ok(Ok(outcome)) => ok_json(outcome),
            Ok(Err(_)) => err_json(StatusCode::INTERNAL_SERVER_ERROR, "the turn ended unexpectedly"),
            Err(_) => err_json(
                StatusCode::GATEWAY_TIMEOUT,
                "the turn is still running; the answer will appear in the session when it finishes",
            ),
        }
    } else {
        let state2 = state.clone();
        let session_id = session.id.clone();
        tokio::spawn(async move {
            agent::run_turn(state2, session_id, text, attachments, cwd, 0).await;
        });
        ok_json(json!({
            "accepted": true,
            "session_id": session.id,
            "status": "started",
            "note": "answers stream over /ws",
        }))
    }
}

async fn list_sessions(State(state): State<Arc<AppState>>, Query(query): Params) -> Response {
    let limit = q_usize(&query, "limit", 50).clamp(1, 200);
    ok_json(json!({ "sessions": state.db.list_sessions(limit) }))
}

async fn create_session(State(state): State<Arc<AppState>>) -> Response {
    let session = state.db.ensure_session(None, "");
    ok_json(json!(session))
}

async fn get_session(State(state): State<Arc<AppState>>, AxumPath(session_id): AxumPath<String>) -> Response {
    let Some(session) = state.db.get_session(&session_id) else {
        return err_json(StatusCode::NOT_FOUND, "session not found");
    };
    let messages = state.db.messages(&session_id, 500);
    ok_json(json!({ "session": session, "messages": messages }))
}

async fn delete_session(State(state): State<Arc<AppState>>, AxumPath(session_id): AxumPath<String>) -> Response {
    state.db.delete_session(&session_id);
    ok_json(json!({ "deleted": true, "session_id": session_id }))
}

async fn rename_session(
    State(state): State<Arc<AppState>>,
    AxumPath(session_id): AxumPath<String>,
    Json(body): Json<Value>,
) -> Response {
    let title = body.get("title").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
    if title.is_empty() {
        return err_json(StatusCode::BAD_REQUEST, "title is required");
    }
    let clipped: String = title.chars().take(200).collect();
    state.db.update_session_title(&session_id, &clipped);
    ok_json(json!({ "ok": true, "title": clipped }))
}

async fn active_turns(State(state): State<Arc<AppState>>) -> Response {
    let turns = state.turns.lock().await;
    let active: Vec<Value> = turns
        .values()
        .map(|turn| json!({ "session_id": turn.session_id, "mission_id": turn.mission_id, "done": false }))
        .collect();
    ok_json(json!({ "active": active }))
}

// ---------------------------------------------------------------------------
// missions
// ---------------------------------------------------------------------------

async fn list_missions(State(state): State<Arc<AppState>>, Query(query): Params) -> Response {
    let limit = q_usize(&query, "limit", 50).clamp(1, 200);
    let status = query.get("status").filter(|s| !s.is_empty()).cloned();
    ok_json(json!({ "missions": state.db.list_missions(limit, status.as_deref()) }))
}

async fn active_missions(State(state): State<Arc<AppState>>) -> Response {
    ok_json(json!({ "missions": state.db.list_missions(50, Some("running")) }))
}

async fn get_mission(State(state): State<Arc<AppState>>, AxumPath(mission_id): AxumPath<String>) -> Response {
    let Some(mission) = state.db.get_mission(&mission_id) else {
        return err_json(StatusCode::NOT_FOUND, "mission not found");
    };
    let calls = state.db.tool_history(200, None, Some(&mission_id));
    let artifacts = state.db.artifacts_for_mission(&mission_id);
    let steps: Vec<Value> = calls
        .iter()
        .rev()
        .map(|call| {
            let ok = call["ok"].as_i64().unwrap_or(0) == 1;
            json!({
                "id": call["task_id"],
                "mission_id": mission_id,
                "seq": 0,
                "title": call["tool"],
                "description": "",
                "tool": call["tool"],
                "args": call["args"],
                "depends_on": [],
                "acceptance": "",
                "status": if ok { "done" } else { "failed" },
                "attempts": 1,
                "result": call["output"],
                "evidence": "",
                "error": call["error"],
                "artifacts": [],
                "duration_ms": call["duration_ms"],
            })
        })
        .collect();
    let progress = json!({ "total": steps.len(), "done": steps.iter().filter(|s| s["status"] == "done").count(), "failed": steps.iter().filter(|s| s["status"] == "failed").count() });
    ok_json(json!({
        "mission": mission,
        "steps": steps,
        "progress": progress,
        "observations": [],
        "tool_calls": calls,
        "artifacts": artifacts,
        "cancellable": mission["status"] == "running",
    }))
}

async fn cancel_mission(State(state): State<Arc<AppState>>, AxumPath(mission_id): AxumPath<String>) -> Response {
    let flag = state.cancel_by_mission.lock().await.get(&mission_id).cloned();
    match flag {
        Some(flag) => {
            flag.store(true, std::sync::atomic::Ordering::SeqCst);
            ok_json(json!({ "ok": true, "mission_id": mission_id, "interrupted": true }))
        }
        None => ok_json(json!({ "ok": false, "mission_id": mission_id, "interrupted": false })),
    }
}

async fn resume_mission(AxumPath(mission_id): AxumPath<String>) -> Response {
    err_json(StatusCode::BAD_REQUEST, format!("mission {mission_id} cannot be resumed; start a new turn instead"))
}

async fn delete_mission(State(state): State<Arc<AppState>>, AxumPath(mission_id): AxumPath<String>) -> Response {
    let _ = state;
    ok_json(json!({ "deleted": true, "mission_id": mission_id }))
}

// ---------------------------------------------------------------------------
// artifacts & uploads
// ---------------------------------------------------------------------------

fn artifact_dict(record: &crate::db::Artifact) -> Value {
    let path = record.path.clone().map(std::path::PathBuf::from);
    let exists = path.as_ref().map(|p| p.is_file()).unwrap_or(false);
    let size = if exists { path.as_ref().and_then(|p| std::fs::metadata(p).ok()).map(|m| m.len()).unwrap_or(0) } else { 0 };
    let is_image = path
        .as_ref()
        .map(|p| matches!(p.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default().as_str(), "png" | "jpg" | "jpeg" | "webp" | "gif" | "bmp"))
        .unwrap_or(false);
    json!({
        "id": record.id,
        "mission_id": record.mission_id,
        "kind": record.kind,
        "path": record.path,
        "label": record.label,
        "meta": record.meta,
        "created_at": record.created_at,
        "exists": exists,
        "size": size,
        "size_human": human_bytes(size),
        "is_image": is_image,
        "url": format!("/api/artifacts/{}/file", record.id),
    })
}

async fn list_artifacts(State(state): State<Arc<AppState>>, Query(query): Params) -> Response {
    let records = match query.get("mission_id").filter(|s| !s.is_empty()) {
        Some(mission_id) => state.db.artifacts_for_mission(mission_id),
        None => state.db.recent_artifacts(q_usize(&query, "limit", 50).clamp(1, 200)),
    };
    let rows: Vec<Value> = records.iter().map(artifact_dict).collect();
    ok_json(json!({ "artifacts": rows, "count": rows.len() }))
}

async fn artifact_detail(State(state): State<Arc<AppState>>, AxumPath(artifact_id): AxumPath<String>) -> Response {
    match state.db.artifact(&artifact_id) {
        Some(record) => ok_json(artifact_dict(&record)),
        None => err_json(StatusCode::NOT_FOUND, "unknown artifact"),
    }
}

async fn artifact_file(
    State(state): State<Arc<AppState>>,
    AxumPath(artifact_id): AxumPath<String>,
    Query(query): Params,
) -> Response {
    let Some(record) = state.db.artifact(&artifact_id) else {
        return err_json(StatusCode::NOT_FOUND, "unknown artifact");
    };
    let Some(raw) = record.path.clone() else {
        return err_json(StatusCode::NOT_FOUND, "the artifact has no file");
    };
    let path = std::path::PathBuf::from(&raw);
    if !path.is_file() {
        return err_json(StatusCode::NOT_FOUND, "the artifact file is missing");
    }
    let Ok(bytes) = std::fs::read(&path) else {
        return err_json(StatusCode::INTERNAL_SERVER_ERROR, "cannot read the artifact file");
    };
    let mut headers = axum::http::HeaderMap::new();
    if let Ok(value) = mime_for(&path).parse() {
        headers.insert(header::CONTENT_TYPE, value);
    }
    if query.get("download").map(|v| v == "true" || v == "1").unwrap_or(false) {
        if let Ok(value) = format!("attachment; filename=\"{}\"", path.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_else(|| "artifact".into())).parse() {
            headers.insert(header::CONTENT_DISPOSITION, value);
        }
    }
    (headers, bytes).into_response()
}

fn safe_name(name: &str) -> String {
    let cleaned: String = name
        .chars()
        .filter(|c| c.is_alphanumeric() || matches!(c, '.' | '_' | '-' | ' ' | '(' | ')'))
        .collect();
    let trimmed = cleaned.trim();
    if trimmed.is_empty() {
        "upload.bin".to_string()
    } else {
        trimmed.chars().take(120).collect()
    }
}

async fn upload(State(state): State<Arc<AppState>>, mut multipart: Multipart) -> Response {
    let dir = state.settings.get().uploads_dir();
    let _ = std::fs::create_dir_all(&dir);
    while let Ok(Some(field)) = multipart.next_field().await {
        let file_name = field.file_name().unwrap_or("upload.bin").to_string();
        let content_type = field.content_type().unwrap_or("").to_string();
        let Ok(bytes) = field.bytes().await else {
            return err_json(StatusCode::BAD_REQUEST, "could not read the uploaded file");
        };
        if bytes.len() > 24 * 1024 * 1024 {
            return err_json(StatusCode::PAYLOAD_TOO_LARGE, "file is larger than the 24 MB upload limit");
        }
        let name = safe_name(&file_name);
        let destination = dir.join(format!("{}_{}", new_id("upl_"), name));
        if let Err(error) = std::fs::write(&destination, &bytes) {
            return err_json(StatusCode::INTERNAL_SERVER_ERROR, format!("could not store the upload: {error}"));
        }
        let path_str = destination.to_string_lossy().to_string();
        let ext = destination.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default();
        let is_image = matches!(ext.as_str(), "png" | "jpg" | "jpeg" | "webp" | "gif" | "bmp");
        let preview_text = if is_image {
            String::new()
        } else {
            let sample = &bytes[..bytes.len().min(4096)];
            if sample.contains(&0) {
                String::new()
            } else {
                String::from_utf8_lossy(&bytes).chars().take(20_000).collect()
            }
        };
        let record = state.db.add_artifact(
            "upload",
            Some(&path_str),
            &name,
            None,
            &json!({ "mime": content_type, "size": bytes.len(), "original_name": file_name }),
        );
        let preview: String = preview_text.chars().take(400).collect();
        return ok_json(json!({
            "id": record.id,
            "name": name,
            "path": path_str,
            "size": bytes.len(),
            "size_human": human_bytes(bytes.len() as u64),
            "is_image": is_image,
            "text_chars": preview_text.chars().count(),
            "preview": preview,
            "url": format!("/api/artifacts/{}/file", record.id),
        }));
    }
    err_json(StatusCode::BAD_REQUEST, "no file field in the upload")
}

async fn list_uploads(State(state): State<Arc<AppState>>) -> Response {
    let uploads: Vec<Value> = state
        .db
        .recent_artifacts(200)
        .iter()
        .filter(|a| a.kind == "upload")
        .take(50)
        .map(artifact_dict)
        .collect();
    ok_json(json!({ "uploads": uploads }))
}

async fn delete_upload(State(state): State<Arc<AppState>>, AxumPath(artifact_id): AxumPath<String>) -> Response {
    if let Some(record) = state.db.artifact(&artifact_id) {
        if let Some(path) = record.path {
            let _ = std::fs::remove_file(path);
        }
    }
    ok_json(json!({ "deleted": true, "id": artifact_id }))
}

// ---------------------------------------------------------------------------
// tools
// ---------------------------------------------------------------------------

async fn list_tools(State(state): State<Arc<AppState>>) -> Response {
    let settings = state.settings.get();
    let stats = state.db.tool_stats();
    let tools = tools::inventory(&settings, &stats);
    let total_calls: i64 = stats.values().map(|s| s.calls).sum();
    let total_success: i64 = stats.values().map(|s| s.successes).sum();
    ok_json(json!({
        "tools": tools,
        "stats": {
            "tools": stats,
            "aggregate": {
                "calls": total_calls,
                "successes": total_success,
                "failures": total_calls - total_success,
                "blocked": 0,
                "success_rate": if total_calls > 0 { total_success as f64 / total_calls as f64 } else { 0.0 },
                "avg_ms": 0.0,
            },
            "available": tools.len(),
            "registered": tools.len(),
        },
        "policy": {
            "approval_threshold": settings.approval_threshold,
            "pending_approvals": state.approvals.pending_list().len(),
        },
    }))
}

async fn tool_history(State(state): State<Arc<AppState>>, Query(query): Params) -> Response {
    let limit = q_usize(&query, "limit", 100).clamp(1, 500);
    let tool = query.get("tool").filter(|s| !s.is_empty()).cloned();
    let mission_id = query.get("mission_id").filter(|s| !s.is_empty()).cloned();
    ok_json(json!({ "calls": state.db.tool_history(limit, tool.as_deref(), mission_id.as_deref()) }))
}

async fn run_tool(
    State(state): State<Arc<AppState>>,
    AxumPath(name): AxumPath<String>,
    Json(body): Json<Value>,
) -> Response {
    if !tools::definitions().iter().any(|d| d.name == name) {
        return err_json(StatusCode::NOT_FOUND, format!("unknown tool: {name}"));
    }
    let args = body.get("args").cloned().unwrap_or_else(|| json!({}));
    let cancel = Arc::new(std::sync::atomic::AtomicBool::new(false));
    let mission_id = new_id("mis_");
    let workspace = state.settings.get().workspace();
    let tctx = tools::TurnCtx::new("manual", &mission_id, workspace, cancel);
    let started = now();
    let outcome = tools::execute(&state, &tctx, &name, &args).await;
    let risk = tools::risk_of(&name);
    state.db.record_tool_call(
        &new_id("tc_"),
        None,
        None,
        None,
        &name,
        &args,
        outcome.ok,
        risk,
        &tools::clip(&outcome.output, 8000),
        outcome.error.as_deref(),
        outcome.duration_ms,
        None,
    );
    let _ = started;
    ok_json(json!({
        "ok": outcome.ok,
        "output": outcome.output,
        "data": outcome.data,
        "error": outcome.error,
        "artifacts": outcome.artifacts,
        "metrics": {},
        "duration_ms": (outcome.duration_ms * 100.0).round() / 100.0,
        "truncated": false,
    }))
}

// ---------------------------------------------------------------------------
// security
// ---------------------------------------------------------------------------

async fn security_policy(State(state): State<Arc<AppState>>) -> Response {
    let settings = state.settings.get();
    ok_json(json!({
        "capabilities": {
            "shell": { "enabled": settings.allow_shell, "description": if cfg!(windows) { "run PowerShell and cmd.exe commands" } else { "run bash commands" } },
            "browser": { "enabled": settings.allow_browser, "description": "drive Chrome/Edge/Chromium over CDP" },
            "network": { "enabled": settings.allow_network, "description": "fetch URLs and search the web" },
            "filesystem": { "enabled": true, "description": "read and write files" },
        },
        "approval_threshold": settings.approval_threshold,
        "require_approval": settings.require_approval,
        "autonomous_mode": settings.autonomous_mode,
        "sandbox_roots": [settings.workspace().to_string_lossy()],
        "denied_paths": [],
        "denied_commands": [],
        "limits": {
            "max_write_bytes": settings.max_write_bytes,
            "max_tool_calls": settings.max_tool_calls,
            "max_wall_clock_s": settings.max_wall_clock_s,
        },
        "invariants": [
            "the agent can never widen its own permissions",
            "high-risk actions wait for the user's approval",
            "the working folder is chosen by the user"
        ],
    }))
}

async fn list_approvals(State(state): State<Arc<AppState>>) -> Response {
    ok_json(json!({ "pending": state.approvals.pending_list(), "history": [] }))
}

async fn decide_approval(
    State(state): State<Arc<AppState>>,
    AxumPath(approval_id): AxumPath<String>,
    Json(body): Json<Value>,
) -> Response {
    let granted = body.get("granted").and_then(|v| v.as_bool()).unwrap_or(false);
    let reason = body.get("reason").and_then(|v| v.as_str()).unwrap_or("");
    match state.approvals.decide(&state.bus, &approval_id, granted, reason) {
        Some(decision) => ok_json(decision),
        None => err_json(StatusCode::NOT_FOUND, "unknown or already decided approval"),
    }
}

async fn list_questions(State(state): State<Arc<AppState>>) -> Response {
    ok_json(json!({ "pending": state.questions.pending_list() }))
}

async fn answer_question(
    State(state): State<Arc<AppState>>,
    AxumPath(question_id): AxumPath<String>,
    Json(body): Json<Value>,
) -> Response {
    let answers = body
        .get("answers")
        .cloned()
        .or_else(|| body.get("answer").cloned())
        .unwrap_or(Value::Null);
    if answers.is_null() {
        return err_json(StatusCode::BAD_REQUEST, "answers is required");
    }
    match state.questions.answer(&state.bus, &question_id, answers) {
        Some(payload) => ok_json(payload),
        None => err_json(StatusCode::NOT_FOUND, "unknown or already answered question"),
    }
}

async fn session_todos(
    State(state): State<Arc<AppState>>,
    AxumPath(session_id): AxumPath<String>,
) -> Response {
    let todos = state
        .todos
        .lock()
        .ok()
        .and_then(|map| map.get(&session_id).cloned())
        .unwrap_or_default();
    ok_json(json!({ "session_id": session_id, "todos": todos }))
}

async fn audit_log(State(state): State<Arc<AppState>>, Query(query): Params) -> Response {
    let limit = q_usize(&query, "limit", 100).clamp(1, 500);
    ok_json(json!({ "calls": state.db.tool_history(limit, None, None) }))
}

// ---------------------------------------------------------------------------
// models & providers
// ---------------------------------------------------------------------------

async fn list_models(State(state): State<Arc<AppState>>) -> Response {
    let settings = state.settings.get();
    ok_json(json!({ "providers": settings.provider_rows(), "routing": settings.routing }))
}

async fn models_routing(State(state): State<Arc<AppState>>) -> Response {
    ok_json(state.settings.get().routing_report())
}

async fn models_catalog(State(state): State<Arc<AppState>>) -> Response {
    let settings = state.settings.get();
    let mut models: Vec<Value> = Vec::new();
    for provider in &settings.providers {
        if !provider.enabled {
            continue;
        }
        for model in &provider.models {
            if !model.enabled || model.roles.iter().any(|r| r == "embedding") {
                continue;
            }
            models.push(json!({
                "ref": format!("{}/{}", provider.id, model.id),
                "id": model.id,
                "label": model.label,
                "provider": provider.id,
                "quality": model.quality,
                "context_window": model.context_window,
                "supports_vision": model.supports_vision,
                "supports_tools": model.supports_tools,
                "roles": model.roles,
            }));
        }
    }
    ok_json(json!({ "models": models, "routing": settings.routing, "roles": settings.routing }))
}

async fn models_profiles() -> Response {
    ok_json(json!({ "profiles": [], "active": null }))
}

async fn models_available() -> Response {
    ok_json(json!({ "models": [] }))
}

async fn list_providers(State(state): State<Arc<AppState>>) -> Response {
    ok_json(json!({ "providers": state.settings.get().provider_rows() }))
}

async fn get_provider(State(state): State<Arc<AppState>>, AxumPath(provider_id): AxumPath<String>) -> Response {
    let settings = state.settings.get();
    match settings.provider_rows().into_iter().find(|row| row["id"] == provider_id.as_str()) {
        Some(row) => ok_json(json!({ "provider": row, "health": null })),
        None => err_json(StatusCode::NOT_FOUND, "unknown provider"),
    }
}

async fn list_secrets(State(state): State<Arc<AppState>>) -> Response {
    let settings = state.settings.get();
    let secrets: Vec<Value> = settings
        .providers
        .iter()
        .map(|p| json!({
            "name": p.api_key_env,
            "present": !p.api_key.is_empty(),
            "target": "env",
            "provider": p.id,
        }))
        .collect();
    ok_json(json!({ "secrets": secrets }))
}

// ---------------------------------------------------------------------------
// memory, notifications, misc
// ---------------------------------------------------------------------------

async fn memory_stats(State(state): State<Arc<AppState>>) -> Response {
    let sessions = state.db.list_sessions(1000).len();
    let notes = state.db.notes_count();
    ok_json(json!({
        "storage": { "tables": { "sessions": sessions, "notes": notes, "messages": 0, "experiences": 0 } },
        "embeddings": { "mode": "keyword", "backend": "sqlite", "dim": 0, "semantic_quality": "lexical", "note": "native keyword recall" },
    }))
}

async fn list_notes(State(state): State<Arc<AppState>>, Query(query): Params) -> Response {
    let limit = q_usize(&query, "limit", 100).clamp(1, 500);
    ok_json(json!({ "notes": state.db.recent_notes(limit) }))
}

async fn add_note(State(state): State<Arc<AppState>>, Json(body): Json<Value>) -> Response {
    let content = body.get("content").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
    if content.is_empty() {
        return err_json(StatusCode::BAD_REQUEST, "content is required");
    }
    let kind = body.get("kind").and_then(|v| v.as_str()).unwrap_or("fact").to_string();
    let title = body.get("title").and_then(|v| v.as_str()).unwrap_or("").to_string();
    let tags: Vec<String> = body
        .get("tags")
        .and_then(|v| v.as_array())
        .map(|arr| arr.iter().filter_map(|x| x.as_str().map(String::from)).collect())
        .unwrap_or_default();
    let salience = body.get("salience").and_then(|v| v.as_f64()).unwrap_or(0.5);
    let id = state.db.add_note(&content, &kind, &title, &tags, salience, None);
    ok_json(json!({ "id": id, "ok": true }))
}

async fn delete_note(State(state): State<Arc<AppState>>, AxumPath(note_id): AxumPath<String>) -> Response {
    let removed = state.db.delete_notes(&[note_id.clone()]);
    ok_json(json!({ "deleted": removed > 0, "id": note_id }))
}

async fn search_memory(State(state): State<Arc<AppState>>, Query(query): Params) -> Response {
    let q = query.get("q").cloned().unwrap_or_default();
    let limit = q_usize(&query, "limit", 10).clamp(1, 50);
    let hits: Vec<Value> = state
        .db
        .search_notes(&q, limit, None)
        .into_iter()
        .map(|note| json!({ "note": note, "score": 1.0, "similarity": 1.0, "reasons": ["keyword"] }))
        .collect();
    ok_json(json!({ "hits": hits }))
}

async fn empty_preferences() -> Response {
    ok_json(json!({ "preferences": [] }))
}

async fn empty_schedules() -> Response {
    ok_json(json!({ "schedules": [] }))
}

async fn list_notifications(State(state): State<Arc<AppState>>, Query(query): Params) -> Response {
    let (mut rows, unread) = state.db.notifications(100);
    if query.get("unread_only").map(|v| v == "true" || v == "1").unwrap_or(false) {
        rows.retain(|n| n["read"].as_i64().unwrap_or(0) == 0);
    }
    ok_json(json!({ "notifications": rows, "unread": unread }))
}

async fn read_all_notifications(State(state): State<Arc<AppState>>) -> Response {
    state.db.mark_all_notifications_read();
    ok_json(json!({ "ok": true }))
}

async fn read_notification(State(state): State<Arc<AppState>>, AxumPath(id): AxumPath<String>) -> Response {
    state.db.mark_notification(&id, true);
    ok_json(json!({ "ok": true }))
}

async fn delete_notification(State(state): State<Arc<AppState>>, AxumPath(id): AxumPath<String>) -> Response {
    state.db.delete_notification(&id);
    ok_json(json!({ "deleted": true }))
}

async fn cursor_status(State(state): State<Arc<AppState>>) -> Response {
    let settings = state.settings.get();
    let controller = crate::desktop::controller();
    let mut status = controller.status();
    if let Some(map) = status.as_object_mut() {
        let color = map.get("color").and_then(|v| v.as_str()).unwrap_or("").to_string();
        if color.is_empty() && !settings.cursor_color.is_empty() {
            map.insert("color".into(), json!(settings.cursor_color));
        }
        map.insert("enabled".into(), json!(controller.is_enabled()));
    }
    ok_json(status)
}

async fn cursor_toggle(State(state): State<Arc<AppState>>, Json(body): Json<Value>) -> Response {
    let enabled = body.get("enabled").and_then(|v| v.as_bool()).unwrap_or(false);
    let color = body.get("color").and_then(|v| v.as_str()).map(|v| v.trim().to_string()).filter(|v| !v.is_empty());
    state.settings.update(|settings| {
        settings.cursor_enabled = enabled;
        if let Some(color) = &color {
            settings.cursor_color = color.clone();
        }
    });
    let color_for = color.clone();
    let status = tokio::task::spawn_blocking(move || {
        crate::desktop::controller().set_enabled(enabled, color_for.as_deref())
    })
    .await
    .unwrap_or_else(|_| json!({}));
    state.bus.publish("cursor.state", status.clone(), None, None);
    ok_json(status)
}

async fn cursor_demo() -> Response {
    let result = tokio::task::spawn_blocking(|| crate::desktop::controller().demo())
        .await
        .unwrap_or_else(|_| json!({ "ok": false, "error": "demo task failed" }));
    ok_json(result)
}

async fn cursor_point(Json(body): Json<Value>) -> Response {
    let x = body.get("x").and_then(|v| v.as_i64()).unwrap_or(0);
    let y = body.get("y").and_then(|v| v.as_i64()).unwrap_or(0);
    let click = body.get("click").and_then(|v| v.as_bool()).unwrap_or(false);
    let result = tokio::task::spawn_blocking(move || {
        let controller = crate::desktop::controller();
        if !controller.is_enabled() {
            return json!({ "ok": false, "error": "the virtual pointer is off", "status": controller.status() });
        }
        let moved = controller.move_to(x as f64, y as f64, true);
        let mut clicked = false;
        if click {
            controller.press();
            clicked = crate::desktop::click(x as i32, y as i32, "left", 1, true).is_ok();
        }
        let mut out = controller.status();
        if let Some(map) = out.as_object_mut() {
            map.insert("ok".into(), json!(true));
            map.insert("moved".into(), json!(moved));
            map.insert("clicked".into(), json!(clicked));
        }
        out
    })
    .await
    .unwrap_or_else(|_| json!({ "ok": false, "error": "point task failed" }));
    ok_json(result)
}

async fn cursor_wiggle(Query(query): Query<HashMap<String, String>>) -> Response {
    let seconds = query.get("seconds").and_then(|v| v.parse::<f64>().ok()).unwrap_or(0.8);
    let status = tokio::task::spawn_blocking(move || {
        let controller = crate::desktop::controller();
        if controller.is_enabled() {
            controller.wiggle(seconds);
        }
        controller.status()
    })
    .await
    .unwrap_or_else(|_| json!({}));
    ok_json(status)
}

async fn voice_status(State(state): State<Arc<AppState>>) -> Response {
    ok_json(state.voice.status().await)
}

async fn voice_devices() -> Response {
    ok_json(json!({ "devices": [] }))
}

async fn voice_ws(ws: WebSocketUpgrade, State(state): State<Arc<AppState>>, Query(query): Params) -> Response {
    let lang = query.get("lang").cloned().unwrap_or_else(|| "fa".to_string());
    crate::voice::ws_upgrade(ws, state, lang).await
}

async fn voice_transcribe(State(state): State<Arc<AppState>>, mut multipart: Multipart) -> Response {
    let mut wav: Option<Vec<u8>> = None;
    let mut language: Option<String> = None;
    while let Ok(Some(field)) = multipart.next_field().await {
        let name = field.name().unwrap_or("").to_string();
        if name == "language" || name == "lang" {
            if let Ok(text) = field.text().await {
                language = Some(text);
            }
            continue;
        }
        let Ok(bytes) = field.bytes().await else {
            return err_json(StatusCode::BAD_REQUEST, "could not read the audio upload");
        };
        if bytes.len() > 32 * 1024 * 1024 {
            return err_json(StatusCode::PAYLOAD_TOO_LARGE, "audio is larger than the 32 MB limit");
        }
        if wav.is_none() {
            wav = Some(bytes.to_vec());
        }
    }
    let Some(bytes) = wav else {
        return err_json(StatusCode::BAD_REQUEST, "an audio file field is required");
    };
    match crate::voice::transcribe(&state, bytes, language.as_deref()).await {
        Ok(result) => ok_json(result),
        Err(error) => err_json(StatusCode::BAD_REQUEST, error),
    }
}

async fn voice_speak(State(state): State<Arc<AppState>>, Json(body): Json<Value>) -> Response {
    let text = body.get("text").and_then(|v| v.as_str()).unwrap_or("");
    let voice = body.get("voice").and_then(|v| v.as_str());
    let lang = body.get("language").or_else(|| body.get("lang")).and_then(|v| v.as_str());
    let rate = body.get("rate").and_then(|v| v.as_i64()).map(|v| v as i32);
    let format = body.get("format").and_then(|v| v.as_str());
    match state.voice.speak(text, voice, lang, rate, format).await {
        Ok(spoken) => {
            let mut headers = axum::http::HeaderMap::new();
            headers.insert(header::CONTENT_TYPE, spoken.mime.parse().unwrap());
            headers.insert(header::CACHE_CONTROL, "private, max-age=86400".parse().unwrap());
            headers.insert("x-sample-rate", spoken.sample_rate.to_string().parse().unwrap());
            headers.insert("x-channels", "1".parse().unwrap());
            headers.insert("x-bits", "16".parse().unwrap());
            headers.insert(header::ACCESS_CONTROL_EXPOSE_HEADERS, "x-sample-rate, x-channels, x-bits".parse().unwrap());
            (headers, spoken.bytes).into_response()
        }
        Err(error) => err_json(StatusCode::BAD_REQUEST, error),
    }
}

async fn voice_prepare(State(state): State<Arc<AppState>>, Json(body): Json<Value>) -> Response {
    let voice = body.get("voice").and_then(|v| v.as_str());
    let lang = body.get("language").or_else(|| body.get("lang")).and_then(|v| v.as_str());
    match state.voice.prepare_voice(voice, lang).await {
        Ok(value) => ok_json(value),
        Err(error) => err_json(StatusCode::BAD_REQUEST, error),
    }
}

async fn voice_import(State(state): State<Arc<AppState>>, mut multipart: Multipart) -> Response {
    let mut onnx: Option<(Option<String>, Vec<u8>)> = None;
    let mut config: Option<Vec<u8>> = None;
    let mut label = String::new();
    let mut lang: Option<String> = None;
    let mut gender: Option<String> = None;
    let mut description: Option<String> = None;
    while let Ok(Some(field)) = multipart.next_field().await {
        let name = field.name().unwrap_or("").to_string();
        match name.as_str() {
            "label" => {
                if let Ok(text) = field.text().await {
                    label = text;
                }
            }
            "lang" | "language" => {
                if let Ok(text) = field.text().await {
                    lang = Some(text);
                }
            }
            "gender" => {
                if let Ok(text) = field.text().await {
                    gender = Some(text);
                }
            }
            "description" => {
                if let Ok(text) = field.text().await {
                    description = Some(text);
                }
            }
            "onnx" | "model" => {
                let file_name = field.file_name().map(|value| value.to_string());
                match field.bytes().await {
                    Ok(bytes) => onnx = Some((file_name, bytes.to_vec())),
                    Err(_) => return err_json(StatusCode::BAD_REQUEST, "could not read the model upload"),
                }
            }
            "config" | "onnx_json" => match field.bytes().await {
                Ok(bytes) => config = Some(bytes.to_vec()),
                Err(_) => return err_json(StatusCode::BAD_REQUEST, "could not read the config upload"),
            },
            _ => {}
        }
    }
    let Some((onnx_name, onnx_bytes)) = onnx else {
        return err_json(StatusCode::BAD_REQUEST, "a .onnx model file is required");
    };
    let Some(config_bytes) = config else {
        return err_json(StatusCode::BAD_REQUEST, "the matching .onnx.json config file is required");
    };
    match state
        .voice
        .import_voice(label, lang, gender, description, onnx_name, onnx_bytes, config_bytes)
        .await
    {
        Ok(value) => ok_json(value),
        Err(error) => err_json(StatusCode::BAD_REQUEST, error),
    }
}

async fn voice_delete(State(state): State<Arc<AppState>>, AxumPath(voice_id): AxumPath<String>) -> Response {
    match state.voice.delete_voice(&voice_id).await {
        Ok(value) => ok_json(value),
        Err(error) => err_json(StatusCode::BAD_REQUEST, error),
    }
}

async fn reports_overview(State(state): State<Arc<AppState>>) -> Response {
    let missions = state.db.list_missions(200, None);
    let total = missions.len();
    let completed = missions.iter().filter(|m| m["status"] == "completed").count();
    let failed = missions.iter().filter(|m| m["status"] == "failed").count();
    let tokens_in: i64 = missions.iter().filter_map(|m| m["tokens_in"].as_i64()).sum();
    let tokens_out: i64 = missions.iter().filter_map(|m| m["tokens_out"].as_i64()).sum();
    ok_json(json!({
        "missions": { "total": total, "completed": completed, "failed": failed, "running": missions.iter().filter(|m| m["status"] == "running").count() },
        "tokens": { "in": tokens_in, "out": tokens_out },
        "tools": { "calls": state.db.tool_stats().values().map(|s| s.calls).sum::<i64>() },
    }))
}

async fn empty_errors() -> Response {
    ok_json(json!({ "patterns": [] }))
}

async fn empty_experience() -> Response {
    ok_json(json!({ "experiences": [] }))
}

async fn empty_projects() -> Response {
    ok_json(json!({ "projects": [] }))
}

// ---------------------------------------------------------------------------
// WebSocket
// ---------------------------------------------------------------------------

async fn ws_handler(ws: WebSocketUpgrade, State(state): State<Arc<AppState>>, Query(query): Params) -> Response {
    let after: u64 = query.get("after").and_then(|v| v.parse().ok()).unwrap_or(0);
    ws.on_upgrade(move |socket| ws_loop(socket, state, after))
}

async fn send_json(socket: &mut WebSocket, value: &Value) -> bool {
    let text = match serde_json::to_string(value) {
        Ok(text) => text,
        Err(_) => return true,
    };
    socket.send(Message::Text(text.into())).await.is_ok()
}

async fn ws_loop(mut socket: WebSocket, state: Arc<AppState>, after: u64) {
    let mut rx = state.bus.subscribe();
    let mut last_sent = after;
    for event in state.bus.recent(80) {
        if event.seq > after {
            let value = serde_json::to_value(&event).unwrap_or(Value::Null);
            if !send_json(&mut socket, &value).await {
                return;
            }
            last_sent = last_sent.max(event.seq);
        }
    }
    loop {
        tokio::select! {
            event = rx.recv() => {
                match event {
                    Ok(event) => {
                        if event.seq <= last_sent { continue; }
                        last_sent = event.seq;
                        let value = serde_json::to_value(&event).unwrap_or(Value::Null);
                        if !send_json(&mut socket, &value).await { break; }
                    }
                    Err(tokio::sync::broadcast::error::RecvError::Lagged(_)) => continue,
                    Err(tokio::sync::broadcast::error::RecvError::Closed) => break,
                }
            }
            incoming = socket.recv() => {
                match incoming {
                    Some(Ok(Message::Text(text))) => {
                        handle_ws_text(&state, &mut socket, text.as_str()).await;
                    }
                    Some(Ok(Message::Close(_))) | None => break,
                    Some(Ok(_)) => {}
                    Some(Err(_)) => break,
                }
            }
        }
    }
}

async fn handle_ws_text(state: &Arc<AppState>, socket: &mut WebSocket, text: &str) {
    let Ok(message) = serde_json::from_str::<Value>(text) else {
        let _ = send_json(socket, &json!({ "kind": "error", "data": { "message": "invalid JSON" } })).await;
        return;
    };
    let kind = message
        .get("type")
        .or_else(|| message.get("kind"))
        .and_then(|v| v.as_str())
        .unwrap_or("");
    match kind {
        "ping" => {
            let _ = send_json(socket, &json!({ "kind": "pong", "data": { "ts": message.get("ts") } })).await;
        }
        "replay" => {
            let limit = message.get("limit").and_then(|v| v.as_u64()).unwrap_or(100).clamp(1, 400) as usize;
            for event in state.bus.recent(limit) {
                let value = serde_json::to_value(&event).unwrap_or(Value::Null);
                if !send_json(socket, &value).await {
                    break;
                }
            }
        }
        "approval.decision" => {
            let id = message.get("id").and_then(|v| v.as_str()).unwrap_or("");
            let granted = message.get("granted").and_then(|v| v.as_bool()).unwrap_or(false);
            let reason = message.get("reason").and_then(|v| v.as_str()).unwrap_or("");
            match state.approvals.decide(&state.bus, id, granted, reason) {
                Some(decision) => {
                    let _ = send_json(socket, &json!({ "kind": "approval.ack", "data": decision })).await;
                }
                None => {
                    let _ = send_json(socket, &json!({ "kind": "error", "data": { "message": "unknown approval id" } })).await;
                }
            }
        }
        "mission.cancel" => {
            let mission_id = message.get("mission_id").and_then(|v| v.as_str()).unwrap_or("").to_string();
            let flag = state.cancel_by_mission.lock().await.get(&mission_id).cloned();
            let interrupted = if let Some(flag) = flag {
                flag.store(true, std::sync::atomic::Ordering::SeqCst);
                true
            } else {
                false
            };
            let _ = send_json(socket, &json!({ "kind": "mission.cancel.ack", "data": { "mission_id": mission_id, "interrupted": interrupted } })).await;
        }
        other => {
            let _ = send_json(socket, &json!({ "kind": "error", "data": { "message": format!("unknown message type: {other}") } })).await;
        }
    }
}
