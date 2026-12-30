//! Workspace, git, tests, project analysis, symbols and memory tools.

use super::fs::{arg_bool, arg_str, arg_u64};
use super::shell::run_command;
use super::{clip, resolve_path, AppState, ToolOutcome, TurnCtx};
use serde_json::{json, Value};
use std::path::Path;
use std::sync::Arc;

pub async fn workspace_set(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let raw = arg_str(args, "path").unwrap_or_default();
    if raw.trim().is_empty() {
        return ToolOutcome::fail("path is required");
    }
    let target = resolve_path(&tctx.workspace(), &raw);
    if target.exists() && !target.is_dir() {
        return ToolOutcome::fail(format!("{} exists and is not a directory", target.display()));
    }
    if !target.exists() {
        if let Err(error) = std::fs::create_dir_all(&target) {
            return ToolOutcome::fail(format!("cannot create {}: {error}", target.display()));
        }
    }
    let value = target.to_string_lossy().to_string();
    state.settings.update(|s| {
        s.workspace_dir = value.clone();
        s.persist_local("workspace_dir", &value);
    });
    tctx.set_workspace(target.clone());
    ToolOutcome::ok_data(
        format!("Working folder is now {}", target.display()),
        json!({ "workspace_dir": value }),
    )
}

pub async fn notify(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let title = arg_str(args, "title").unwrap_or_default();
    if title.trim().is_empty() {
        return ToolOutcome::fail("title is required");
    }
    let body = arg_str(args, "body").unwrap_or_default();
    let urgency = arg_str(args, "urgency").unwrap_or_else(|| "normal".into());
    let notification = state
        .db
        .add_notification(&title, &body, &urgency, Some(&tctx.mission_id), Some(&tctx.session_id));
    state.bus.publish(
        "notification",
        json!({ "notification": notification }),
        Some(&tctx.session_id),
        Some(&tctx.mission_id),
    );
    ToolOutcome::ok(format!("Notification raised: {title}"))
}

async fn git_run(repo: &Path, args: &[&str], timeout_s: u64) -> Result<(i32, String, String), String> {
    let mut full: Vec<String> = vec!["-C".into(), repo.to_string_lossy().to_string(), "-c".into(), "core.quotepath=false".into()];
    full.extend(args.iter().map(|s| s.to_string()));
    let result = run_command("git", &full, None, timeout_s).await?;
    Ok((result.code, result.stdout, result.stderr))
}

