//! Tools brought over from OpenCode's catalog: exact-string editing, glob and
//! grep search, a todo list, skills, asking the user, subagents, parallel
//! batches, git worktrees and session renaming.

use super::fs::{arg_bool, arg_str, arg_u64};
use super::shell::run_command;
use super::{clip, resolve_path, AppState, ToolOutcome, TurnCtx};
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, SystemTime};

fn arg_any_str(args: &Value, keys: &[&str]) -> Option<String> {
    keys.iter().find_map(|key| arg_str(args, key))
}

fn arg_any_bool(args: &Value, keys: &[&str], default: bool) -> bool {
    keys.iter()
        .find_map(|key| args.get(*key).and_then(|v| v.as_bool()))
        .unwrap_or(default)
}

fn rel_slash(path: &Path, base: &Path) -> String {
    path.strip_prefix(base)
        .unwrap_or(path)
        .to_string_lossy()
        .replace('\\', "/")
}

fn skipped_dir(name: &str, hidden: bool) -> bool {
    if name == ".git" || name == "node_modules" || name == "target" || name == "__pycache__" || name == ".venv" {
        return true;
    }
    !hidden && name.starts_with('.')
}

// ---------------------------------------------------------------------------
// edit — exact string replacement (OpenCode's `edit`)
// ---------------------------------------------------------------------------

pub async fn edit(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let raw = arg_str(args, "path").unwrap_or_default();
    if raw.trim().is_empty() {
        return ToolOutcome::fail("path is required");
    }
    let old = arg_any_str(args, &["old_string", "oldString"]).unwrap_or_default();
    if old.is_empty() {
        return ToolOutcome::fail("old_string is required and must not be empty");
    }
    let new = arg_any_str(args, &["new_string", "newString"]).unwrap_or_default();
    if old == new {
        return ToolOutcome::fail("new_string must differ from old_string");
    }
    let replace_all = arg_any_bool(args, &["replace_all", "replaceAll"], false);
    let target = resolve_path(&tctx.workspace(), &raw);
    if !target.is_file() {
        return ToolOutcome::fail(format!("file not found: {}", target.display()));
    }
    let Ok(text) = fs::read_to_string(&target) else {
        return ToolOutcome::fail(format!("cannot read {} as UTF-8 text", target.display()));
    };
    let count = text.matches(old.as_str()).count();
    if count == 0 {
        return ToolOutcome::fail(
            "old_string was not found in the file. Read the file and copy the exact text, including whitespace.",
        );
    }
    if count > 1 && !replace_all {
        return ToolOutcome::fail(format!(
            "old_string appears {count} times. Add more surrounding context to make it unique, or pass replace_all=true."
        ));
    }
    let updated = if replace_all {
        text.replace(old.as_str(), new.as_str())
    } else {
        text.replacen(old.as_str(), new.as_str(), 1)
    };
    let replaced = if replace_all { count } else { 1 };
    match fs::write(&target, updated.as_bytes()) {
        Ok(_) => ToolOutcome::ok_data(
            format!("Edited {}: replaced {replaced} occurrence(s).", target.display()),
            json!({ "path": target.to_string_lossy(), "replacements": replaced }),
        ),
        Err(error) => ToolOutcome::fail(format!("cannot write {}: {error}", target.display())),
    }
}

// ---------------------------------------------------------------------------
// glob — find files by pattern (OpenCode's `glob`)
// ---------------------------------------------------------------------------

