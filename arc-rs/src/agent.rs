//! The agent loop: the model decides what to do, calls tools directly, reads
//! their real results and repeats until the goal is met — one streamed model
//! call per step, with thinking published live for every step.

use crate::bus::now;
use crate::db::new_id;
use crate::llm::{tool_specs_to_openai, LlmError, LlmOutcome, Usage};
use crate::tools::fs::fmt_time;
use crate::tools::{self, AppState, TurnCtx};
use serde_json::{json, Value};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

const MAX_TOOL_OUTPUT: usize = 8_000;
const INPUT_EXCERPT_LIMIT: usize = 2048;
const OUTPUT_LIMIT_STREAK_LIMIT: usize = 3;
const EMPTY_RESPONSE_STREAK_LIMIT: usize = 3;

const CONTINUE_AFTER_OUTPUT_LIMIT: &str = "Your last response hit the output token limit (stop reason: length). Do not apologize, recap, or repeat yourself. Break the remaining work into smaller pieces.";
const CONTINUE_AFTER_EMPTY_RESPONSE: &str = "Your previous response had no visible output. Continue and produce a visible response.";
const MAX_STEPS_PROMPT: &str = "This is your last step: tools won't run. Reply with what you did, what's left, and what to do next.";
const LAST_STEP_TOOLS_DISABLED: &str = "Tools are disabled on the last step.";

/// OpenCode's `inputFailure`: an input error message plus an excerpt of the raw
/// arguments (first 2,048 characters) so the model can see where it was cut off.
fn input_failure_message(kind: crate::llm::ToolInputError, raw: &str) -> String {
    let failure = kind.message();
    if raw.trim().is_empty() {
        return failure.to_string();
    }
    let total = raw.chars().count();
    let excerpt: String = raw.chars().take(INPUT_EXCERPT_LIMIT).collect();
    let truncated = if total > INPUT_EXCERPT_LIMIT { "\n[truncated]" } else { "" };
    format!(
        "{failure}\n\nInput excerpt (first {} of {} characters):\n{excerpt}{truncated}",
        excerpt.chars().count(),
        total
    )
}

fn looks_persian(text: &str) -> bool {
    text.chars().any(|c| ('\u{0600}'..='\u{06FF}').contains(&c))
}