pub async fn git(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value, action: &str) -> ToolOutcome {
    let raw = arg_str(args, "path").unwrap_or_else(|| ".".into());
    let repo = resolve_path(&tctx.workspace(), &raw);
    if !repo.is_dir() {
        return ToolOutcome::fail(format!("directory not found: {}", repo.display()));
    }
    match action {
        "status" => match git_run(&repo, &["status", "--porcelain=v1", "-b"], 30).await {
            Ok((0, stdout, _)) => {
                let mut branch = String::new();
                let mut lines: Vec<String> = Vec::new();
                for line in stdout.lines() {
                    if let Some(rest) = line.strip_prefix("## ") {
                        branch = rest.to_string();
                    } else if !line.trim().is_empty() {
                        lines.push(line.to_string());
                    }
                }
                let mut out = format!("Branch: {branch}\n");
                if lines.is_empty() {
                    out.push_str("Working tree clean.");
                } else {
                    out.push_str(&format!("{} change(s):\n{}", lines.len(), lines.join("\n")));
                }
                ToolOutcome::ok_data(out, json!({ "branch": branch, "changes": lines }))
            }
            Ok((_, _, stderr)) => ToolOutcome::fail(clip(stderr.trim(), 400)),
            Err(error) => ToolOutcome::fail(error),
        },
        "diff" => {
            let staged = arg_bool(args, "staged", false);
            let mut cmd = vec!["diff", "--stat", "-p"];
            if staged {
                cmd.push("--staged");
            }
            match git_run(&repo, &cmd, 40).await {
                Ok((0, stdout, _)) => {
                    if stdout.trim().is_empty() {
                        ToolOutcome::ok("No changes to show.")
                    } else {
                        ToolOutcome::ok_data(clip(&stdout, 12_000), json!({ "diff": clip(&stdout, 60_000) }))
                    }
                }
                Ok((_, _, stderr)) => ToolOutcome::fail(clip(stderr.trim(), 400)),
                Err(error) => ToolOutcome::fail(error),
            }
        }
        "log" => {
            let limit = arg_u64(args, "limit", 10).clamp(1, 50);
            let n = format!("-n{limit}");
            match git_run(&repo, &["log", &n, "--pretty=format:%h  %ad  %an  %s", "--date=short"], 30).await {
                Ok((0, stdout, _)) => ToolOutcome::ok_data(if stdout.trim().is_empty() { "No commits.".into() } else { stdout.clone() }, json!({ "log": stdout })),
                Ok((_, _, stderr)) => ToolOutcome::fail(clip(stderr.trim(), 400)),
                Err(error) => ToolOutcome::fail(error),
            }
        }
        "commit" => {
            let message = arg_str(args, "message").unwrap_or_default();
            if message.trim().is_empty() {
                return ToolOutcome::fail("message is required");
            }
            let files: Vec<String> = args
                .get("files")
                .and_then(|v| v.as_array())
                .map(|arr| arr.iter().filter_map(|x| x.as_str().map(String::from)).collect())
                .unwrap_or_default();
            if files.is_empty() {
                let _ = git_run(&repo, &["add", "-A"], 40).await;
            } else {
                let mut add_args: Vec<String> = vec!["add".into(), "--".into()];
                add_args.extend(files);
                let refs: Vec<&str> = add_args.iter().map(|s| s.as_str()).collect();
                let _ = git_run(&repo, &refs, 40).await;
            }
            match git_run(&repo, &["commit", "-m", &message], 60).await {
                Ok((0, stdout, stderr)) => ToolOutcome::ok_data(clip(&format!("{stdout}{stderr}").trim(), 2000), json!({ "output": stdout })),
                Ok((_, stdout, stderr)) => ToolOutcome::fail(clip(&format!("{stdout}{stderr}").trim(), 600)),
                Err(error) => ToolOutcome::fail(error),
            }
        }
        "branch" => {
            let name = arg_str(args, "name").unwrap_or_default();
            let create = arg_bool(args, "create", false);
            if name.trim().is_empty() {
                match git_run(&repo, &["branch", "--format=%(HEAD) %(refname:short)"], 30).await {
                    Ok((0, stdout, _)) => {
                        let current = stdout.lines().find(|l| l.starts_with('*')).map(|l| l.trim_start_matches("* ").to_string()).unwrap_or_default();
                        ToolOutcome::ok_data(format!("Current branch: {current}\n{}", stdout), json!({ "branches": stdout }))
                    }
                    Ok((_, _, stderr)) => ToolOutcome::fail(clip(stderr.trim(), 400)),
                    Err(error) => ToolOutcome::fail(error),
                }
            } else {
                let cmd: Vec<&str> = if create { vec!["checkout", "-b", name.as_str()] } else { vec!["checkout", name.as_str()] };
                match git_run(&repo, &cmd, 30).await {
                    Ok((0, stdout, stderr)) => ToolOutcome::ok_data(clip(&format!("{stdout}{stderr}").trim(), 1000), json!({ "branch": name })),
                    Ok((_, stdout, stderr)) => ToolOutcome::fail(clip(&format!("{stdout}{stderr}").trim(), 600)),
                    Err(error) => ToolOutcome::fail(error),
                }
            }
        }
        _ => ToolOutcome::fail("unknown git action"),
    }
}