pub async fn glob(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let pattern = arg_str(args, "pattern").unwrap_or_default();
    if pattern.trim().is_empty() {
        return ToolOutcome::fail("pattern is required, e.g. '**/*.rs' or '*.md'");
    }
    let base = resolve_path(&tctx.workspace(), &arg_str(args, "path").unwrap_or_default());
    if !base.is_dir() {
        return ToolOutcome::fail(format!("directory not found: {}", base.display()));
    }
    let hidden = arg_bool(args, "hidden", false);
    let limit = arg_u64(args, "limit", 100).clamp(1, 1000) as usize;
    let pattern = pattern.trim().to_string();
    let Ok(matcher) = glob::Pattern::new(&pattern) else {
        return ToolOutcome::fail(format!("invalid glob pattern: {pattern}"));
    };
    let short = pattern.strip_prefix("**/").unwrap_or(&pattern);
    let short_matcher = glob::Pattern::new(short).ok();

    let mut hits: Vec<(String, SystemTime)> = Vec::new();
    let walker = walkdir::WalkDir::new(&base)
        .max_depth(16)
        .follow_links(false)
        .into_iter()
        .filter_entry(|entry| entry.depth() == 0 || !skipped_dir(&entry.file_name().to_string_lossy(), hidden));
    for entry in walker.filter_map(|e| e.ok()) {
        if !entry.file_type().is_file() {
            continue;
        }
        let rel = rel_slash(entry.path(), &base);
        let name = entry.file_name().to_string_lossy().to_string();
        let hit = matcher.matches(&rel)
            || matcher.matches(&name)
            || short_matcher
                .as_ref()
                .map(|m| m.matches(&rel) || m.matches(&name))
                .unwrap_or(false);
        if !hit {
            continue;
        }
        let modified = entry
            .metadata()
            .ok()
            .and_then(|m| m.modified().ok())
            .unwrap_or(SystemTime::UNIX_EPOCH);
        hits.push((rel, modified));
    }
    hits.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    hits.truncate(limit);
    let paths: Vec<String> = hits.iter().map(|(rel, _)| rel.clone()).collect();
    let summary = if paths.is_empty() {
        format!("No files matched {pattern} in {}", base.display())
    } else {
        format!("{} file(s) matching {pattern}:\n{}", paths.len(), paths.join("\n"))
    };
    ToolOutcome::ok_data(summary, json!({ "pattern": pattern, "path": base.to_string_lossy(), "files": paths }))
}

// ---------------------------------------------------------------------------
// grep — search file contents (OpenCode's `grep`)
// ---------------------------------------------------------------------------

pub async fn grep(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let pattern = arg_str(args, "pattern").unwrap_or_default();
    if pattern.is_empty() {
        return ToolOutcome::fail("pattern is required");
    }
    let base = resolve_path(&tctx.workspace(), &arg_str(args, "path").unwrap_or_default());
    if !base.is_dir() {
        return ToolOutcome::fail(format!("directory not found: {}", base.display()));
    }
    let include = arg_str(args, "include").unwrap_or_default();
    let literal = arg_bool(args, "literal", false);
    let case_sensitive = arg_any_bool(args, &["case_sensitive", "caseSensitive"], true);
    let limit = arg_u64(args, "limit", 100).clamp(1, 1000) as usize;
    let hidden = arg_bool(args, "hidden", false);

    let regex_source = if literal { regex::escape(&pattern) } else { pattern.clone() };
    let re = match regex::RegexBuilder::new(&regex_source).case_insensitive(!case_sensitive).build() {
        Ok(re) => re,
        Err(error) => return ToolOutcome::fail(format!("invalid regular expression: {error}")),
    };
    let include_patterns: Vec<glob::Pattern> = include
        .split(',')
        .map(|piece| piece.trim())
        .filter(|piece| !piece.is_empty())
        .filter_map(|piece| glob::Pattern::new(piece).ok())
        .collect();

    let mut matches: Vec<Value> = Vec::new();
    let mut lines: Vec<String> = Vec::new();
    let walker = walkdir::WalkDir::new(&base)
        .max_depth(16)
        .follow_links(false)
        .into_iter()
        .filter_entry(|entry| entry.depth() == 0 || !skipped_dir(&entry.file_name().to_string_lossy(), hidden));
    'files: for entry in walker.filter_map(|e| e.ok()) {
        if !entry.file_type().is_file() {
            continue;
        }
        let rel = rel_slash(entry.path(), &base);
        let name = entry.file_name().to_string_lossy().to_string();
        if !include_patterns.is_empty() {
            let short = include.strip_prefix("**/").unwrap_or(&include);
            let short_ok = glob::Pattern::new(short)
                .map(|m| m.matches(&rel) || m.matches(&name))
                .unwrap_or(false);
            if !(include_patterns.iter().any(|m| m.matches(&rel) || m.matches(&name)) || short_ok) {
                continue;
            }
        }
        let Ok(meta) = entry.metadata() else { continue };
        if meta.len() > 2 * 1024 * 1024 {
            continue;
        }
        let Ok(bytes) = fs::read(entry.path()) else { continue };
        if bytes[..bytes.len().min(8192)].contains(&0) {
            continue;
        }
        let text = String::from_utf8_lossy(&bytes);
        for (index, line) in text.lines().enumerate() {
            if re.is_match(line) {
                let preview: String = line.chars().take(240).collect();
                lines.push(format!("{rel}:{}: {preview}", index + 1));
                matches.push(json!({ "path": rel, "line": index + 1, "text": preview }));
                if matches.len() >= limit {
                    break 'files;
                }
            }
        }
    }
    let summary = if lines.is_empty() {
        format!("No matches for {pattern} in {}", base.display())
    } else {
        format!("{} match(es) for {pattern}:\n{}", lines.len(), lines.join("\n"))
    };
    ToolOutcome::ok_data(
        summary,
        json!({ "pattern": pattern, "path": base.to_string_lossy(), "matches": matches }),
    )
}