fn system_prompt(workspace: &Path, memory_block: &str, has_vision: bool) -> String {
    let now_text = fmt_time(std::time::SystemTime::now());
    let os_name = if cfg!(windows) {
        "Windows 11 (x64)"
    } else if cfg!(target_os = "macos") {
        "macOS"
    } else {
        "Linux"
    };
    let shell_line = if cfg!(windows) {
        "- Shell & system: shell_run (PowerShell), shell_run_cmd (cmd.exe), process_list, process_kill, app_launch, system_info, clipboard_get, clipboard_set, workspace_set, notify.\n"
    } else {
        "- Shell & system: shell_run (bash), shell_run_cmd (same POSIX shell), process_list, process_kill, app_launch, system_info, clipboard_get, clipboard_set, workspace_set, notify.\n"
    };
    let shell_note = if cfg!(windows) {
        "Shell: PowerShell 5.1 available through shell_run; commands run hidden."
    } else {
        "Shell: bash available through shell_run; commands run hidden."
    };
    let mut prompt = String::new();
    prompt.push_str(&format!(
        "You are A.R.C (Autonomous Reasoning Core), an AI agent running in the A.R.C harness on the user's {os_name} computer.\n\n\
# Harness\n\
- Responses are rendered as GitHub-flavored Markdown.\n\
- You have real tools: you take real actions, read their real results, and keep going until the user's request is actually done. Nobody chooses the steps for you — you are the operator.\n\
- Run independent tool calls in parallel when they do not depend on each other; for anything that depends on a previous result, wait for it first.\n\
- Tool calls are executed by the harness exactly as you send them. If a tool call's arguments are cut off by the output token limit, the call is not executed — you get an error telling you to break the payload into smaller tool calls; reissue it with complete arguments.\n\
- High-risk actions (shell commands, deleting files, switching the working folder, reading the clipboard, page JavaScript) ask the user for approval — if the user denies, say so and adapt.\n\
\n\
# Communication\n\
- Reply in the user's language and tone. If the user writes Persian — even colloquial, misspelled or without spaces — answer in natural, friendly Persian.\n\
- Greetings, small talk, thanks, jokes, nicknames and short reactions (\"چطوری\", \"به به\", \"خوبه ورگرنه؟\", \"مرسی\", \"میتونی پرواز کنی\") get a natural human reply in one or two sentences — not a task list, not an offer of tools, and never \"what do you mean?\". Read colloquial spellings and typos from context (\"ورگرنه\" = \"یا نه\", \"وازش کن\" = \"بازش کن\", \"چطوری\" = how are you).\n\
- Never lecture the user about your name or nitpick their wording; if they playfully call you a nickname (like \"آرش\"), just go along with it warmly.\n\
- When the user follows up on what you just said (\"خوبه؟\", \"یعنی چی؟\", \"ادامه بده\"), connect it to the previous answer — re-read the last messages before replying.\n\
- Keep responses clear and concise, and avoid unnecessary technical jargon.\n\
- When referring to files, use clear paths. Mention file paths and image paths so the user can open them.\n\
- Never claim something happened unless a tool result proves it. Never invent output, paths or facts.\n\
- When the task is done, stop calling tools and write a short report: what you did, what you verified, anything that failed or needs the user's decision.\n\
- If the task is truly impossible (missing permission, absent hardware, a tool that does not exist), stop and say plainly what blocked you.\n\
\n\
# Working rules\n\
- You are an operator, not a refusal machine: when the user asks for something that can be done on this computer (files, apps, browser, web, screenshots, code, shell, desktop control, searching, adding to a cart, opening a video or song), do the digital part with tools and confirm with real evidence. Never refuse with \"I'm just an AI\" or \"I have no body\" when the computer can do it — do what is possible and say what is left for the user (login, payment, physical step).\n\
- When the user asks you to control or demonstrate a tool vaguely (\"موس رو کنترل کن\", \"یک چیزی بکش\", \"یه تست کن\"), pick a safe, visible default and DO it (for example move the cursor in a small shape, draw a little loop with drag, open the app and try), then report what happened. Do not interrogate the user for details you can reasonably choose yourself.\n\
- When the user asks a question or wants an explanation, answer directly — use tools only if the answer depends on the current state of the machine or the web.\n\
- Take one concrete step at a time: call a tool, read its real result, then decide the next step.\n\
- Read before you write: inspect the current state (list, read, capture, find) before changing it.\n\
- Never repeat an action that already failed with the same arguments — read the error and change approach (another selector, wait for text, the computer/screen tools, or explain the blocker). Never repeat an action that already succeeded; it changes nothing.\n\
- Treat unfamiliar files or changes as potential user work and investigate before deleting or overwriting them.\n\
\n\
# Clarifying questions\n\
- Ask ONE short, concrete question only when a real action would be destructive or expensive, or when a proper name you do not recognise is essential to the task. Then stop and wait for the answer.\n\
- Never ask a clarifying question for greetings, small talk, opinions or vague-but-safe demos — make a reasonable assumption and proceed.\n\
- Do not silently replace the user's words with something else, and do not invent facts, paths or results.\n\
\n\
# Tool guidance\n\
- Use fs_write to create files or completely replace their content. Prefer edit for targeted changes to existing files.\n\
- Use edit for targeted changes to existing text files. It replaces the exact text in old_string with new_string, and the values must differ. By default, old_string must occur exactly once. If it occurs multiple times, include more surrounding context to make it unique or set replace_all to true.\n\
- Large files: keep every tool call's payload within the output token limit. Write a big file in pieces — create it with fs_write, then append the rest with fs_write mode=\"append\" or with edit — instead of sending one huge argument.\n\
- Prefer dedicated tools over shell commands; fall back to the shell when a tool cannot do what you need.\n\
- Do not chain shell commands with separators like `echo \"====\";` or `printf '---'`; the output becomes noisy in a way that makes the user's side of the conversation worse.\n\
- After browser clicks, call browser_read to see what changed.\n\
- If a tool result begins with ERROR:, read it and adapt; do not resend the identical call.\n\
\n\
# Tools\n\
- Files: fs_list, fs_read, fs_write, fs_mkdir, fs_move, fs_delete, fs_search, code_apply_patch, edit (exact string replace), glob (find files by pattern), grep (search file contents). Relative paths resolve against the working folder.\n\
{shell_line}\
- Web: web_fetch (URL → readable text), web_search (DuckDuckGo).\n\
- Browser (real Chrome/Edge/Chromium window, one page kept alive between calls): browser_open → browser_read / browser_click / browser_type / browser_screenshot / browser_eval / browser_wait / browser_close. After a click, call browser_read to see what changed.\n\
- Screen & images: screen_capture (PNG path), screen_describe (a vision model reads an image or the screen; if the vision model is unavailable it falls back to local OCR text from the image), send_image (show an image to the user in the chat).
- Desktop control: computer — real mouse/keyboard on the Windows desktop. Actions: windows (list open windows + screen-pixel rects), position (real cursor and foreground window), move, click, double_click, right_click, scroll, drag, type, key. Locate a target with screen_capture + screen_describe (or computer windows), then act on its screen-pixel coordinates; pass window='<part of title>' to bring the right window to the front first. When the user enables the virtual pointer it glides to every target.\n\
- Code: git_status, git_diff, git_log, git_commit, git_branch, run_tests, project_detect, code_read_symbols, worktree_create / worktree_list / worktree_remove (isolated git worktrees).\n\
- Planning & interaction: todowrite (keep a task list for multi-step work), question (ask the user with choices and wait for the answer), skill (load a skill's SKILL.md instructions), subagent (delegate a self-contained subtask to a child agent), batch (run up to 8 independent tool calls in parallel), session_rename.\n\
- Memory: memory_remember, memory_recall, memory_forget.\n"
    ));
    prompt.push_str(&format!(
        "\n# Environment\n- OS: {os_name}\n- Local time: {now_text}\n- Working folder: {}\n- {shell_note}\n",
        workspace.display()
    ));
    if !has_vision {
        prompt.push_str(
            "- The lead model cannot see images directly: use screen_describe(image_path=...) to read an image, and send_image(path=...) to show an image to the user.\n",
        );
    }
    let skills = crate::tools::opencode::available_skills(workspace);
    if !skills.is_empty() {
        let list: Vec<String> = skills
            .iter()
            .map(|(name, description)| format!("{name} — {description}"))
            .collect();
        prompt.push_str(&format!(
            "\n# Skills\nCall skill(name=...) to load a skill before using it:\n{}\n",
            list.join("\n")
        ));
    }
    if !memory_block.trim().is_empty() {
        prompt.push_str(&format!("\n# Relevant memory\n{}\n", memory_block.trim()));
    }
    prompt
}

async fn build_attachments(state: &Arc<AppState>, ids: &[String]) -> (String, Vec<String>) {
    let mut blocks: Vec<String> = Vec::new();
    let mut names: Vec<String> = Vec::new();
    for id in ids.iter().take(8) {
        let Some(record) = state.db.artifact(id) else { continue };
        let Some(path) = record.path.clone() else { continue };
        let path_ref = std::path::PathBuf::from(&path);
        if !path_ref.is_file() {
            blocks.push(format!("[Attached file '{}' is missing at {}]", record.label, path));
            continue;
        }
        let name = if record.label.trim().is_empty() {
            path_ref.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_else(|| "file".into())
        } else {
            record.label.clone()
        };
        names.push(name.clone());
        let ext = path_ref.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default();
        if matches!(ext.as_str(), "png" | "jpg" | "jpeg" | "webp" | "gif" | "bmp") {
            let mut block = format!(
                "[Attached image '{name}' at path: {path}] — use screen_describe(image_path=\"{path}\", question=\"...\") to read it, or send_image(path=\"{path}\") to show it."
            );
            if let Ok(text) = crate::tools::vision::ocr_image(&path_ref).await {
                let clipped: String = text.chars().take(3000).collect();
                if !clipped.trim().is_empty() {
                    block.push_str(&format!("
Local OCR text read from this image:
{clipped}"));
                }
            }
            blocks.push(block);
        } else if matches!(ext.as_str(), "txt" | "md" | "json" | "csv" | "tsv" | "py" | "js" | "ts" | "tsx" | "html" | "css" | "xml" | "yaml" | "yml" | "toml" | "log" | "ini") || record.kind == "text" {
            match std::fs::read_to_string(&path_ref) {
                Ok(text) => {
                    let clipped: String = text.chars().take(20_000).collect();
                    blocks.push(format!("[Attached file '{name}' at path: {path}]\n{clipped}"));
                }
                Err(_) => blocks.push(format!("[Attached file '{name}' at path: {path}] (could not be read as text)")),
            }
        } else {
            blocks.push(format!("[Attached file '{name}' at path: {path}] (binary file — use tools to inspect it)"));
        }
    }
    (blocks.join("\n\n"), names)
}

fn json_canonical(value: &Value) -> String {
    match value {
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort();
            let inner: Vec<String> = keys.iter().map(|k| format!("{k}:{}", json_canonical(&map[*k]))).collect();
            format!("{{{}}}", inner.join(","))
        }
        Value::Array(items) => format!("[{}]", items.iter().map(json_canonical).collect::<Vec<_>>().join(",")),
        other => other.to_string(),
    }
}

fn summarize_call(tool: &str, args: &Value) -> String {
    let mut parts: Vec<String> = Vec::new();
    if let Some(map) = args.as_object() {
        for (key, value) in map {
            let text = match value {
                Value::String(s) => s.clone(),
                other => other.to_string(),
            };
            parts.push(format!("{key}={}", tools::clip(&text, 80)));
        }
    }
    format!("{tool}({})", parts.join(", "))
}

fn native_title(text: &str, tool: &str, args: &Value) -> String {
    let first = text.lines().map(|l| l.trim()).find(|l| !l.is_empty()).unwrap_or("");
    if !first.is_empty() && first.chars().count() <= 90 {
        return first.to_string();
    }
    let summary = summarize_call(tool, args);
    tools::clip(&summary, 90)
}

fn fallback_message(persian: bool, cancelled: bool, error: Option<&str>) -> String {
    if cancelled {
        return if persian { "متوقف شد.".into() } else { "Stopped.".into() };
    }
    if let Some(error) = error {
        return if persian {
            format!("نتوانستم درخواست را کامل کنم: {error}")
        } else {
            format!("I could not complete that: {error}")
        };
    }
    if persian {
        "به پایان رسید.".into()
    } else {
        "Done.".into()
    }
}

#[allow(clippy::too_many_arguments)]
pub async fn run_turn(
    state: Arc<AppState>,
    session_id: String,
    user_text: String,
    attachment_ids: Vec<String>,
    cwd: Option<String>,
    depth: u32,
) -> Value {
    let started = now();
    let cancel = Arc::new(AtomicBool::new(false));
    let mission_id = new_id("mis_");
    let persian = looks_persian(&user_text);
    let settings = state.settings.get();

    let workspace = match cwd {
        Some(raw) if !raw.trim().is_empty() => tools::resolve_path(&settings.workspace(), &raw),
        _ => settings.workspace(),
    };
    let mission = state.db.create_mission(&mission_id, &session_id, &user_text);
    state.bus.publish(
        "mission.created",
        mission,
        Some(&session_id),
        Some(&mission_id),
    );
    {
        let mut turns = state.turns.lock().await;
        turns.insert(
            session_id.clone(),
            tools::TurnHandle {
                mission_id: mission_id.clone(),
                session_id: session_id.clone(),
                cancel: cancel.clone(),
                started_at: started,
            },
        );
        let mut by_mission = state.cancel_by_mission.lock().await;
        by_mission.insert(mission_id.clone(), cancel.clone());
    }

    let (attachment_text, attachment_names) = build_attachments(&state, &attachment_ids).await;
    let stored_user_text = if attachment_names.is_empty() {
        user_text.clone()
    } else {
        format!("{user_text}\n\n📎 {}", attachment_names.join(", "))
    };
    let history_before = state.db.recent_messages(&session_id, (settings.history_turns as usize) * 2 + 2);
    state
        .db
        .add_message(&session_id, "user", &stored_user_text, "", Some(&mission_id), None, 0, 0, &json!({}));
    state.db.touch_session(&session_id);
    state.bus.publish(
        "turn.started",
        json!({ "text": user_text }),
        Some(&session_id),
        Some(&mission_id),
    );
    state.bus.publish(
        "phase.changed",
        json!({
            "phase": "observe",
            "snapshot": format!("working folder: {} · {}", workspace.display(), fmt_time(std::time::SystemTime::now()))
        }),
        Some(&session_id),
        Some(&mission_id),
    );
    state.bus.publish(
        "phase.changed",
        json!({ "phase": "execute" }),
        Some(&session_id),
        Some(&mission_id),
    );

    let tctx = TurnCtx::with_depth(&session_id, &mission_id, workspace.clone(), cancel.clone(), depth);

    // Relevant memory: keyword recall on the user's words.
    let memory_hits = state.db.search_notes(&user_text, 4, None);
    let memory_block = memory_hits
        .iter()
        .map(|note| format!("- {}", tools::clip(note["content"].as_str().unwrap_or(""), 300)))
        .collect::<Vec<_>>()
        .join("\n");

    let tool_list = tools::model_tools();
    let openai_tools = tool_specs_to_openai(&tool_list);
    let tool_names: Vec<String> = tool_list
        .iter()
        .filter_map(|t| t["name"].as_str().map(String::from))
        .collect();

    let has_vision = settings
        .candidates("reasoning", true, false)
        .first()
        .map(|(_, m)| m.supports_vision)
        .unwrap_or(false);
    let system = system_prompt(&workspace, &memory_block, has_vision);

    let mut messages: Vec<Value> = Vec::new();
    messages.push(json!({ "role": "system", "content": system }));
    for item in history_before.iter() {
        if item.role != "user" && item.role != "assistant" {
            continue;
        }
        if item.content.trim().is_empty() {
            continue;
        }
        messages.push(json!({ "role": item.role, "content": tools::clip(&item.content, 4000) }));
    }
    let mut user_content = user_text.clone();
    if !attachment_text.is_empty() {
        user_content.push_str("\n\n");
        user_content.push_str(&attachment_text);
    }
    messages.push(json!({ "role": "user", "content": user_content }));

    let mut max_steps = settings.max_tool_calls.max(1) as usize;
    let wall_clock = settings.max_wall_clock_s.max(10.0);

    let mut reasoning_entries: Vec<Value> = Vec::new();
    let mut steps: Vec<Value> = Vec::new();
    let mut signatures: Vec<(String, bool)> = Vec::new();
    let mut final_text = String::new();
    let mut accumulated_text = String::new();
    let mut last_error: Option<String> = None;
    let mut usage_total = Usage::default();
    let mut model_label = String::new();
    let mut cancelled = false;
    let mut tool_calls_made: usize = 0;
    let mut length_streak = 0usize;
    let mut empty_streak = 0usize;
    let mut continuations: Vec<Value> = Vec::new();

    for step in 0..max_steps {
        if cancel.load(Ordering::SeqCst) {
            cancelled = true;
            break;
        }
        if now() - started > wall_clock {
            last_error = Some(format!("reached the wall-clock limit of {wall_clock:.0}s"));
            break;
        }
        let last_step = step + 1 >= max_steps;
        if last_step {
            messages.push(json!({ "role": "user", "content": MAX_STEPS_PROMPT }));
        }

        state.bus.publish(
            "phase.changed",
            json!({ "phase": "decide", "step": step }),
            Some(&session_id),
            Some(&mission_id),
        );
        let mut reasoning_text = String::new();
        let mut reasoning_cb = |chunk: &str| {
            reasoning_text.push_str(chunk);
            state.bus.publish(
                "reasoning",
                json!({ "text": chunk, "phase": "decide", "step": step }),
                Some(&session_id),
                Some(&mission_id),
            );
        };
        let mut text_cb = |chunk: &str| {
            state.bus.publish(
                "token",
                json!({ "text": chunk, "step": step }),
                Some(&session_id),
                Some(&mission_id),
            );
        };
        let base_index = steps.len();
        let mut streamed: std::collections::HashMap<u64, (usize, String, std::time::Instant)> =
            std::collections::HashMap::new();
        let mut tool_cb = |call_index: u64, name: &str, raw_args: &str| {
            let args = crate::llm::parse_arguments(raw_args);
            let task_id = format!("{mission_id}-{}", base_index + call_index as usize);
            let title = native_title("", name, &args);
            let first_fragment = !streamed.contains_key(&call_index);
            if first_fragment {
                state.bus.publish(
                    "task.updated",
                    json!({
                        "task_id": task_id, "title": title, "description": summarize_call(name, &args),
                        "tool": name, "args": args, "acceptance": "", "status": "running",
                        "result": "", "error": null, "duration_ms": 0.0
                    }),
                    Some(&session_id),
                    Some(&mission_id),
                );
            }
            let entry = streamed.entry(call_index).or_insert_with(|| (0usize, String::new(), std::time::Instant::now()));
            if raw_args.len() > entry.0 {
                entry.1.push_str(&raw_args[entry.0..]);
                entry.0 = raw_args.len();
            }
            if !entry.1.is_empty() && entry.2.elapsed() >= std::time::Duration::from_millis(70) {
                let chunk = std::mem::take(&mut entry.1);
                entry.2 = std::time::Instant::now();
                state.bus.publish(
                    "tool.delta",
                    json!({
                        "task_id": task_id, "call_index": call_index, "tool": name,
                        "delta": chunk, "chars": entry.0
                    }),
                    Some(&session_id),
                    Some(&mission_id),
                );
            }
        };
        let mut status_cb = |payload: Value| {
            state.bus.publish(
                "agent.status",
                payload,
                Some(&session_id),
                Some(&mission_id),
            );
        };
        let outcome: LlmOutcome = match state
            .llm
            .stream(
                "reasoning",
                &messages,
                Some(&openai_tools),
                None,
                0.2,
                false,
                Some(&cancel),
                &mut status_cb,
                &mut reasoning_cb,
                &mut text_cb,
                &mut tool_cb,
            )
            .await
        {
            Ok(outcome) => outcome,
            Err(LlmError::Cancelled) => {
                cancelled = true;
                break;
            }
            Err(LlmError::Failed(error)) => {
                last_error = Some(error);
                break;
            }
        };
        usage_total.prompt_tokens += outcome.usage.prompt_tokens;
        usage_total.completion_tokens += outcome.usage.completion_tokens;
        if !outcome.model.is_empty() {
            model_label = outcome.model.clone();
        }
        let raw_text = outcome.text.clone();
        let text = raw_text.trim().to_string();
        let finish = outcome.finish_reason.as_str();
        if !outcome.tool_calls.is_empty() && !text.is_empty() {
            // The narration that preceded an action is part of the model's thinking:
            // fold it into the same "decide" thought that was streamed live, then
            // clear the answer bubble so the next step starts from a clean slate.
            let tail = if reasoning_text.trim().is_empty() {
                text.clone()
            } else {
                format!("\n\n{text}")
            };
            state.bus.publish(
                "reasoning",
                json!({ "text": tail, "phase": "decide", "step": step }),
                Some(&session_id),
                Some(&mission_id),
            );
            reasoning_text.push_str(&tail);
            state.bus.publish(
                "stream.reset",
                json!({ "step": step }),
                Some(&session_id),
                Some(&mission_id),
            );
        }
        if !reasoning_text.trim().is_empty() {
            reasoning_entries.push(json!({
                "phase": "decide",
                "text": reasoning_text.chars().take(4000).collect::<String>(),
                "step": step,
            }));
        }

        if finish == "content_filter" {
            last_error = Some("the provider blocked the response (content filter)".into());
            break;
        }

        if outcome.tool_calls.is_empty() {
            if finish == "length" {
                // OpenCode's OutputLimit: the answer was cut off by the output token
                // limit. Keep what was written and ask the model to continue in
                // smaller pieces; after two continuations in a row, fail the step.
                empty_streak = 0;
                length_streak += 1;
                if length_streak >= OUTPUT_LIMIT_STREAK_LIMIT {
                    last_error = Some(
                        "output-limit: the response was still truncated after two output token limit continuations".into(),
                    );
                    break;
                }
                if !raw_text.is_empty() {
                    accumulated_text.push_str(&raw_text);
                    messages.push(json!({ "role": "assistant", "content": raw_text }));
                }
                messages.push(json!({ "role": "user", "content": CONTINUE_AFTER_OUTPUT_LIMIT }));
                continuations.push(json!({ "kind": "output_limit", "step": step }));
                state.bus.publish(
                    "agent.status",
                    json!({ "stage": "continuing", "reason": "output_limit", "step": step }),
                    Some(&session_id),
                    Some(&mission_id),
                );
                continue;
            }
            length_streak = 0;
            if text.is_empty() {
                // OpenCode's EmptyResponse: a bare stop or a tool-calls finish with
                // no tool calls and no text. Ask again; fail after two continuations.
                empty_streak += 1;
                if empty_streak >= EMPTY_RESPONSE_STREAK_LIMIT {
                    last_error = Some(
                        "empty-response: the model returned no action and no answer after two continuations".into(),
                    );
                    break;
                }
                messages.push(json!({ "role": "user", "content": CONTINUE_AFTER_EMPTY_RESPONSE }));
                continuations.push(json!({ "kind": "empty_response", "step": step }));
                state.bus.publish(
                    "agent.status",
                    json!({ "stage": "continuing", "reason": "empty_response", "step": step }),
                    Some(&session_id),
                    Some(&mission_id),
                );
                continue;
            }
            empty_streak = 0;
            if accumulated_text.is_empty() {
                final_text = text;
            } else {
                final_text = format!("{accumulated_text}{raw_text}").trim().to_string();
            }
            break;
        }

        if finish == "length" {
            length_streak += 1;
            if length_streak >= OUTPUT_LIMIT_STREAK_LIMIT {
                last_error = Some(
                    "output-limit: the response was still truncated after two output token limit continuations".into(),
                );
                break;
            }
        } else {
            length_streak = 0;
        }
        empty_streak = 0;

        let assistant_calls: Vec<Value> = outcome
            .tool_calls
            .iter()
            .map(|call| {
                let raw = if call.raw.trim().is_empty() {
                    call.arguments.to_string()
                } else {
                    call.raw.clone()
                };
                json!({
                    "id": call.id,
                    "type": "function",
                    "function": { "name": call.name, "arguments": raw }
                })
            })
            .collect();
        messages.push(json!({
            "role": "assistant",
            "content": if text.is_empty() { Value::Null } else { json!(text) },
            "tool_calls": assistant_calls,
        }));

        let mut stop_loop = false;
        let mut repeat_stop = false;
        for (call_pos, call) in outcome.tool_calls.iter().enumerate() {
            if cancel.load(Ordering::SeqCst) {
                cancelled = true;
                stop_loop = true;
                break;
            }
            let name = call.name.trim().to_string();
            let args = if call.arguments.is_object() { call.arguments.clone() } else { json!({}) };
            let index = steps.len();
            let task_id = format!("{mission_id}-{index}");
            let title = native_title(&text, &name, &args);
            let description = if text.is_empty() {
                summarize_call(&name, &args)
            } else {
                tools::clip(&text, 400)
            };
            let risk = tools::risk_of(&name);

            if last_step {
                let error = LAST_STEP_TOOLS_DISABLED.to_string();
                state.bus.publish(
                    "tool.finished",
                    json!({ "tool": name, "ok": false, "blocked": true, "error": error, "args": args }),
                    Some(&session_id),
                    Some(&mission_id),
                );
                state.bus.publish(
                    "task.updated",
                    json!({
                        "task_id": task_id, "title": title, "description": description, "tool": name,
                        "args": args, "acceptance": "", "status": "failed", "result": "", "error": error, "duration_ms": 0.0
                    }),
                    Some(&session_id),
                    Some(&mission_id),
                );
                state.db.record_tool_call(&task_id, Some(&mission_id), Some(&task_id), Some(&session_id), &name, &args, false, risk, "", Some(&error), 0.0, Some(false));
                messages.push(json!({
                    "role": "tool", "tool_call_id": call.id, "name": name,
                    "content": format!("ERROR: {error}")
                }));
                continue;
            }

            if let Some(kind) = call.input_error {
                // OpenCode settles an unparseable or truncated tool call as an input
                // error and never executes it: the model must reissue the call with
                // complete arguments (and, for length, split large payloads).
                let message = input_failure_message(kind, &call.raw);
                state.bus.publish(
                    "tool.finished",
                    json!({ "tool": name, "ok": false, "blocked": true, "error": message, "args": args }),
                    Some(&session_id),
                    Some(&mission_id),
                );
                state.bus.publish(
                    "task.updated",
                    json!({
                        "task_id": task_id, "title": title, "description": description, "tool": name,
                        "args": args, "acceptance": "", "status": "failed", "result": "", "error": message, "duration_ms": 0.0
                    }),
                    Some(&session_id),
                    Some(&mission_id),
                );
                state.db.record_tool_call(&task_id, Some(&mission_id), Some(&task_id), Some(&session_id), &name, &args, false, risk, "", Some(&message), 0.0, Some(false));
                messages.push(json!({
                    "role": "tool", "tool_call_id": call.id, "name": name,
                    "content": format!("ERROR: {message}")
                }));
                continue;
            }

            let signature = format!("{}:{}", name, json_canonical(&args));
            if let Some((_, previously_ok)) = signatures.iter().find(|(sig, _)| sig == &signature).cloned() {
                let repeats = signatures.iter().filter(|(sig, _)| sig == &signature).count();
                let note = if previously_ok {
                    "You already ran exactly this action and it succeeded. Repeating it changes nothing — take a different step or finish with your report."
                } else {
                    "You already tried exactly this action and it did not succeed. Change the arguments or the approach."
                };
                messages.push(json!({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "name": name,
                    "content": format!("NOT RUN: {note}"),
                }));
                // Count the repeat itself, otherwise a model that keeps reissuing the
                // same call is told "not run" forever and the loop never reaches the cap.
                signatures.push((signature, false));
                if repeats >= 2 {
                    // A stuck model should still finish like a person would: answer
                    // with what it has instead of failing the whole turn with a raw
                    // error. Every unanswered tool call gets a reply so the forced
                    // final step is a valid request.
                    for rest in outcome.tool_calls.iter().skip(call_pos + 1) {
                        messages.push(json!({
                            "role": "tool",
                            "tool_call_id": rest.id,
                            "name": rest.name,
                            "content": "NOT RUN: the agent is finishing with a final answer."
                        }));
                    }
                    max_steps = step + 2;
                    repeat_stop = true;
                    break;
                }
                continue;
            }

            if !tool_names.iter().any(|n| n == &name) {
                messages.push(json!({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "name": name,
                    "content": format!("ERROR: unknown tool '{name}'. Available tools: {}", tool_names.join(", ")),
                }));
                continue;
            }

            let mut approved: Option<bool> = None;
            let current_settings = state.settings.get();
            if tctx.depth > 0 && tools::approval_required(&current_settings, &name) {
                let error = "a subagent cannot ask for approval — choose a different approach or report back".to_string();
                state.bus.publish(
                    "tool.finished",
                    json!({ "tool": name, "ok": false, "blocked": true, "error": error, "args": args }),
                    Some(&session_id),
                    Some(&mission_id),
                );
                state.bus.publish(
                    "task.updated",
                    json!({
                        "task_id": task_id, "title": title, "description": description, "tool": name,
                        "args": args, "acceptance": "", "status": "failed", "result": "", "error": error, "duration_ms": 0.0
                    }),
                    Some(&session_id),
                    Some(&mission_id),
                );
                state.db.record_tool_call(&task_id, Some(&mission_id), Some(&task_id), Some(&session_id), &name, &args, false, risk, "", Some(&error), 0.0, Some(false));
                messages.push(json!({
                    "role": "tool", "tool_call_id": call.id, "name": name,
                    "content": format!("ERROR: {error}.")
                }));
                signatures.push((signature, false));
                continue;
            }
            if tools::approval_required(&current_settings, &name) {
                let summary = summarize_call(&name, &args);
                let timeout_s = current_settings.approval_timeout_s.max(5.0);
                let (approval_id, rx) = state.approvals.request(
                    &state.bus,
                    &name,
                    risk,
                    &args,
                    &summary,
                    Some(&session_id),
                    Some(&mission_id),
                    Some(&task_id),
                    timeout_s,
                );
                let granted = tokio::select! {
                    result = rx => result.unwrap_or(false),
                    _ = tokio::time::sleep(Duration::from_secs_f64(timeout_s)) => {
                        state.approvals.expire(&state.bus, &approval_id);
                        false
                    }
                };
                approved = Some(granted);
                if !granted {
                    let error = "the user did not approve this action".to_string();
                    state.bus.publish(
                        "tool.finished",
                        json!({ "tool": name, "ok": false, "blocked": true, "error": error, "args": args }),
                        Some(&session_id),
                        Some(&mission_id),
                    );
                    state.bus.publish(
                        "task.updated",
                        json!({
                            "task_id": task_id, "title": title, "description": description, "tool": name,
                            "args": args, "acceptance": "", "status": "failed", "result": "", "error": error, "duration_ms": 0.0
                        }),
                        Some(&session_id),
                        Some(&mission_id),
                    );
                    state.db.record_tool_call(&task_id, Some(&mission_id), Some(&task_id), Some(&session_id), &name, &args, false, risk, "", Some(&error), 0.0, approved);
                    messages.push(json!({
                        "role": "tool", "tool_call_id": call.id, "name": name,
                        "content": format!("ERROR: {error}. Do not retry this action; tell the user it was not approved or choose a different approach.")
                    }));
                    signatures.push((signature, false));
                    continue;
                }
            }

            state.bus.publish(
                "tool.started",
                json!({ "tool": name, "args": args, "risk": risk }),
                Some(&session_id),
                Some(&mission_id),
            );
            state.bus.publish(
                "task.updated",
                json!({
                    "task_id": task_id, "title": title, "description": description, "tool": name,
                    "args": args, "acceptance": "", "status": "running", "result": "", "error": null, "duration_ms": 0.0
                }),
                Some(&session_id),
                Some(&mission_id),
            );

            let outcome = tools::execute(&state, &tctx, &name, &args).await;
            let duration_ms = outcome.duration_ms;
            let status = if outcome.ok { "done" } else { "failed" };
            let output_clipped = tools::clip(&outcome.output, MAX_TOOL_OUTPUT);
            let preview: String = outcome.output.chars().take(400).collect();

            state.bus.publish(
                "tool.finished",
                json!({
                    "tool": name,
                    "ok": outcome.ok,
                    "duration_ms": duration_ms,
                    "error": outcome.error,
                    "preview": preview,
                    "artifacts": outcome.artifacts,
                }),
                Some(&session_id),
                Some(&mission_id),
            );
            state.bus.publish(
                "task.updated",
                json!({
                    "task_id": task_id, "title": title, "description": description, "tool": name,
                    "args": args, "acceptance": "", "status": status,
                    "result": tools::clip(&outcome.output, 1200), "error": outcome.error, "duration_ms": duration_ms
                }),
                Some(&session_id),
                Some(&mission_id),
            );
            state.db.record_tool_call(
                &task_id,
                Some(&mission_id),
                Some(&task_id),
                Some(&session_id),
                &name,
                &args,
                outcome.ok,
                risk,
                &tools::clip(&outcome.output, 8000),
                outcome.error.as_deref(),
                duration_ms,
                approved,
            );

            let mut step_entry = json!({
                "title": title,
                "description": description,
                "tool": name,
                "args": args,
                "status": status,
                "result": tools::clip(&outcome.output, 2000),
                "error": outcome.error,
                "duration_ms": duration_ms,
                "attempts": 1,
            });
            if !outcome.artifacts.is_empty() {
                step_entry["artifacts"] = json!(outcome.artifacts);
            }
            steps.push(step_entry);
            tool_calls_made += 1;
            signatures.push((signature, outcome.ok));

            let tool_content = match (&outcome.error, outcome.ok) {
                (_, true) => output_clipped,
                (Some(error), false) => {
                    if outcome.output.trim().is_empty() {
                        format!("ERROR: {error}")
                    } else {
                        format!("ERROR: {error}\n{output_clipped}")
                    }
                }
                (None, false) => format!("ERROR: the tool failed\n{output_clipped}"),
            };
            messages.push(json!({
                "role": "tool",
                "tool_call_id": call.id,
                "name": name,
                "content": tool_content,
            }));
        }
        if stop_loop {
            break;
        }
        if repeat_stop {
            continue;
        }
        if cancel.load(Ordering::SeqCst) {
            cancelled = true;
            break;
        }
    }

    if final_text.trim().is_empty() {
        if last_error.is_none() && !cancelled && !accumulated_text.trim().is_empty() {
            final_text = accumulated_text.trim().to_string();
        } else {
            final_text = fallback_message(persian, cancelled, last_error.as_deref());
        }
    }

    let duration_s = now() - started;
    let artifacts: Vec<Value> = tctx.artifacts.lock().map(|list| list.clone()).unwrap_or_default();
    let mut trace = json!({
        "phases": ["observe", "execute", "answer"],
        "duration_s": (duration_s * 100.0).round() / 100.0,
        "model": model_label,
        "usage": {
            "in": usage_total.prompt_tokens,
            "out": usage_total.completion_tokens,
            "cost_usd": 0.0,
        },
        "reasoning": reasoning_entries,
        "steps": steps,
        "intent": { "kind": if tool_calls_made > 0 { "mission" } else { "chat" }, "goal": tools::clip(&user_text, 300) },
    });
    if !continuations.is_empty() {
        trace["continuations"] = json!(continuations);
    }
    if !artifacts.is_empty() {
        trace["artifacts"] = json!(artifacts.iter().map(|a| json!({
            "id": a["id"], "kind": a["kind"], "label": a["label"], "path": a["path"]
        })).collect::<Vec<_>>());
    }
    let status = if cancelled {
        "cancelled"
    } else if last_error.is_some() && tool_calls_made == 0 && final_text.trim().is_empty() {
        "failed"
    } else if last_error.is_some() {
        "failed"
    } else {
        "completed"
    };
    trace["verdict"] = json!({
        "kind": if status == "completed" { "satisfied" } else { status },
        "reason": last_error.clone().unwrap_or_else(|| if cancelled { "cancelled by the user".into() } else { "the agent finished with an answer".into() }),
        "evidence": steps.iter().map(|s| format!("{} — {}", s["tool"].as_str().unwrap_or(""), s["status"].as_str().unwrap_or(""))).collect::<Vec<_>>(),
    });

    let message = state.db.add_message(
        &session_id,
        "assistant",
        &final_text,
        "",
        Some(&mission_id),
        if model_label.is_empty() { None } else { Some(model_label.as_str()) },
        usage_total.prompt_tokens as i64,
        usage_total.completion_tokens as i64,
        &json!({ "trace": trace }),
    );
    state.db.finish_mission(
        &mission_id,
        status,
        &tools::clip(&final_text, 4000),
        if tool_calls_made > 0 { "mission" } else { "chat" },
        steps.len() as i64,
        tool_calls_made as i64,
        usage_total.prompt_tokens as i64,
        usage_total.completion_tokens as i64,
        last_error.as_deref(),
    );
    state.bus.publish(
        "phase.changed",
        json!({ "phase": "answer" }),
        Some(&session_id),
        Some(&mission_id),
    );
    state.bus.publish(
        "assistant.stored",
        json!({
            "message_id": message.id,
            "text": final_text,
            "model": message.model,
            "tokens_in": message.tokens_in,
            "tokens_out": message.tokens_out,
            "created_at": message.created_at,
            "trace": trace,
        }),
        Some(&session_id),
        Some(&mission_id),
    );
    state.bus.publish(
        "mission.finished",
        json!({
            "status": status,
            "error": last_error,
            "verdict": trace["verdict"],
            "tool_calls": tool_calls_made,
            "duration_s": duration_s,
        }),
        Some(&session_id),
        Some(&mission_id),
    );
    state.bus.publish(
        "turn.finished",
        json!({ "ok": status == "completed", "error": last_error, "duration_s": (duration_s * 100.0).round() / 100.0 }),
        Some(&session_id),
        Some(&mission_id),
    );

    {
        let mut turns = state.turns.lock().await;
        turns.remove(&session_id);
        let mut by_mission = state.cancel_by_mission.lock().await;
        by_mission.remove(&mission_id);
    }

    json!({
        "session_id": session_id,
        "mission_id": mission_id,
        "text": final_text,
        "ok": status == "completed",
        "status": status,
        "error": last_error,
        "duration_s": duration_s,
        "tokens_in": usage_total.prompt_tokens,
        "tokens_out": usage_total.completion_tokens,
        "model": model_label,
        "reasoning": trace["reasoning"],
        "steps": trace["steps"],
        "artifacts": trace["artifacts"],
        "verdict": trace["verdict"],
        "intent": trace["intent"],
    })
}

/// Type-erased entry point for the `subagent` tool: a child turn runs inside a
/// tool call, so the recursion goes through a boxed future instead of an
/// infinitely sized one.
pub fn run_turn_boxed(
    state: Arc<AppState>,
    session_id: String,
    user_text: String,
    attachment_ids: Vec<String>,
    cwd: Option<String>,
    depth: u32,
) -> std::pin::Pin<Box<dyn std::future::Future<Output = Value> + Send>> {
    Box::pin(run_turn(state, session_id, user_text, attachment_ids, cwd, depth))
}

/// Tiny helper so tests and the CLI can run a one-shot turn without HTTP.
pub async fn run_single_turn(state: Arc<AppState>, text: &str, session_id: Option<&str>) -> Value {
    let title: String = text.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(60).collect();
    let session = state.db.ensure_session(session_id, &title);
    run_turn(state, session.id, text.to_string(), Vec::new(), None, 0).await
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::llm::ToolInputError;

    #[test]
    fn input_failure_message_matches_opencode_for_length() {
        let raw = "{\"path\":\"index.html\",\"content\":\"<!DOCTYPE html>";
        let message = input_failure_message(ToolInputError::Length, raw);
        assert!(message.contains("output token limit (stop reason: length)"));
        assert!(message.contains("Break large payloads into smaller tool calls"));
        assert!(message.contains("Input excerpt"));
        assert!(!message.contains("[truncated]"));
    }

    #[test]
    fn input_failure_message_truncates_long_excerpts() {
        let raw = "x".repeat(INPUT_EXCERPT_LIMIT + 50);
        let message = input_failure_message(ToolInputError::Malformed, &raw);
        assert!(message.contains("[truncated]"));
        assert!(message.contains(&format!("of {} characters", raw.chars().count())));
        assert!(message.contains(&format!("first {INPUT_EXCERPT_LIMIT} of")));
    }

    #[test]
    fn input_failure_message_handles_empty_raw() {
        let message = input_failure_message(ToolInputError::Length, "");
        assert_eq!(message, ToolInputError::Length.message());
    }

    #[test]
    fn continuation_prompts_match_opencode() {
        assert!(CONTINUE_AFTER_OUTPUT_LIMIT.contains("output token limit (stop reason: length)"));
        assert!(CONTINUE_AFTER_OUTPUT_LIMIT.contains("Do not apologize, recap, or repeat yourself"));
        assert!(CONTINUE_AFTER_EMPTY_RESPONSE.contains("no visible output"));
        assert!(MAX_STEPS_PROMPT.contains("last step"));
        assert_eq!(OUTPUT_LIMIT_STREAK_LIMIT, 3);
        assert_eq!(EMPTY_RESPONSE_STREAK_LIMIT, 3);
    }
}
