//! Tool registry: definitions (name, description, JSON schema, risk) and dispatch.

pub mod browser;
pub mod computer;
pub mod fs;
pub mod misc;
pub mod opencode;
pub mod shell;
pub mod vision;
pub mod web;

use crate::approvals::ApprovalBroker;
use crate::questions::QuestionBroker;
use crate::bus::{now, EventBus};
use crate::config::AppSettings;
use crate::db::Store;
use crate::llm::LlmClient;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::AtomicBool;
use std::sync::{Arc, Mutex};

pub struct TurnHandle {
    pub mission_id: String,
    pub session_id: String,
    pub cancel: Arc<AtomicBool>,
    pub started_at: f64,
}

pub struct AppState {
    pub settings: Arc<AppSettings>,
    pub db: Arc<Store>,
    pub bus: Arc<EventBus>,
    pub llm: Arc<LlmClient>,
    pub approvals: Arc<ApprovalBroker>,
    pub questions: Arc<QuestionBroker>,
    pub todos: Mutex<HashMap<String, Vec<Value>>>,
    pub browser: Arc<browser::BrowserSession>,
    pub http: reqwest::Client,
    pub voice: Arc<crate::voice::VoiceEngine>,
    pub turns: tokio::sync::Mutex<HashMap<String, TurnHandle>>,
    pub cancel_by_mission: tokio::sync::Mutex<HashMap<String, Arc<AtomicBool>>>,
    pub started_at: f64,
}

pub struct TurnCtx {
    pub session_id: String,
    pub mission_id: String,
    workspace: std::sync::RwLock<PathBuf>,
    pub cancel: Arc<AtomicBool>,
    pub artifacts: Mutex<Vec<Value>>,
    pub depth: u32,
}

impl TurnCtx {
    pub fn new(session_id: &str, mission_id: &str, workspace: PathBuf, cancel: Arc<AtomicBool>) -> Self {
        Self::with_depth(session_id, mission_id, workspace, cancel, 0)
    }

    pub fn with_depth(
        session_id: &str,
        mission_id: &str,
        workspace: PathBuf,
        cancel: Arc<AtomicBool>,
        depth: u32,
    ) -> Self {
        Self {
            session_id: session_id.to_string(),
            mission_id: mission_id.to_string(),
            workspace: std::sync::RwLock::new(workspace),
            cancel,
            artifacts: Mutex::new(Vec::new()),
            depth,
        }
    }

    pub fn workspace(&self) -> PathBuf {
        self.workspace.read().unwrap().clone()
    }

    pub fn set_workspace(&self, path: PathBuf) {
        *self.workspace.write().unwrap() = path;
    }
}

#[derive(Clone, Debug)]
pub struct ToolDef {
    pub name: &'static str,
    pub summary: &'static str,
    pub description: &'static str,
    pub risk: &'static str,
    pub tags: &'static [&'static str],
    pub parameters: Value,
}

#[derive(Clone, Debug)]
pub struct ToolOutcome {
    pub ok: bool,
    pub output: String,
    pub error: Option<String>,
    pub data: Value,
    pub artifacts: Vec<Value>,
    pub duration_ms: f64,
}

impl ToolOutcome {
    pub fn ok(output: impl Into<String>) -> Self {
        Self {
            ok: true,
            output: output.into(),
            error: None,
            data: json!({}),
            artifacts: Vec::new(),
            duration_ms: 0.0,
        }
    }
    pub fn ok_data(output: impl Into<String>, data: Value) -> Self {
        Self {
            ok: true,
            output: output.into(),
            error: None,
            data,
            artifacts: Vec::new(),
            duration_ms: 0.0,
        }
    }
    pub fn fail(error: impl Into<String>) -> Self {
        Self {
            ok: false,
            output: String::new(),
            error: Some(error.into()),
            data: json!({}),
            artifacts: Vec::new(),
            duration_ms: 0.0,
        }
    }
    pub fn with_artifacts(mut self, artifacts: Vec<Value>) -> Self {
        self.artifacts = artifacts;
        self
    }
    pub fn with_data(mut self, data: Value) -> Self {
        self.data = data;
        self
    }
}

pub fn clip(text: &str, limit: usize) -> String {
    if text.chars().count() <= limit {
        return text.to_string();
    }
    let clipped: String = text.chars().take(limit).collect();
    format!("{clipped}…[truncated]")
}

pub fn risk_rank(risk: &str) -> u8 {
    match risk {
        "critical" => 3,
        "high" => 2,
        "medium" => 1,
        _ => 0,
    }
}

pub fn expand_home(raw: &str) -> PathBuf {
    let trimmed = raw.trim().trim_matches('"');
    if trimmed == "~" || trimmed.starts_with("~/") || trimmed.starts_with("~\\") {
        if let Ok(home) = std::env::var("USERPROFILE").or_else(|_| std::env::var("HOME")) {
            let rest = trimmed.trim_start_matches('~').trim_start_matches(['/', '\\']);
            return PathBuf::from(home).join(rest);
        }
    }
    PathBuf::from(trimmed)
}

fn normalize(path: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for component in path.components() {
        match component {
            Component::CurDir => {}
            Component::ParentDir => {
                if !out.pop() {
                    out.push("..");
                }
            }
            other => out.push(other.as_os_str()),
        }
    }
    out
}

/// Resolve a user/model supplied path against the turn's working folder.
pub fn resolve_path(workspace: &Path, raw: &str) -> PathBuf {
    if raw.trim().is_empty() {
        return workspace.to_path_buf();
    }
    let path = expand_home(raw);
    if path.is_absolute() {
        normalize(&path)
    } else {
        normalize(&workspace.join(path))
    }
}