// ---------------------------------------------------------------------------
// todowrite — the model's task list (OpenCode's `todowrite`)
// ---------------------------------------------------------------------------

pub async fn todowrite(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let Some(items) = args.get("todos").and_then(|v| v.as_array()) else {
        return ToolOutcome::fail("todos must be an array of {content, status}");
    };
    let mut todos: Vec<Value> = Vec::new();
    for item in items {
        let content = item.get("content").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        if content.is_empty() {
            continue;
        }
        let status = match item.get("status").and_then(|v| v.as_str()).unwrap_or("pending") {
            "pending" => "pending",
            "in_progress" | "in-progress" => "in_progress",
            "completed" | "done" => "completed",
            "cancelled" | "canceled" => "cancelled",
            _ => "pending",
        };
        todos.push(json!({ "content": content, "status": status }));
    }
    if let Ok(mut map) = state.todos.lock() {
        map.insert(tctx.session_id.clone(), todos.clone());
    }
    state
        .bus
        .publish("todo.updated", json!({ "todos": todos }), Some(&tctx.session_id), Some(&tctx.mission_id));
    let total = todos.len();
    let completed = todos.iter().filter(|t| t["status"] == "completed").count();
    let active: Vec<String> = todos
        .iter()
        .filter(|t| t["status"] == "in_progress")
        .filter_map(|t| t["content"].as_str().map(String::from))
        .collect();
    let mut summary = format!("Todos updated: {completed}/{total} completed");
    if !active.is_empty() {
        summary.push_str(&format!(". In progress: {}", active.join(", ")));
    }
    let list = todos
        .iter()
        .map(|t| format!("[{}] {}", t["status"].as_str().unwrap_or(""), t["content"].as_str().unwrap_or("")))
        .collect::<Vec<_>>()
        .join("\n");
    ToolOutcome::ok_data(format!("{summary}\n{list}"), json!({ "todos": todos }))
}

// ---------------------------------------------------------------------------
// skill — load a skill's SKILL.md instructions (OpenCode's `skill`)
// ---------------------------------------------------------------------------

fn skill_roots(workspace: &Path) -> Vec<PathBuf> {
    let mut roots = vec![
        workspace.join(".arc").join("skills"),
        workspace.join(".opencode").join("skills"),
    ];
    if let Some(home) = std::env::var_os("HOME").or_else(|| std::env::var_os("USERPROFILE")) {
        let home = PathBuf::from(home);
        roots.push(home.join(".arc").join("skills"));
        roots.push(home.join(".config").join("opencode").join("skills"));
    }
    roots
}

fn skill_description(path: &Path, fallback: &str) -> String {
    let Ok(text) = fs::read_to_string(path) else {
        return fallback.to_string();
    };
    let mut in_front = false;
    for (index, line) in text.lines().enumerate() {
        let trimmed = line.trim();
        if index == 0 && trimmed == "---" {
            in_front = true;
            continue;
        }
        if in_front {
            if trimmed == "---" {
                in_front = false;
                continue;
            }
            if let Some(rest) = trimmed.strip_prefix("description:") {
                let value = rest.trim().trim_matches('"').trim_matches('\'').to_string();
                if !value.is_empty() {
                    return value;
                }
            }
            continue;
        }
        if let Some(rest) = trimmed.strip_prefix("# ") {
            return rest.trim().to_string();
        }
    }
    fallback.to_string()
}