pub async fn run_tests(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let raw = arg_str(args, "path").unwrap_or_else(|| ".".into());
    let root = resolve_path(&tctx.workspace(), &raw);
    if !root.is_dir() {
        return ToolOutcome::fail(format!("directory not found: {}", root.display()));
    }
    let timeout_s = arg_u64(args, "timeout_s", 300).clamp(5, 1800);
    let extra = arg_str(args, "args").unwrap_or_default();
    let (program, base_args): (String, Vec<String>) = match arg_str(args, "command").filter(|c| !c.trim().is_empty()) {
        Some(custom) => {
            if cfg!(windows) {
                ("powershell".into(), vec!["-NoProfile".into(), "-Command".into(), custom])
            } else {
                ("sh".into(), vec!["-c".into(), custom])
            }
        }
        None => {
            if root.join("Cargo.toml").is_file() {
                ("cargo".into(), vec!["test".into()])
            } else if root.join("package.json").is_file() {
                ("npm".into(), vec!["test".into()])
            } else if root.join("go.mod").is_file() {
                ("go".into(), vec!["test".into(), "./...".into()])
            } else if root.join("pyproject.toml").is_file() || root.join("pytest.ini").is_file() || root.join("tests").is_dir() {
                let venv_python = if cfg!(windows) {
                    root.join(".venv").join("Scripts").join("python.exe")
                } else {
                    root.join(".venv").join("bin").join("python")
                };
                let python = if venv_python.is_file() {
                    venv_python.to_string_lossy().to_string()
                } else if cfg!(windows) {
                    "python".to_string()
                } else {
                    "python3".to_string()
                };
                (python, vec!["-m".into(), "pytest".into(), "-q".into()])
            } else if root.join("Makefile").is_file() {
                ("make".into(), vec!["test".into()])
            } else {
                return ToolOutcome::fail(format!(
                    "could not detect a test suite in {} — pass `command` explicitly",
                    root.display()
                ));
            }
        }
    };
    let mut final_args = base_args.clone();
    if !extra.trim().is_empty() {
        for piece in extra.split_whitespace() {
            final_args.push(piece.to_string());
        }
    }
    match run_command(&program, &final_args, Some(&root), timeout_s).await {
        Ok(result) => {
            let combined = format!("{}\n{}", result.stdout, result.stderr);
            let tail: String = {
                let chars: Vec<char> = combined.chars().collect();
                let start = chars.len().saturating_sub(4000);
                chars[start..].iter().collect()
            };
            let summary_line = combined
                .lines()
                .rev()
                .find(|l| {
                    let lower = l.to_lowercase();
                    lower.contains("passed") || lower.contains("failed") || lower.contains("test result") || lower.contains("tests")
                })
                .unwrap_or("")
                .trim()
                .to_string();
            let header = format!(
                "{} {} → exit code {}{}\n{}",
                program,
                final_args.join(" "),
                result.code,
                if result.timed_out { " (timed out)" } else { "" },
                summary_line
            );
            let outcome = ToolOutcome::ok_data(format!("{header}\n\n{tail}"), json!({
                "command": format!("{program} {}", final_args.join(" ")),
                "code": result.code,
                "timed_out": result.timed_out,
                "summary": summary_line,
            }));
            if result.code == 0 {
                outcome
            } else {
                let mut failed = outcome;
                failed.ok = false;
                failed.error = Some(format!("tests failed (exit code {})", result.code));
                failed
            }
        }
        Err(error) => ToolOutcome::fail(error),
    }
}