pub fn register_artifact(
    state: &AppState,
    tctx: &TurnCtx,
    kind: &str,
    path: Option<&str>,
    label: &str,
    meta: Value,
) -> Value {
    let record = state
        .db
        .add_artifact(kind, path, label, Some(&tctx.mission_id), &meta);
    let dict = json!({
        "id": record.id,
        "kind": record.kind,
        "label": record.label,
        "path": record.path,
        "mission_id": record.mission_id,
        "created_at": record.created_at,
        "meta": record.meta,
    });
    if let Ok(mut list) = tctx.artifacts.lock() {
        list.push(dict.clone());
    }
    state.bus.publish("artifact", dict.clone(), Some(&tctx.session_id), Some(&tctx.mission_id));
    dict
}

pub fn definitions() -> Vec<ToolDef> {
    let mut defs = Vec::new();

    // ---------------- filesystem ----------------
    defs.push(ToolDef {
        name: "fs_list",
        summary: "List a directory",
        description: "List files and folders under a path. Use `pattern` (glob) and `recursive` to narrow. Returns names, sizes and modification times. Relative paths resolve against the working folder.",
        risk: "low",
        tags: &["files"],
        parameters: json!({
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory to list. Defaults to the working folder."},
                "pattern": {"type": "string", "description": "Glob pattern, e.g. '*.pdf'. Defaults to '*'."},
                "recursive": {"type": "boolean", "description": "Recurse into subdirectories."},
                "include_hidden": {"type": "boolean", "description": "Include dot-files and hidden entries."},
                "limit": {"type": "integer", "description": "Maximum entries to return.", "minimum": 1, "maximum": 2000}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "fs_read",
        summary: "Read a text file",
        description: "Read a UTF-8 text file. Use `offset`/`limit` for large files. Binary files are refused.",
        risk: "low",
        tags: &["files"],
        parameters: json!({
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File to read."},
                "offset": {"type": "integer", "description": "Byte offset to start from.", "minimum": 0},
                "limit": {"type": "integer", "description": "Maximum bytes to read.", "minimum": 1, "maximum": 2097152}
            },
            "required": ["path"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "fs_write",
        summary: "Create or modify a file",
        description: "Write text to a file. `mode='overwrite'` replaces the file, `mode='append'` adds to the end. Creates parent directories when `create_dirs` is true. For UTF-8 text (Persian, JSON, code) this is the reliable way to write files.",
        risk: "medium",
        tags: &["files"],
        parameters: json!({
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File to write."},
                "content": {"type": "string", "description": "Text content."},
                "mode": {"type": "string", "description": "Write mode.", "enum": ["overwrite", "append"], "default": "overwrite"},
                "create_dirs": {"type": "boolean", "description": "Create missing parent directories.", "default": true}
            },
            "required": ["path", "content"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "fs_mkdir",
        summary: "Create a directory",
        description: "Create a directory (and parents when needed).",
        risk: "medium",
        tags: &["files"],
        parameters: json!({
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory to create."},
                "parents": {"type": "boolean", "description": "Create parents.", "default": true}
            },
            "required": ["path"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "fs_move",
        summary: "Move or rename a file",
        description: "Move or rename a file or directory. Refuses to overwrite an existing destination unless `overwrite` is true.",
        risk: "medium",
        tags: &["files"],
        parameters: json!({
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "Existing path."},
                "destination": {"type": "string", "description": "New path."},
                "overwrite": {"type": "boolean", "description": "Replace the destination if it exists.", "default": false}
            },
            "required": ["source", "destination"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "fs_delete",
        summary: "Delete files or directories",
        description: "Permanently delete files or directories (high risk, irreversible). Prefer moving items to a 'trash' folder when the user has not explicitly asked for deletion.",
        risk: "high",
        tags: &["files"],
        parameters: json!({
            "type": "object",
            "properties": {
                "paths": {"type": "array", "description": "Files or directories to delete.", "items": {"type": "string"}, "maxItems": 200},
                "recursive": {"type": "boolean", "description": "Delete directories and their contents.", "default": false},
                "confirm": {"type": "boolean", "description": "Must be true; a second explicit acknowledgement that data will be lost.", "default": false}
            },
            "required": ["paths", "confirm"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "fs_search",
        summary: "Search files by name or content",
        description: "Search a directory tree. `mode='name'` matches glob patterns; `mode='content'` searches text inside files. Skips binaries and huge files.",
        risk: "low",
        tags: &["files"],
        parameters: json!({
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Text or glob to look for."},
                "path": {"type": "string", "description": "Directory to search. Defaults to the working folder."},
                "mode": {"type": "string", "description": "Search mode.", "enum": ["name", "content"], "default": "content"},
                "extensions": {"type": "array", "description": "Only consider these extensions, e.g. ['.py'].", "items": {"type": "string"}},
                "max_results": {"type": "integer", "description": "Maximum matches.", "minimum": 1, "maximum": 500}
            },
            "required": ["query"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "code_apply_patch",
        summary: "Edit a file by exact-anchor replacement",
        description: "Replace an exact block of text in a file. The anchor must appear exactly once, otherwise nothing is written. Use `content` to replace the entire file instead.",
        risk: "medium",
        tags: &["files", "code"],
        parameters: json!({
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File to edit."},
                "find": {"type": "string", "description": "Exact existing text to replace (must be unique)."},
                "replace": {"type": "string", "description": "Text to put in its place."},
                "content": {"type": "string", "description": "Full replacement content for the whole file."},
                "create_if_missing": {"type": "boolean", "description": "Create the file when it does not exist.", "default": false}
            },
            "required": ["path"],
            "additionalProperties": false
        }),
    });

    // ---------------- shell & system ----------------
    defs.push(ToolDef {
        name: "shell_run",
        summary: "Run a shell command",
        description: "Execute a shell command and return its stdout/stderr. On Windows this is PowerShell 5.1 — use PowerShell syntax (Start-Process, Get-ChildItem, $env:VAR), not cmd.exe built-ins like start/dir; on Linux and macOS it is bash (falling back to sh). Use this for system tasks and file operations the filesystem tools do not cover. Output is UTF-8 decoded.",
        risk: "high",
        tags: &["shell"],
        parameters: json!({
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The shell command to run (PowerShell on Windows, bash on Linux/macOS)."},
                "cwd": {"type": "string", "description": "Working directory. Defaults to the working folder."},
                "timeout_s": {"type": "integer", "description": "Timeout in seconds.", "minimum": 1, "maximum": 600, "default": 120},
                "fail_on_error": {"type": "boolean", "description": "Treat non-terminating errors as failures (ErrorActionPreference=Stop).", "default": true}
            },
            "required": ["command"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "shell_run_cmd",
        summary: "Run a cmd.exe / sh command",
        description: "On Windows: execute a legacy cmd.exe command. On Linux/macOS: execute a POSIX sh command. Prefer shell_run unless you need this syntax.",
        risk: "high",
        tags: &["shell"],
        parameters: json!({
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The command to run (cmd.exe on Windows, sh on Linux/macOS)."},
                "cwd": {"type": "string", "description": "Working directory."},
                "timeout_s": {"type": "integer", "description": "Timeout in seconds.", "minimum": 1, "maximum": 600, "default": 120}
            },
            "required": ["command"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "process_list",
        summary: "List running processes",
        description: "List processes with pid, name, memory and start time. Optionally filter by name.",
        risk: "low",
        tags: &["system"],
        parameters: json!({
            "type": "object",
            "properties": {
                "filter": {"type": "string", "description": "Substring match on the process name."},
                "limit": {"type": "integer", "description": "Maximum rows.", "minimum": 1, "maximum": 200, "default": 40},
                "sort": {"type": "string", "description": "Sort order.", "enum": ["memory", "cpu", "name"], "default": "memory"}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "process_kill",
        summary: "Terminate a process",
        description: "Terminate a process by pid or exact name. High risk: unsaved work in that process is lost.",
        risk: "high",
        tags: &["system"],
        parameters: json!({
            "type": "object",
            "properties": {
                "pid": {"type": "integer", "description": "Process id to terminate.", "minimum": 1},
                "name": {"type": "string", "description": "Exact process name, e.g. 'notepad.exe'."},
                "force": {"type": "boolean", "description": "Force termination.", "default": false}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "app_launch",
        summary: "Launch an application, file or URL",
        description: "Start an executable, open a document (HTML, PDF, image…) or a folder with its default application, or open a URL in the default browser. Works for local .html files — use this instead of shell commands to open a file or website (start on Windows, open on macOS, xdg-open on Linux).",
        risk: "medium",
        tags: &["system"],
        parameters: json!({
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Executable path, document path, or http(s) URL."},
                "args": {"type": "string", "description": "Command-line arguments for an executable."},
                "cwd": {"type": "string", "description": "Working directory."}
            },
            "required": ["target"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "system_info",
        summary: "Report OS, CPU, memory, disks and battery",
        description: "Return a factual snapshot of the machine: OS, CPU, memory, disk usage, uptime (and battery/displays on Windows). Use this before making assumptions about the environment.",
        risk: "low",
        tags: &["system"],
        parameters: json!({
            "type": "object",
            "properties": {
                "section": {"type": "string", "description": "Optional section to report.", "enum": ["all", "os", "cpu", "memory", "disks", "battery", "network"], "default": "all"}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "workspace_set",
        summary: "Confirm and switch the working folder",
        description: "Ask the user to confirm the folder the agent should work in, then switch to it. The approval card shows the exact folder, so the user is the one who confirms it. Use it when the user names a project folder or asks you to work somewhere specific.",
        risk: "high",
        tags: &["system"],
        parameters: json!({
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Folder to work in (absolute, or relative to the current folder)."},
                "reason": {"type": "string", "description": "Why this folder should become the working folder."}
            },
            "required": ["path"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "clipboard_get",
        summary: "Read the clipboard",
        description: "Return the current clipboard text (truncated). Uses wl-paste, xclip or xsel on Linux and pbpaste on macOS.",
        risk: "high",
        tags: &["system"],
        parameters: json!({"type": "object", "properties": {}, "additionalProperties": false}),
    });
    defs.push(ToolDef {
        name: "clipboard_set",
        summary: "Write to the clipboard",
        description: "Replace the clipboard contents with the given text. Uses wl-copy, xclip or xsel on Linux and pbcopy on macOS.",
        risk: "medium",
        tags: &["system"],
        parameters: json!({
            "type": "object",
            "properties": {"text": {"type": "string", "description": "Text to place on the clipboard."}},
            "required": ["text"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "notify",
        summary: "Send the user a notification",
        description: "Raise a notification in the app. Use it for something worth surfacing now: a blocked task, a finished long job, a deadline. Never spam.",
        risk: "low",
        tags: &["system"],
        parameters: json!({
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short headline."},
                "body": {"type": "string", "description": "One or two sentences of detail."},
                "urgency": {"type": "string", "description": "How important.", "enum": ["low", "normal", "high"], "default": "normal"}
            },
            "required": ["title"],
            "additionalProperties": false
        }),
    });

    // ---------------- web ----------------
    defs.push(ToolDef {
        name: "web_fetch",
        summary: "Fetch a URL and return readable text",
        description: "Download an http(s) URL and return its main text with scripts and markup stripped. Use for documentation, changelogs and articles. JSON responses are returned as-is.",
        risk: "medium",
        tags: &["web"],
        parameters: json!({
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Absolute http or https URL."},
                "max_chars": {"type": "integer", "description": "Maximum characters of text to return.", "minimum": 400, "maximum": 60000, "default": 12000},
                "format": {"type": "string", "description": "Output format.", "enum": ["text", "html", "raw"], "default": "text"}
            },
            "required": ["url"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "web_search",
        summary: "Search the web",
        description: "Search the web and return titles, URLs and snippets. Backed by DuckDuckGo's HTML endpoint.",
        risk: "medium",
        tags: &["web"],
        parameters: json!({
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search terms."},
                "max_results": {"type": "integer", "description": "Number of results.", "minimum": 1, "maximum": 25, "default": 8}
            },
            "required": ["query"],
            "additionalProperties": false
        }),
    });

    // ---------------- browser ----------------
    defs.push(ToolDef {
        name: "browser_open",
        summary: "Open a URL in the controlled browser",
        description: "Navigate the automation browser (Edge/Chrome) to a URL and return the page title, visible text, links, inputs and buttons. Use the returned structure to decide what to click.",
        risk: "medium",
        tags: &["browser"],
        parameters: json!({
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Absolute URL or a domain to open over https."},
                "wait": {"type": "string", "description": "When to consider navigation done.", "enum": ["load", "domcontentloaded", "networkidle"], "default": "load"}
            },
            "required": ["url"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "browser_read",
        summary: "Read the current page",
        description: "Return the title, text, links, inputs and buttons of the page currently loaded.",
        risk: "low",
        tags: &["browser"],
        parameters: json!({"type": "object", "properties": {}, "additionalProperties": false}),
    });
    defs.push(ToolDef {
        name: "browser_click",
        summary: "Click something on the page",
        description: "Click by CSS selector, by visible text, or by role + accessible name. Prefer text or role+name when you know what the control says.",
        risk: "medium",
        tags: &["browser"],
        parameters: json!({
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "CSS selector to click."},
                "text": {"type": "string", "description": "Visible text of the element to click."},
                "role": {"type": "string", "description": "ARIA role or tag, e.g. 'button', 'link'."},
                "name": {"type": "string", "description": "Accessible name when using role."}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "browser_type",
        summary: "Type into a field",
        description: "Fill an input or textarea, optionally pressing Enter to submit.",
        risk: "medium",
        tags: &["browser"],
        parameters: json!({
            "type": "object",
            "properties": {
                "value": {"type": "string", "description": "Text to enter."},
                "selector": {"type": "string", "description": "CSS selector of the field."},
                "label": {"type": "string", "description": "Accessible label or placeholder of the field."},
                "submit": {"type": "boolean", "description": "Press Enter after typing.", "default": false}
            },
            "required": ["value"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "browser_screenshot",
        summary: "Screenshot the page",
        description: "Capture the current page to a PNG artifact and return its path. Use send_image to show it to the user.",
        risk: "low",
        tags: &["browser", "vision"],
        parameters: json!({
            "type": "object",
            "properties": {
                "full_page": {"type": "boolean", "description": "Capture the whole page.", "default": true}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "browser_eval",
        summary: "Run JavaScript in the page",
        description: "Evaluate JavaScript in the page context and return the result. High risk: this can read and change anything the page can. Avoid unless no better tool fits.",
        risk: "high",
        tags: &["browser"],
        parameters: json!({
            "type": "object",
            "properties": {"script": {"type": "string", "description": "JavaScript expression to evaluate."}},
            "required": ["script"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "browser_wait",
        summary: "Wait for content",
        description: "Wait for a selector or some visible text to appear on the page.",
        risk: "low",
        tags: &["browser"],
        parameters: json!({
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "CSS selector to wait for."},
                "text": {"type": "string", "description": "Visible text to wait for."},
                "timeout_ms": {"type": "integer", "description": "Timeout in milliseconds.", "minimum": 500, "maximum": 60000, "default": 15000}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "browser_close",
        summary: "Close the controlled browser",
        description: "Shut down the automation browser and release its resources.",
        risk: "low",
        tags: &["browser"],
        parameters: json!({"type": "object", "properties": {}, "additionalProperties": false}),
    });

    // ---------------- vision ----------------
    defs.push(ToolDef {
        name: "screen_capture",
        summary: "Take a screenshot",
        description: "Capture the screen (or a region on Windows) to a PNG file and return its path. Windows uses PowerShell, macOS uses screencapture, Linux uses gnome-screenshot, scrot, grim or ImageMagick import.",
        risk: "low",
        tags: &["vision"],
        parameters: json!({
            "type": "object",
            "properties": {
                "monitor": {"type": "integer", "description": "Monitor index (0 = all displays, 1 = primary).", "minimum": 0, "maximum": 8, "default": 1},
                "region": {"type": "string", "description": "Explicit region as 'x,y,width,height'."},
                "label": {"type": "string", "description": "Short label stored with the artifact."}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "send_image",
        summary: "Show an image to the user in the chat",
        description: "Attach an image file to your reply so the user sees it directly in the chat. Use it after screen_capture or browser_screenshot, or with any PNG/JPG/WebP/GIF file, whenever the user asks you to send a picture or an image is the answer.",
        risk: "low",
        tags: &["vision"],
        parameters: json!({
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to the image file to show."},
                "caption": {"type": "string", "description": "Short caption shown with the image."}
            },
            "required": ["path"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "screen_describe",
        summary: "Ask a vision model what is on screen",
        description: "Capture the screen (or use an existing image) and ask a vision-capable model a question about it. Use for 'what is this dialog', 'where is the save button', or to read text from an image.",
        risk: "medium",
        tags: &["vision"],
        parameters: json!({
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "What to ask about the image.", "default": "Describe the screen and any open dialog."},
                "image_path": {"type": "string", "description": "Existing image file. Captures the screen when omitted."},
                "monitor": {"type": "integer", "description": "Monitor to capture.", "minimum": 0, "maximum": 8, "default": 1},
                "max_dimension": {"type": "integer", "description": "Downscale the longest edge to this many pixels.", "minimum": 400, "maximum": 2400, "default": 1400}
            },
            "additionalProperties": false
        }),
    });

    defs.push(ToolDef {
        name: "computer",
        summary: "Control the desktop with real mouse and keyboard input",
        description: "Perform real mouse/keyboard actions on the Windows desktop: move, click, double_click, right_click, type, key, scroll, drag, plus windows (list open windows with screen-pixel rects) and position (real cursor and foreground window). Pass x/y in screen pixels — screen_capture and screen_describe use the same coordinates. Pass window (part of a window title) or hwnd to raise that window first. The virtual pointer (when enabled in settings) glides to the target first; the user's real cursor is restored afterwards. Actions: move, click, double_click, right_click, type, key, scroll, drag, windows, position.",
        risk: "medium",
        tags: &["desktop", "computer", "cursor"],
        parameters: json!({
            "type": "object",
            "properties": {
                "action": {"type": "string", "description": "One of: move, click, double_click, right_click, type, key, scroll, drag, windows, position.", "default": "click"},
                "x": {"type": "integer", "description": "Screen x in pixels."},
                "y": {"type": "integer", "description": "Screen y in pixels."},
                "text": {"type": "string", "description": "Text to type (action=type)."},
                "keys": {"type": "string", "description": "Key chord for action=key, e.g. 'enter', 'ctrl+s', 'alt+f4'."},
                "button": {"type": "string", "description": "Mouse button: left, right, middle.", "enum": ["left", "right", "middle"], "default": "left"},
                "clicks": {"type": "integer", "description": "Click count for action=click.", "minimum": 1, "maximum": 3, "default": 1},
                "amount": {"type": "integer", "description": "Scroll notches for action=scroll; positive scrolls up.", "default": -3},
                "horizontal": {"type": "boolean", "description": "Scroll horizontally (action=scroll).", "default": false},
                "to_x": {"type": "integer", "description": "Drag destination x (action=drag)."},
                "to_y": {"type": "integer", "description": "Drag destination y (action=drag)."},
                "window": {"type": "string", "description": "Bring the first visible window whose title contains this text to the front before acting."},
                "hwnd": {"type": "integer", "description": "Window handle to raise before acting (from action=windows)."},
                "restore_cursor": {"type": "boolean", "description": "Return the user's real cursor afterwards.", "default": true},
                "focus_first": {"type": "boolean", "description": "Click the target once before typing (action=type).", "default": false}
            },
            "additionalProperties": false
        }),
    });

    // ---------------- code & git ----------------
    defs.push(ToolDef {
        name: "git_status",
        summary: "Show repository status",
        description: "Run git status for a repository and return the branch and changed files.",
        risk: "low",
        tags: &["code", "git"],
        parameters: json!({
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Repository path.", "default": "."}},
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "git_diff",
        summary: "Show uncommitted changes",
        description: "Return the diff of unstaged (or staged) changes, truncated for readability.",
        risk: "low",
        tags: &["code", "git"],
        parameters: json!({
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Repository path.", "default": "."},
                "staged": {"type": "boolean", "description": "Show staged changes.", "default": false}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "git_log",
        summary: "Recent commits",
        description: "List recent commits with hash, author, date and subject.",
        risk: "low",
        tags: &["code", "git"],
        parameters: json!({
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Repository path.", "default": "."},
                "limit": {"type": "integer", "description": "Number of commits.", "minimum": 1, "maximum": 50, "default": 10}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "git_commit",
        summary: "Stage and commit changes",
        description: "Stage the given files (or everything) and create a commit with the given message.",
        risk: "medium",
        tags: &["code", "git"],
        parameters: json!({
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "Commit message."},
                "path": {"type": "string", "description": "Repository path.", "default": "."},
                "files": {"type": "array", "description": "Specific files to stage. Empty stages everything.", "items": {"type": "string"}}
            },
            "required": ["message"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "git_branch",
        summary: "List, create or switch branches",
        description: "Without arguments, lists branches. With `name`, creates and optionally switches.",
        risk: "medium",
        tags: &["code", "git"],
        parameters: json!({
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Repository path.", "default": "."},
                "name": {"type": "string", "description": "Branch to create or switch to."},
                "create": {"type": "boolean", "description": "Create the branch if it does not exist.", "default": false}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "run_tests",
        summary: "Run the project's test suite",
        description: "Detect and run the test suite for a project (pytest, npm, cargo, go, make) and report pass/fail counts plus the output tail. Use it after editing code to check the change actually works.",
        risk: "medium",
        tags: &["code"],
        parameters: json!({
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Project directory to test.", "default": "."},
                "command": {"type": "string", "description": "Override the detected test command."},
                "args": {"type": "string", "description": "Extra arguments appended to the detected command."},
                "timeout_s": {"type": "integer", "description": "Timeout in seconds.", "minimum": 5, "maximum": 1800, "default": 300}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "project_detect",
        summary: "Analyse a project directory",
        description: "Identify the technology stack, manifests, entry scripts, file counts, and git state of a directory. Use this before editing code in an unfamiliar project.",
        risk: "low",
        tags: &["code"],
        parameters: json!({
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Project root to inspect.", "default": "."}},
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "code_read_symbols",
        summary: "Outline the symbols in a code file",
        description: "List classes, functions and methods with line numbers. Uses definition patterns for most languages.",
        risk: "low",
        tags: &["code"],
        parameters: json!({
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Source file to outline."}},
            "required": ["path"],
            "additionalProperties": false
        }),
    });

    // ---------------- memory ----------------
    defs.push(ToolDef {
        name: "memory_remember",
        summary: "Store something in long-term memory",
        description: "Persist a durable fact, user preference, decision or lesson. Repeating an existing fact reinforces it instead of duplicating it. Use for things worth knowing later.",
        risk: "low",
        tags: &["memory"],
        parameters: json!({
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "The fact, stated plainly and fully."},
                "kind": {"type": "string", "description": "What kind of memory this is.", "enum": ["fact", "preference", "decision", "lesson", "project", "note"], "default": "fact"},
                "title": {"type": "string", "description": "Short label for the memory browser."},
                "tags": {"type": "array", "description": "Tags for filtering.", "items": {"type": "string"}},
                "salience": {"type": "integer", "description": "Importance from 1 (trivia) to 10 (critical).", "minimum": 1, "maximum": 10, "default": 5}
            },
            "required": ["content"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "memory_recall",
        summary: "Search long-term memory",
        description: "Search stored memories by keyword and relevance. Returns the most relevant notes.",
        risk: "low",
        tags: &["memory"],
        parameters: json!({
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to look for."},
                "k": {"type": "integer", "description": "Number of results.", "minimum": 1, "maximum": 25, "default": 6}
            },
            "required": ["query"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "memory_forget",
        summary: "Delete memories",
        description: "Permanently remove memories by id. High risk: this erases long-term knowledge. Use only when the user asks to forget something.",
        risk: "high",
        tags: &["memory"],
        parameters: json!({
            "type": "object",
            "properties": {
                "note_ids": {"type": "array", "description": "Ids of the memories to delete.", "items": {"type": "string"}, "maxItems": 50}
            },
            "required": ["note_ids"],
            "additionalProperties": false
        }),
    });

    // ---------------- OpenCode-parity tools ----------------
    defs.push(ToolDef {
        name: "edit",
        summary: "Replace exact text in a file",
        description: "Replace an exact string in an existing file. `old_string` must match exactly once unless `replace_all` is true. Prefer this over rewriting the whole file for a focused change; read the file first and copy the exact text including whitespace.",
        risk: "medium",
        tags: &["files", "code"],
        parameters: json!({
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File to edit."},
                "old_string": {"type": "string", "description": "Exact existing text to replace."},
                "new_string": {"type": "string", "description": "Text to put in its place (may be empty to delete)."},
                "replace_all": {"type": "boolean", "description": "Replace every occurrence instead of requiring a unique match.", "default": false}
            },
            "required": ["path", "old_string", "new_string"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "glob",
        summary: "Find files by glob pattern",
        description: "Find file paths matching a glob pattern such as '**/*.rs', 'src/**/*.ts' or '*.md'. Searches the working folder unless `path` selects another directory; hidden entries are skipped unless `hidden` is true. Results are sorted by modification time, newest first.",
        risk: "low",
        tags: &["files", "search"],
        parameters: json!({
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Glob pattern, e.g. '**/*.py'."},
                "path": {"type": "string", "description": "Directory to search. Defaults to the working folder."},
                "hidden": {"type": "boolean", "description": "Include dot-files and hidden directories.", "default": false},
                "limit": {"type": "integer", "description": "Maximum files to return.", "minimum": 1, "maximum": 1000, "default": 100}
            },
            "required": ["pattern"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "grep",
        summary: "Search file contents with a pattern",
        description: "Search text files for a regular expression (or a literal string when `literal` is true) and return path, line number and a preview of each matching line. Narrow with `path`, `include` (glob like '*.ts') or `case_sensitive`.",
        risk: "low",
        tags: &["files", "search"],
        parameters: json!({
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Regular expression (or literal text when literal=true)."},
                "path": {"type": "string", "description": "Directory to search. Defaults to the working folder."},
                "include": {"type": "string", "description": "Glob filter for file names, e.g. '*.ts' or '*.{rs,toml}' (comma separated allowed)."},
                "literal": {"type": "boolean", "description": "Treat the pattern as plain text, not a regular expression.", "default": false},
                "case_sensitive": {"type": "boolean", "description": "Match case-sensitively.", "default": true},
                "limit": {"type": "integer", "description": "Maximum matching lines.", "minimum": 1, "maximum": 1000, "default": 100}
            },
            "required": ["pattern"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "todowrite",
        summary: "Update the task list",
        description: "Replace the task list for this conversation with the given todos. Use it for multi-step work: mark each item pending, in_progress, completed or cancelled so progress is visible and nothing is forgotten. Send the complete list every time.",
        risk: "low",
        tags: &["planning"],
        parameters: json!({
            "type": "object",
            "properties": {
                "todos": {
                    "type": "array",
                    "description": "The complete updated todo list.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "content": {"type": "string", "description": "Short description of the task."},
                            "status": {"type": "string", "enum": ["pending", "in_progress", "completed", "cancelled"], "description": "Current status."}
                        },
                        "required": ["content", "status"],
                        "additionalProperties": false
                    }
                }
            },
            "required": ["todos"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "skill",
        summary: "Load a skill's instructions",
        description: "Load the instructions of an installed skill (a folder with a SKILL.md under .arc/skills, .opencode/skills, ~/.arc/skills or ~/.config/opencode/skills) into the conversation. Call with no name to list the available skills.",
        risk: "low",
        tags: &["skills"],
        parameters: json!({
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Skill folder name. Omit to list the available skills."}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "question",
        summary: "Ask the user a question with choices",
        description: "Pause and ask the user one or more questions. Each question has a short header, the question text, optional choices (label + description) and `multiple` to allow more than one choice; a free-form answer is always available. Use it when a real decision is needed — the tool returns the user's answers.",
        risk: "low",
        tags: &["interaction"],
        parameters: json!({
            "type": "object",
            "properties": {
                "questions": {
                    "type": "array",
                    "description": "Questions to ask the user (1-6).",
                    "items": {
                        "type": "object",
                        "properties": {
                            "header": {"type": "string", "description": "Short label, e.g. 'Approach'."},
                            "question": {"type": "string", "description": "The question text."},
                            "options": {
                                "type": "array",
                                "description": "Choices offered to the user.",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "label": {"type": "string"},
                                        "description": {"type": "string"}
                                    },
                                    "required": ["label"],
                                    "additionalProperties": false
                                }
                            },
                            "multiple": {"type": "boolean", "description": "Allow selecting more than one option.", "default": false}
                        },
                        "required": ["question"],
                        "additionalProperties": false
                    }
                }
            },
            "required": ["questions"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "subagent",
        summary: "Delegate a task to a child agent",
        description: "Run a separate child agent with its own session and return its final answer. Give it a short description and a complete, self-contained prompt — it does not see this conversation. Child agents cannot ask for approval, and nesting is limited to one level. Use it to offload a focused research or coding subtask while you keep working on the rest.",
        risk: "medium",
        tags: &["automation"],
        parameters: json!({
            "type": "object",
            "properties": {
                "description": {"type": "string", "description": "Short label for the child session."},
                "prompt": {"type": "string", "description": "Complete task description for the child agent."},
                "agent": {"type": "string", "description": "Optional agent label (e.g. 'explore' or 'coder')."}
            },
            "required": ["prompt"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "batch",
        summary: "Run several tool calls in parallel",
        description: "Execute up to 8 independent tool calls at once and return each result. Tools that need the user's approval cannot run inside batch — call those directly. Use it to read many files, search many places or fetch many URLs in one step.",
        risk: "low",
        tags: &["automation"],
        parameters: json!({
            "type": "object",
            "properties": {
                "calls": {
                    "type": "array",
                    "description": "Tool calls to run in parallel (1-8).",
                    "items": {
                        "type": "object",
                        "properties": {
                            "tool": {"type": "string", "description": "Tool name, e.g. fs_read."},
                            "args": {"type": "object", "description": "Arguments for that tool."}
                        },
                        "required": ["tool"],
                        "additionalProperties": false
                    }
                }
            },
            "required": ["calls"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "worktree_create",
        summary: "Create a git worktree",
        description: "Create a git worktree under .arc/worktrees/<name> on a new branch arc/<name>, so changes can be made in isolation without touching the main checkout.",
        risk: "medium",
        tags: &["git"],
        parameters: json!({
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Worktree name: letters, digits, '-', '_' or '.'."}
            },
            "required": ["name"],
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "worktree_list",
        summary: "List git worktrees",
        description: "List the git worktrees of the current repository with their path, branch and head commit.",
        risk: "low",
        tags: &["git"],
        parameters: json!({
            "type": "object",
            "properties": {},
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "worktree_remove",
        summary: "Remove a git worktree",
        description: "Remove a git worktree created with worktree_create (by name or path). Set `force` to discard uncommitted changes.",
        risk: "medium",
        tags: &["git"],
        parameters: json!({
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Worktree name."},
                "path": {"type": "string", "description": "Or the worktree path."},
                "force": {"type": "boolean", "description": "Discard uncommitted changes.", "default": false}
            },
            "additionalProperties": false
        }),
    });
    defs.push(ToolDef {
        name: "session_rename",
        summary: "Rename this conversation",
        description: "Give the current conversation a short, descriptive title.",
        risk: "low",
        tags: &["session"],
        parameters: json!({
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "New title (max 80 characters)."}
            },
            "required": ["title"],
            "additionalProperties": false
        }),
    });

    defs
}

pub fn risk_of(name: &str) -> &'static str {
    match name {
        "fs_delete" | "shell_run" | "shell_run_cmd" | "process_kill" | "workspace_set" | "clipboard_get"
        | "browser_eval" | "memory_forget" => "high",
        "fs_write" | "fs_mkdir" | "fs_move" | "code_apply_patch" | "app_launch" | "clipboard_set"
        | "web_fetch" | "web_search" | "browser_open" | "browser_click" | "browser_type"
        | "screen_describe" | "git_commit" | "git_branch" | "run_tests" | "edit" | "subagent"
        | "worktree_create" | "worktree_remove" => "medium",
        _ => "low",
    }
}

pub fn summary_of(name: &str) -> String {
    definitions()
        .into_iter()
        .find(|d| d.name == name)
        .map(|d| d.summary.to_string())
        .unwrap_or_else(|| name.to_string())
}

pub fn approval_required(settings: &crate::config::Settings, name: &str) -> bool {
    if !settings.require_approval || settings.autonomous_mode {
        return false;
    }
    risk_rank(risk_of(name)) >= risk_rank(&settings.approval_threshold)
}

/// Model-facing tool list: name, description, parameters.
pub fn model_tools() -> Vec<Value> {
    definitions()
        .into_iter()
        .map(|d| {
            json!({
                "name": d.name,
                "description": d.description,
                "parameters": d.parameters,
            })
        })
        .collect()
}

pub fn inventory(settings: &crate::config::Settings, stats: &HashMap<String, crate::db::ToolStatsRow>) -> Vec<Value> {
    definitions()
        .into_iter()
        .map(|d| {
            let stat = stats.get(d.name).cloned().unwrap_or_default();
            json!({
                "name": d.name,
                "summary": d.summary,
                "risk": d.risk,
                "reversibility": "reversible",
                "requires": [],
                "timeout_s": 300,
                "tags": d.tags,
                "parameters": d.parameters,
                "model_visible": true,
                "available": true,
                "approval_required": approval_required(settings, d.name),
                "stats": {
                    "calls": stat.calls,
                    "successes": stat.successes,
                    "failures": stat.failures,
                    "blocked": stat.blocked,
                    "success_rate": stat.success_rate,
                    "avg_ms": stat.avg_ms,
                },
            })
        })
        .collect()
}

pub async fn execute(state: &Arc<AppState>, tctx: &TurnCtx, name: &str, args: &Value) -> ToolOutcome {
    let started = std::time::Instant::now();
    let mut outcome = match name {
        "fs_list" => fs::fs_list(state, tctx, args).await,
        "fs_read" => fs::fs_read(state, tctx, args).await,
        "fs_write" => fs::fs_write(state, tctx, args).await,
        "fs_mkdir" => fs::fs_mkdir(state, tctx, args).await,
        "fs_move" => fs::fs_move(state, tctx, args).await,
        "fs_delete" => fs::fs_delete(state, tctx, args).await,
        "fs_search" => fs::fs_search(state, tctx, args).await,
        "code_apply_patch" => fs::code_apply_patch(state, tctx, args).await,
        "shell_run" => shell::shell_run(state, tctx, args).await,
        "shell_run_cmd" => shell::shell_run_cmd(state, tctx, args).await,
        "process_list" => shell::process_list(state, tctx, args).await,
        "process_kill" => shell::process_kill(state, tctx, args).await,
        "app_launch" => shell::app_launch(state, tctx, args).await,
        "system_info" => shell::system_info(state, tctx, args).await,
        "workspace_set" => misc::workspace_set(state, tctx, args).await,
        "clipboard_get" => shell::clipboard_get(state, tctx, args).await,
        "clipboard_set" => shell::clipboard_set(state, tctx, args).await,
        "notify" => misc::notify(state, tctx, args).await,
        "web_fetch" => web::web_fetch(state, tctx, args).await,
        "web_search" => web::web_search(state, tctx, args).await,
        "browser_open" => browser::browser_open(state, tctx, args).await,
        "browser_read" => browser::browser_read(state, tctx, args).await,
        "browser_click" => browser::browser_click(state, tctx, args).await,
        "browser_type" => browser::browser_type(state, tctx, args).await,
        "browser_screenshot" => browser::browser_screenshot(state, tctx, args).await,
        "browser_eval" => browser::browser_eval(state, tctx, args).await,
        "browser_wait" => browser::browser_wait(state, tctx, args).await,
        "browser_close" => browser::browser_close(state, tctx, args).await,
        "screen_capture" => vision::screen_capture(state, tctx, args).await,
        "send_image" => vision::send_image(state, tctx, args).await,
        "screen_describe" => vision::screen_describe(state, tctx, args).await,
        "computer" => computer::computer(state, tctx, args).await,
        "git_status" => misc::git(state, tctx, args, "status").await,
        "git_diff" => misc::git(state, tctx, args, "diff").await,
        "git_log" => misc::git(state, tctx, args, "log").await,
        "git_commit" => misc::git(state, tctx, args, "commit").await,
        "git_branch" => misc::git(state, tctx, args, "branch").await,
        "run_tests" => misc::run_tests(state, tctx, args).await,
        "project_detect" => misc::project_detect(state, tctx, args).await,
        "code_read_symbols" => misc::code_read_symbols(state, tctx, args).await,
        "memory_remember" => misc::memory_remember(state, tctx, args).await,
        "memory_recall" => misc::memory_recall(state, tctx, args).await,
        "memory_forget" => misc::memory_forget(state, tctx, args).await,
        "edit" => opencode::edit(state, tctx, args).await,
        "glob" => opencode::glob(state, tctx, args).await,
        "grep" => opencode::grep(state, tctx, args).await,
        "todowrite" => opencode::todowrite(state, tctx, args).await,
        "skill" => opencode::skill(state, tctx, args).await,
        "question" => opencode::question(state, tctx, args).await,
        "subagent" => opencode::subagent(state, tctx, args).await,
        "batch" => opencode::batch(state, tctx, args).await,
        "worktree_create" => opencode::worktree_create(state, tctx, args).await,
        "worktree_list" => opencode::worktree_list(state, tctx, args).await,
        "worktree_remove" => opencode::worktree_remove(state, tctx, args).await,
        "session_rename" => opencode::session_rename(state, tctx, args).await,
        other => ToolOutcome::fail(format!("unknown tool: {other}")),
    };
    outcome.duration_ms = started.elapsed().as_secs_f64() * 1000.0;
    outcome
}