/// Every skill folder that has a SKILL.md, as (name, description, folder, skill_md).
fn discover_skills(workspace: &Path) -> Vec<(String, String, PathBuf, PathBuf)> {
    let mut found: Vec<(String, String, PathBuf, PathBuf)> = Vec::new();
    for root in skill_roots(workspace) {
        let Ok(entries) = fs::read_dir(&root) else { continue };
        let mut dirs: Vec<PathBuf> = entries.filter_map(|e| e.ok().map(|e| e.path())).filter(|p| p.is_dir()).collect();
        dirs.sort();
        for dir in dirs {
            let skill_md = dir.join("SKILL.md");
            if !skill_md.is_file() {
                continue;
            }
            let name = dir.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
            if found.iter().any(|(existing, _, _, _)| existing.eq_ignore_ascii_case(&name)) {
                continue;
            }
            let description = skill_description(&skill_md, &name);
            found.push((name, description, dir, skill_md));
        }
    }
    found
}

/// (name, description) pairs advertised to the model in the system prompt.
pub fn available_skills(workspace: &Path) -> Vec<(String, String)> {
    discover_skills(workspace)
        .into_iter()
        .map(|(name, description, _, _)| (name, description))
        .collect()
}

pub async fn skill(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let workspace = tctx.workspace();
    let skills = discover_skills(&workspace);
    let wanted = arg_any_str(args, &["name", "skill", "id"]).unwrap_or_default().trim().to_string();
    if wanted.is_empty() {
        if skills.is_empty() {
            return ToolOutcome::ok_data(
                "No skills are installed. Add a folder with a SKILL.md under .arc/skills/<name>/ in the working folder or ~/.arc/skills/<name>/.",
                json!({ "skills": [] }),
            );
        }
        let lines: Vec<String> = skills
            .iter()
            .map(|(name, description, _, _)| format!("- {name}: {description}"))
            .collect();
        return ToolOutcome::ok_data(
            format!("Available skills (call skill(name=...) to load one):\n{}", lines.join("\n")),
            json!({ "skills": skills.iter().map(|(n, d, _, _)| json!({ "name": n, "description": d })).collect::<Vec<_>>() }),
        );
    }
    let Some((name, description, dir, skill_md)) = skills
        .iter()
        .find(|(name, _, _, _)| name.eq_ignore_ascii_case(&wanted))
    else {
        let names: Vec<String> = skills.iter().map(|(name, _, _, _)| name.clone()).collect();
        return ToolOutcome::fail(format!(
            "unknown skill '{wanted}'. Available skills: {}",
            if names.is_empty() { "(none)".to_string() } else { names.join(", ") }
        ));
    };
    let Ok(text) = fs::read_to_string(skill_md) else {
        return ToolOutcome::fail(format!("cannot read {}", skill_md.display()));
    };
    let mut files: Vec<String> = Vec::new();
    for entry in walkdir::WalkDir::new(dir).max_depth(4).into_iter().filter_map(|e| e.ok()) {
        if entry.file_type().is_file() {
            let rel = rel_slash(entry.path(), dir);
            if rel != "SKILL.md" {
                files.push(rel);
            }
        }
    }
    files.sort();
    let mut body = format!("Skill '{name}' — {description}\n\n{}", clip(&text, 60_000));
    if !files.is_empty() {
        body.push_str(&format!("\n\nBundled files in {}:\n{}", dir.display(), files.join("\n")));
    }
    ToolOutcome::ok_data(
        body,
        json!({ "name": name, "description": description, "path": skill_md.to_string_lossy(), "files": files }),
    )
}

// ---------------------------------------------------------------------------
// question — ask the user and wait for the answer (OpenCode's `question`)
// ---------------------------------------------------------------------------