pub async fn project_detect(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let raw = arg_str(args, "path").unwrap_or_else(|| ".".into());
    let root = resolve_path(&tctx.workspace(), &raw);
    if !root.is_dir() {
        return ToolOutcome::fail(format!("directory not found: {}", root.display()));
    }
    let mut manifests: Vec<String> = Vec::new();
    for name in [
        "package.json", "pyproject.toml", "requirements.txt", "setup.py", "Cargo.toml", "go.mod", "pom.xml",
        "build.gradle", "Makefile", "Dockerfile", "docker-compose.yml", "composer.json", "Gemfile", "*.csproj", "*.sln",
        "vite.config.ts", "next.config.js", "tsconfig.json", "README.md", ".git",
    ] {
        if name.contains('*') {
            let ext = name.trim_start_matches('*');
            if let Ok(read) = std::fs::read_dir(&root) {
                for entry in read.flatten() {
                    let path = entry.path();
                    if path.extension().map(|e| format!(".{}", e.to_string_lossy())).as_deref() == Some(ext) {
                        manifests.push(entry.file_name().to_string_lossy().to_string());
                    }
                }
            }
        } else if root.join(name).exists() {
            manifests.push(name.to_string());
        }
    }
    let mut stack: Vec<&str> = Vec::new();
    if manifests.iter().any(|m| m == "package.json") {
        stack.push("node");
    }
    if manifests.iter().any(|m| m == "pyproject.toml" || m == "requirements.txt" || m == "setup.py") {
        stack.push("python");
    }
    if manifests.iter().any(|m| m == "Cargo.toml") {
        stack.push("rust");
    }
    if manifests.iter().any(|m| m == "go.mod") {
        stack.push("go");
    }
    if manifests.iter().any(|m| m.ends_with(".csproj") || m.ends_with(".sln")) {
        stack.push("dotnet");
    }
    if manifests.iter().any(|m| m == "Dockerfile" || m == "docker-compose.yml") {
        stack.push("docker");
    }
    let mut counts: std::collections::HashMap<String, usize> = std::collections::HashMap::new();
    let mut total = 0usize;
    fn walk(dir: &Path, depth: usize, total: &mut usize, counts: &mut std::collections::HashMap<String, usize>) {
        if depth > 4 || *total > 4000 {
            return;
        }
        let Ok(read) = std::fs::read_dir(dir) else { return };
        for entry in read.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if name == "node_modules" || name == ".git" || name == "target" || name == ".venv" || name == "__pycache__" || name == "dist" {
                continue;
            }
            let path = entry.path();
            if path.is_dir() {
                walk(&path, depth + 1, total, counts);
            } else {
                *total += 1;
                let ext = path.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_else(|| "(none)".into());
                *counts.entry(ext).or_insert(0) += 1;
            }
        }
    }
    walk(&root, 0, &mut total, &mut counts);
    let mut top: Vec<(String, usize)> = counts.into_iter().collect();
    top.sort_by(|a, b| b.1.cmp(&a.1));
    top.truncate(8);
    let git_branch = git_run(&root, &["rev-parse", "--abbrev-ref", "HEAD"], 15)
        .await
        .ok()
        .filter(|(code, _, _)| *code == 0)
        .map(|(_, out, _)| out.trim().to_string())
        .unwrap_or_default();
    let mut report = format!("Path: {}\nStack: {}\nManifests: {}\nFiles: {}\nTop extensions: {}\n",
        root.display(),
        if stack.is_empty() { "unknown".to_string() } else { stack.join(", ") },
        if manifests.is_empty() { "(none)".to_string() } else { manifests.join(", ") },
        total,
        top.iter().map(|(e, c)| format!("{e}={c}")).collect::<Vec<_>>().join(" ")
    );
    if !git_branch.is_empty() {
        report.push_str(&format!("Git branch: {git_branch}\n"));
    }
    if manifests.iter().any(|m| m == "package.json") {
        if let Ok(text) = std::fs::read_to_string(root.join("package.json")) {
            if let Ok(parsed) = serde_json::from_str::<Value>(&text) {
                if let Some(name) = parsed.get("name").and_then(|v| v.as_str()) {
                    report.push_str(&format!("Package: {name}\n"));
                }
                if let Some(scripts) = parsed.get("scripts").and_then(|v| v.as_object()) {
                    let list: Vec<String> = scripts.keys().cloned().collect();
                    report.push_str(&format!("Scripts: {}\n", list.join(", ")));
                }
            }
        }
    }
    ToolOutcome::ok_data(
        report,
        json!({ "path": root.to_string_lossy(), "stack": stack, "manifests": manifests, "files": total, "git_branch": git_branch }),
    )
}

pub async fn code_read_symbols(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let raw = arg_str(args, "path").unwrap_or_default();
    if raw.trim().is_empty() {
        return ToolOutcome::fail("path is required");
    }
    let target = resolve_path(&tctx.workspace(), &raw);
    let Ok(text) = std::fs::read_to_string(&target) else {
        return ToolOutcome::fail(format!("cannot read {} as text", target.display()));
    };
    let mut symbols: Vec<Value> = Vec::new();
    for (index, line) in text.lines().enumerate() {
        let trimmed = line.trim_start();
        if trimmed.len() > 200 || trimmed.starts_with("//") || trimmed.starts_with('#') && !trimmed.starts_with("#define") {
            continue;
        }
        let indent = line.len() - trimmed.len();
        let kind_name: Option<(&str, String)> = if let Some(rest) = trimmed.strip_prefix("async def ") {
            Some(("def", rest.split('(').next().unwrap_or("").trim().to_string()))
        } else if let Some(rest) = trimmed.strip_prefix("def ") {
            Some(("def", rest.split('(').next().unwrap_or("").trim().to_string()))
        } else if let Some(rest) = trimmed.strip_prefix("class ") {
            Some(("class", rest.split(['(', ':']).next().unwrap_or("").trim().to_string()))
        } else if let Some(rest) = trimmed.strip_prefix("pub fn ").or_else(|| trimmed.strip_prefix("pub async fn ")) {
            Some(("fn", rest.split('(').next().unwrap_or("").trim().to_string()))
        } else if let Some(rest) = trimmed.strip_prefix("fn ").or_else(|| trimmed.strip_prefix("async fn ")) {
            Some(("fn", rest.split('(').next().unwrap_or("").trim().to_string()))
        } else if let Some(rest) = trimmed.strip_prefix("pub struct ").or_else(|| trimmed.strip_prefix("struct ")) {
            Some(("struct", rest.split([' ', '{', '<']).next().unwrap_or("").trim().to_string()))
        } else if let Some(rest) = trimmed.strip_prefix("pub enum ").or_else(|| trimmed.strip_prefix("enum ")) {
            Some(("enum", rest.split([' ', '{', '<']).next().unwrap_or("").trim().to_string()))
        } else if let Some(rest) = trimmed.strip_prefix("func ") {
            Some(("func", rest.split('(').next().unwrap_or("").trim().to_string()))
        } else if let Some(rest) = trimmed.strip_prefix("function ") {
            Some(("function", rest.split('(').next().unwrap_or("").trim().to_string()))
        } else if let Some(rest) = trimmed.strip_prefix("export async function ").or_else(|| trimmed.strip_prefix("export function ")) {
            Some(("function", rest.split('(').next().unwrap_or("").trim().to_string()))
        } else if let Some(rest) = trimmed.strip_prefix("export interface ").or_else(|| trimmed.strip_prefix("interface ")) {
            Some(("interface", rest.split([' ', '{']).next().unwrap_or("").trim().to_string()))
        } else if let Some(rest) = trimmed.strip_prefix("export class ").or_else(|| trimmed.strip_prefix("export default class ")) {
            Some(("class", rest.split([' ', '{']).next().unwrap_or("").trim().to_string()))
        } else {
            None
        };
        if let Some((kind, name)) = kind_name {
            if name.is_empty() || name.len() > 80 {
                continue;
            }
            symbols.push(json!({ "line": index + 1, "kind": kind, "name": name, "indent": indent }));
            if symbols.len() >= 300 {
                break;
            }
        }
    }
    let lines: Vec<String> = symbols
        .iter()
        .map(|s| format!("{:>5}: {} {}", s["line"].as_u64().unwrap_or(0), s["kind"].as_str().unwrap_or(""), s["name"].as_str().unwrap_or("")))
        .collect();
    let out = if lines.is_empty() {
        format!("No symbols found in {}", target.display())
    } else {
        format!("{} symbols in {}:\n{}", lines.len(), target.display(), lines.join("\n"))
    };
    ToolOutcome::ok_data(out, json!({ "path": target.to_string_lossy(), "symbols": symbols }))
}