pub async fn question(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let Some(raw) = args.get("questions").and_then(|v| v.as_array()) else {
        return ToolOutcome::fail("questions must be a non-empty array of {header, question, options}");
    };
    let mut questions: Vec<Value> = Vec::new();
    for item in raw.iter().take(6) {
        let prompt = item.get("question").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        if prompt.is_empty() {
            continue;
        }
        let header = item.get("header").and_then(|v| v.as_str()).unwrap_or("Question").trim().to_string();
        let multiple = item.get("multiple").and_then(|v| v.as_bool()).unwrap_or(false);
        let options: Vec<Value> = item
            .get("options")
            .and_then(|v| v.as_array())
            .map(|list| {
                list.iter()
                    .filter_map(|opt| {
                        let label = opt.get("label").and_then(|v| v.as_str())?.trim().to_string();
                        if label.is_empty() {
                            return None;
                        }
                        let description = opt.get("description").and_then(|v| v.as_str()).unwrap_or("").to_string();
                        Some(json!({ "label": label, "description": description }))
                    })
                    .collect()
            })
            .unwrap_or_default();
        questions.push(json!({ "header": header, "question": prompt, "options": options, "multiple": multiple }));
    }
    if questions.is_empty() {
        return ToolOutcome::fail("every question needs a non-empty 'question' field");
    }
    let timeout_s = state.settings.get().approval_timeout_s.clamp(60.0, 900.0);
    let (id, rx) = state.questions.request(
        &state.bus,
        json!(questions),
        Some(&tctx.session_id),
        Some(&tctx.mission_id),
        timeout_s,
    );
    let answers = tokio::select! {
        result = rx => result.unwrap_or(Value::Null),
        _ = tokio::time::sleep(Duration::from_secs_f64(timeout_s)) => {
            state.questions.expire(&state.bus, &id);
            Value::Null
        }
    };
    if answers.is_null() {
        return ToolOutcome::fail(
            "the user did not answer (cancelled or timed out). Continue with a sensible default and state the assumption you made.",
        );
    }
    let list: Vec<Value> = match &answers {
        Value::Array(items) => items.clone(),
        Value::String(text) => vec![json!(text)],
        other => vec![other.clone()],
    };
    let mut lines: Vec<String> = Vec::new();
    for (index, q) in questions.iter().enumerate() {
        let prompt = q["question"].as_str().unwrap_or("");
        let answer = list
            .get(index)
            .map(|v| match v {
                Value::String(text) => text.clone(),
                other => other.to_string(),
            })
            .unwrap_or_default();
        lines.push(format!("Q: {prompt}\nA: {answer}"));
    }
    let text = format!("The user answered:\n{}", lines.join("\n"));
    ToolOutcome::ok_data(text, json!({ "answers": list }))
}

// ---------------------------------------------------------------------------
// subagent — run a child agent and return its final answer (OpenCode's `subagent`)
// ---------------------------------------------------------------------------

pub async fn subagent(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    if tctx.depth >= 1 {
        return ToolOutcome::fail("subagent nesting is limited to one level; finish this task yourself");
    }
    let prompt = arg_str(args, "prompt").unwrap_or_default().trim().to_string();
    if prompt.is_empty() {
        return ToolOutcome::fail("prompt is required — give the subagent the complete task");
    }
    let description = arg_str(args, "description")
        .unwrap_or_else(|| "subagent".into())
        .trim()
        .chars()
        .take(60)
        .collect::<String>();
    let title = format!("subagent: {description}");
    let child = state.db.ensure_session(None, &title);
    let workspace = tctx.workspace().to_string_lossy().to_string();
    let result = crate::agent::run_turn_boxed(
        state.clone(),
        child.id.clone(),
        prompt,
        Vec::new(),
        Some(workspace),
        tctx.depth + 1,
    )
    .await;
    let text = result.get("text").and_then(|v| v.as_str()).unwrap_or("").to_string();
    let ok = result.get("ok").and_then(|v| v.as_bool()).unwrap_or(false);
    let status = result.get("status").and_then(|v| v.as_str()).unwrap_or("failed").to_string();
    let duration = result.get("duration_s").and_then(|v| v.as_f64()).unwrap_or(0.0);
    let output = if ok {
        format!("Subagent finished in {duration:.1}s (session {}).\n\n{text}", child.id)
    } else {
        format!("Subagent ended with status '{status}' (session {}).\n\n{text}", child.id)
    };
    ToolOutcome {
        ok,
        output: clip(&output, 8000),
        error: if ok { None } else { Some(format!("subagent {status}")) },
        data: json!({
            "session_id": child.id,
            "ok": ok,
            "status": status,
            "duration_s": duration,
            "text": clip(&text, 8000),
        }),
        artifacts: Vec::new(),
        duration_ms: 0.0,
    }
}

// ---------------------------------------------------------------------------
// batch — run several tool calls in parallel (OpenCode's Code Mode use case)
// ---------------------------------------------------------------------------

pub async fn batch(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let Some(calls) = args.get("calls").and_then(|v| v.as_array()) else {
        return ToolOutcome::fail("calls must be an array of {tool, args}");
    };
    if calls.is_empty() {
        return ToolOutcome::fail("calls is empty");
    }
    if calls.len() > 8 {
        return ToolOutcome::fail("at most 8 calls per batch");
    }
    let settings = state.settings.get();
    let definitions = super::definitions();
    let mut parsed: Vec<(String, Value)> = Vec::new();
    for item in calls {
        let name = item.get("tool").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        if name.is_empty() {
            return ToolOutcome::fail("each call needs a tool name");
        }
        if name == "batch" {
            return ToolOutcome::fail("batch cannot call itself");
        }
        if !definitions.iter().any(|d| d.name == name) {
            return ToolOutcome::fail(format!("unknown tool: {name}"));
        }
        if super::approval_required(&settings, &name) {
            return ToolOutcome::fail(format!(
                "{name} needs the user's approval, so it cannot run inside batch — call it directly"
            ));
        }
        let call_args = item.get("args").cloned().unwrap_or_else(|| json!({}));
        parsed.push((name, call_args));
    }
    let tctx_ref: &TurnCtx = tctx;
    let futures = parsed.iter().map(|(name, call_args)| {
        let state = state.clone();
        let name = name.clone();
        let call_args = call_args.clone();
        async move {
            let outcome = super::execute(&state, tctx_ref, &name, &call_args).await;
            (name, outcome)
        }
    });
    let results = futures_util::future::join_all(futures).await;
    let mut sections: Vec<String> = Vec::new();
    let mut rows: Vec<Value> = Vec::new();
    for (name, outcome) in &results {
        let body = if outcome.ok {
            clip(&outcome.output, 4000)
        } else {
            format!("ERROR: {}", outcome.error.clone().unwrap_or_else(|| "failed".into()))
        };
        sections.push(format!("## {name}\n{body}"));
        rows.push(json!({
            "tool": name,
            "ok": outcome.ok,
            "output": clip(&outcome.output, 4000),
            "error": outcome.error,
        }));
    }
    let ok_count = results.iter().filter(|(_, outcome)| outcome.ok).count();
    ToolOutcome::ok_data(
        format!("Batch finished: {ok_count}/{} ok\n\n{}", results.len(), sections.join("\n\n")),
        json!({ "results": rows }),
    )
}

// ---------------------------------------------------------------------------
// worktrees — git worktree management (OpenCode's `worktree_*`)
// ---------------------------------------------------------------------------

fn valid_worktree_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 60
        && name.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.'))
        && !name.starts_with('.')
}

fn worktrees_dir(workspace: &Path) -> PathBuf {
    workspace.join(".arc").join("worktrees")
}

pub async fn worktree_create(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let name = arg_str(args, "name").unwrap_or_default().trim().to_string();
    if !valid_worktree_name(&name) {
        return ToolOutcome::fail("name must use letters, digits, '-', '_' or '.' (max 60 chars)");
    }
    let root = tctx.workspace();
    let dir = worktrees_dir(&root).join(&name);
    if dir.exists() {
        return ToolOutcome::fail(format!("worktree already exists: {}", dir.display()));
    }
    if let Some(parent) = dir.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let branch = format!("arc/{name}");
    let path_arg = dir.to_string_lossy().to_string();
    let mut command = vec![
        "worktree".to_string(),
        "add".to_string(),
        "-b".to_string(),
        branch.clone(),
        path_arg.clone(),
    ];
    let mut output = match run_command("git", &command, Some(&root), 60).await {
        Ok(out) => out,
        Err(error) => return ToolOutcome::fail(error),
    };
    if output.code != 0 && format!("{}{}", output.stdout, output.stderr).contains("already exists") {
        command = vec!["worktree".to_string(), "add".to_string(), path_arg.clone(), branch.clone()];
        output = match run_command("git", &command, Some(&root), 60).await {
            Ok(out) => out,
            Err(error) => return ToolOutcome::fail(error),
        };
    }
    if output.code != 0 {
        let detail = clip(format!("{}{}", output.stdout, output.stderr).trim(), 1200);
        return ToolOutcome::fail(format!("git worktree add failed (exit {}): {detail}", output.code));
    }
    ToolOutcome::ok_data(
        format!("Created worktree '{name}' at {} on branch {branch}", dir.display()),
        json!({ "name": name, "path": dir.to_string_lossy(), "branch": branch }),
    )
}