pub async fn memory_remember(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let content = arg_str(args, "content").unwrap_or_default();
    if content.trim().is_empty() {
        return ToolOutcome::fail("content is required");
    }
    let kind = arg_str(args, "kind").unwrap_or_else(|| "fact".into());
    let title = arg_str(args, "title").unwrap_or_else(|| clip(content.lines().next().unwrap_or(""), 80));
    let tags: Vec<String> = args
        .get("tags")
        .and_then(|v| v.as_array())
        .map(|arr| arr.iter().filter_map(|x| x.as_str().map(String::from)).collect())
        .unwrap_or_default();
    let salience = arg_u64(args, "salience", 5).clamp(1, 10) as f64 / 10.0;
    let id = state.db.add_note(&content, &kind, &title, &tags, salience, Some(&tctx.mission_id));
    ToolOutcome::ok_data(format!("Stored memory {id}: {title}"), json!({ "id": id }))
}

pub async fn memory_recall(state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let query = arg_str(args, "query").unwrap_or_default();
    if query.trim().is_empty() {
        return ToolOutcome::fail("query is required");
    }
    let k = arg_u64(args, "k", 6).clamp(1, 25) as usize;
    let hits = state.db.search_notes(&query, k, None);
    if hits.is_empty() {
        return ToolOutcome::ok_data(format!("No memories matched '{query}'."), json!({ "notes": [] }));
    }
    let lines: Vec<String> = hits
        .iter()
        .map(|note| {
            format!(
                "- [{}] {} (salience {:.1}): {}",
                note["id"].as_str().unwrap_or(""),
                note["title"].as_str().unwrap_or(""),
                note["salience"].as_f64().unwrap_or(0.5),
                clip(note["content"].as_str().unwrap_or(""), 400)
            )
        })
        .collect();
    ToolOutcome::ok_data(format!("{} memory match(es):\n{}", lines.len(), lines.join("\n")), json!({ "notes": hits }))
}

pub async fn memory_forget(state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let ids: Vec<String> = args
        .get("note_ids")
        .and_then(|v| v.as_array())
        .map(|arr| arr.iter().filter_map(|x| x.as_str().map(String::from)).collect())
        .unwrap_or_default();
    if ids.is_empty() {
        return ToolOutcome::fail("note_ids is required");
    }
    let removed = state.db.delete_notes(&ids);
    ToolOutcome::ok_data(format!("Removed {removed} memory item(s)."), json!({ "removed": removed }))
}