pub async fn worktree_list(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let root = tctx.workspace();
    let command: Vec<String> = vec!["worktree".into(), "list".into(), "--porcelain".into()];
    let output = match run_command("git", &command, Some(&root), 30).await {
        Ok(out) => out,
        Err(error) => return ToolOutcome::fail(error),
    };
    if output.code != 0 {
        let detail = clip(format!("{}{}", output.stdout, output.stderr).trim(), 800);
        return ToolOutcome::fail(format!("git worktree list failed: {detail}"));
    }
    let _ = args;
    let mut rows: Vec<Value> = Vec::new();
    let mut current = serde_json::Map::new();
    for line in output.stdout.lines().chain(std::iter::once("")) {
        if line.trim().is_empty() {
            if !current.is_empty() {
                rows.push(Value::Object(std::mem::take(&mut current)));
            }
            continue;
        }
        if let Some(rest) = line.strip_prefix("worktree ") {
            current.insert("path".into(), json!(rest.trim()));
        } else if let Some(rest) = line.strip_prefix("branch ") {
            current.insert("branch".into(), json!(rest.trim().trim_start_matches("refs/heads/")));
        } else if let Some(rest) = line.strip_prefix("HEAD ") {
            let short: String = rest.trim().chars().take(8).collect();
            current.insert("head".into(), json!(short));
        } else if line.trim() == "bare" {
            current.insert("bare".into(), json!(true));
        }
    }
    let lines: Vec<String> = rows
        .iter()
        .map(|row| {
            format!(
                "{}  [{}]  {}",
                row["path"].as_str().unwrap_or(""),
                row["branch"].as_str().unwrap_or("(detached)"),
                row["head"].as_str().unwrap_or("")
            )
        })
        .collect();
    let summary = if lines.is_empty() {
        "No git worktrees found (is this folder a git repository?)".to_string()
    } else {
        format!("{} worktree(s):\n{}", lines.len(), lines.join("\n"))
    };
    ToolOutcome::ok_data(summary, json!({ "worktrees": rows }))
}

pub async fn worktree_remove(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let root = tctx.workspace();
    let name = arg_str(args, "name").unwrap_or_default().trim().to_string();
    let path_arg = arg_str(args, "path").unwrap_or_default().trim().to_string();
    let target = if !path_arg.is_empty() {
        resolve_path(&root, &path_arg)
    } else if !name.is_empty() {
        if !valid_worktree_name(&name) {
            return ToolOutcome::fail("name must use letters, digits, '-', '_' or '.'");
        }
        worktrees_dir(&root).join(&name)
    } else {
        return ToolOutcome::fail("name or path is required");
    };
    let force = arg_bool(args, "force", false);
    let mut command: Vec<String> = vec!["worktree".into(), "remove".into()];
    if force {
        command.push("--force".into());
    }
    command.push(target.to_string_lossy().to_string());
    let output = match run_command("git", &command, Some(&root), 60).await {
        Ok(out) => out,
        Err(error) => return ToolOutcome::fail(error),
    };
    if output.code != 0 {
        let detail = clip(format!("{}{}", output.stdout, output.stderr).trim(), 1200);
        return ToolOutcome::fail(format!("git worktree remove failed (exit {}): {detail}", output.code));
    }
    ToolOutcome::ok_data(
        format!("Removed worktree {}", target.display()),
        json!({ "path": target.to_string_lossy(), "force": force }),
    )
}

// ---------------------------------------------------------------------------
// session_rename — rename the current session (OpenCode's session rename)
// ---------------------------------------------------------------------------

pub async fn session_rename(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let title: String = arg_any_str(args, &["title", "name"])
        .unwrap_or_default()
        .trim()
        .chars()
        .take(80)
        .collect();
    if title.is_empty() {
        return ToolOutcome::fail("title is required");
    }
    state.db.update_session_title(&tctx.session_id, &title);
    state.bus.publish(
        "session.renamed",
        json!({ "session_id": tctx.session_id, "title": title }),
        Some(&tctx.session_id),
        Some(&tctx.mission_id),
    );
    ToolOutcome::ok_data(
        format!("Renamed this session to «{title}»"),
        json!({ "session_id": tctx.session_id, "title": title }),
    )
}
