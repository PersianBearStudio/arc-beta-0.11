//! OpenAI-compatible streaming client with the same provider chain, reasoning
//! extraction and fallback behaviour the Python manager had — implemented
//! directly on HTTP, no SDK in between.

use crate::bus::EventBus;
use crate::config::{AppSettings, ModelCfg, ProviderCfg};
use futures_util::StreamExt;
use serde_json::{json, Value};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

pub const FIRST_TOKEN_TIMEOUT_S: u64 = 50;
pub const HEADERS_TIMEOUT_S: u64 = 60;
pub const IDLE_TIMEOUT_S: u64 = 90;
pub const TOTAL_TIMEOUT_S: u64 = 900;

#[derive(Clone, Debug, Default)]
pub struct Usage {
    pub prompt_tokens: u32,
    pub completion_tokens: u32,
}

/// Why a streamed tool call's arguments could not be used. Mirrors OpenCode's
/// `tool.input-json` / `tool.input-incomplete` states: a call with an input
/// error is never executed — the model is told to reissue it with complete
/// arguments instead (and, for `Length`, to break large payloads into smaller
/// tool calls).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ToolInputError {
    Malformed,
    Length,
    Incomplete,
}

impl ToolInputError {
    pub fn kind(&self) -> &'static str {
        match self {
            ToolInputError::Malformed => "tool.input-json",
            ToolInputError::Length | ToolInputError::Incomplete => "tool.input-incomplete",
        }
    }

    pub fn message(&self) -> &'static str {
        match self {
            ToolInputError::Malformed => {
                "The tool input could not be parsed as JSON, so the call was not executed. Reissue the call with valid JSON arguments."
            }
            ToolInputError::Length => {
                "The tool call was not executed because the output token limit (stop reason: length) was reached before you could complete the arguments. Break large payloads into smaller tool calls and reissue the call with complete arguments."
            }
            ToolInputError::Incomplete => {
                "Tool call arguments were not completed and were not executed. Reissue the call with complete arguments."
            }
        }
    }
}

#[derive(Clone, Debug)]
pub struct ToolCall {
    pub id: String,
    pub name: String,
    pub arguments: Value,
    pub raw: String,
    pub input_error: Option<ToolInputError>,
}

#[derive(Clone, Debug, Default)]
pub struct LlmOutcome {
    pub text: String,
    pub reasoning: String,
    pub tool_calls: Vec<ToolCall>,
    pub usage: Usage,
    pub model: String,
    pub provider: String,
    pub finish_reason: String,
}

#[derive(Debug)]
pub enum LlmError {
    Cancelled,
    Failed(String),
}

impl std::fmt::Display for LlmError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            LlmError::Cancelled => write!(f, "cancelled"),
            LlmError::Failed(message) => write!(f, "{message}"),
        }
    }
}

#[derive(Debug)]
enum AttemptFailure {
    Cancelled,
    Retryable { message: String, retry_after: Option<f64> },
    Fatal(String),
}

fn is_retryable_status(status: u16) -> bool {
    matches!(status, 408 | 409 | 425 | 429 | 500 | 502 | 503 | 504 | 529)
}

fn retry_after_seconds(headers: &reqwest::header::HeaderMap) -> Option<f64> {
    let raw = headers.get("retry-after")?.to_str().ok()?.trim();
    let seconds = raw.parse::<f64>().ok()?;
    if seconds.is_finite() && seconds >= 0.0 {
        Some(seconds)
    } else {
        None
    }
}

fn retry_delay_s(retries: u32, retry_after: Option<f64>) -> f64 {
    if let Some(after) = retry_after {
        return after.clamp(0.5, 30.0);
    }
    (1.5 * 2f64.powi(retries.saturating_sub(1).min(4) as i32)).min(10.0)
}

fn wants_smaller_max_tokens(status: u16, body: &str) -> bool {
    if status != 400 && status != 422 {
        return false;
    }
    let lower = body.to_lowercase();
    let mentions = lower.contains("max_tokens")
        || lower.contains("max_completion_tokens")
        || lower.contains("max_output_tokens")
        || lower.contains("max tokens");
    let size_hint = lower.contains("large")
        || lower.contains("exceed")
        || lower.contains("less than")
        || lower.contains("at most")
        || lower.contains("maximum")
        || lower.contains("invalid")
        || lower.contains("must be")
        || lower.contains("range");
    mentions && size_hint
}

pub struct LlmClient {
    http: reqwest::Client,
    pub settings: Arc<AppSettings>,
    pub bus: Arc<EventBus>,
}

fn reasoning_from(value: &Value) -> String {
    for key in ["reasoning_content", "reasoning", "thinking"] {
        if let Some(text) = value.get(key).and_then(|v| v.as_str()) {
            if !text.is_empty() {
                return text.to_string();
            }
        }
    }
    if let Some(items) = value.get("reasoning_details").and_then(|v| v.as_array()) {
        let joined: String = items
            .iter()
            .filter_map(|item| item.get("text").and_then(|t| t.as_str()))
            .collect();
        return joined;
    }
    String::new()
}

pub fn parse_arguments(raw: &str) -> Value {
    if raw.trim().is_empty() {
        return json!({});
    }
    serde_json::from_str(raw).unwrap_or_else(|_| json!({}))
}

/// Parse a streamed tool call's arguments the way OpenCode settles tool input:
/// a call that cannot be decoded is never executed; the finish reason tells
/// invalid JSON (`Malformed`) apart from arguments cut off by the output token
/// limit (`Length`), and a call whose arguments never arrived is `Incomplete`.
pub fn parse_tool_arguments(raw: &str, finish_reason: &str) -> (Value, Option<ToolInputError>) {
    let truncated = finish_reason == "length";
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        if truncated {
            return (json!({}), Some(ToolInputError::Length));
        }
        return (json!({}), None);
    }
    match serde_json::from_str::<Value>(trimmed) {
        Ok(Value::Object(map)) => (Value::Object(map), None),
        Ok(_) => {
            let kind = if truncated {
                ToolInputError::Length
            } else {
                ToolInputError::Malformed
            };
            (json!({}), Some(kind))
        }
        Err(_) => {
            let kind = if truncated {
                ToolInputError::Length
            } else {
                ToolInputError::Malformed
            };
            (json!({}), Some(kind))
        }
    }
}

/// OpenCode's output-limit policy: the model's configured output limit, fitted
/// to the room the prompt leaves inside its context window. Never asks for
/// less than 1,024 tokens; falls back to 32,000 when the model has no limit.
pub const OUTPUT_TOKEN_FALLBACK: u32 = 32_000;
pub const OUTPUT_TOKEN_MAX: u32 = 256_000;
pub const OUTPUT_TOKEN_MIN: u32 = 1_024;
const ESTIMATE_ERROR: f64 = 0.15;
const WINDOW_HEADROOM: f64 = 0.01;

pub fn output_limit(model: &ModelCfg, input_chars: usize) -> u32 {
    let requested = {
        let configured = if model.max_output_tokens > 0 {
            model.max_output_tokens
        } else {
            OUTPUT_TOKEN_FALLBACK
        };
        configured.min(OUTPUT_TOKEN_MAX)
    };
    if model.context_window == 0 {
        return requested;
    }
    let estimated_input_tokens = (input_chars as f64 / 4.0).ceil();
    let room = (model.context_window as f64 * (1.0 - WINDOW_HEADROOM)).floor()
        - (estimated_input_tokens * (1.0 + ESTIMATE_ERROR)).ceil();
    requested.min(room.max(OUTPUT_TOKEN_MIN as f64) as u32)
}

fn estimate_input_chars(messages: &[Value], tools: Option<&[Value]>) -> usize {
    let messages_len: usize = messages.iter().map(|m| m.to_string().len()).sum();
    let tools_len: usize = tools.map(|t| json!(t).to_string().len()).unwrap_or(0);
    messages_len + tools_len
}

fn flatten_extra(payload: &mut serde_json::Map<String, Value>, extra: &Value) {
    if let Some(table) = extra.as_object() {
        for (key, value) in table {
            if key == "extra_body" {
                continue;
            }
            payload.insert(key.clone(), value.clone());
        }
    }
}

pub fn tool_specs_to_openai(tools: &[Value]) -> Vec<Value> {
    tools
        .iter()
        .map(|tool| {
            json!({
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool["description"],
                    "parameters": tool["parameters"],
                }
            })
        })
        .collect()
}

impl LlmClient {
    pub fn new(settings: Arc<AppSettings>, bus: Arc<EventBus>) -> Self {
        let http = reqwest::Client::builder()
            .connect_timeout(Duration::from_secs(20))
            .pool_max_idle_per_host(8)
            .user_agent("ARC/1.0 (+native agent core)")
            .build()
            .unwrap_or_else(|_| reqwest::Client::new());
        Self { http, settings, bus }
    }

    fn build_payload(
        &self,
        provider: &ProviderCfg,
        model: &ModelCfg,
        messages: &[Value],
        tools: Option<&[Value]>,
        max_tokens: u32,
        temperature: f32,
        stream: bool,
        dropped: &[String],
    ) -> Value {
        let mut payload = serde_json::Map::new();
        payload.insert("model".into(), json!(model.id));
        payload.insert("messages".into(), json!(messages));
        payload.insert("temperature".into(), json!(temperature));
        let max_key = if dropped.iter().any(|d| d == "max_completion_tokens") {
            "max_completion_tokens"
        } else {
            "max_tokens"
        };
        payload.insert(max_key.into(), json!(max_tokens));
        if let Some(tools) = tools {
            if !tools.is_empty() && !dropped.iter().any(|d| d == "tools") {
                payload.insert("tools".into(), json!(tools));
                payload.insert("tool_choice".into(), json!("auto"));
            }
        }

        let effort = model
            .reasoning_effort
            .clone()
            .or_else(|| provider.reasoning_effort.clone());
        if let Some(effort) = effort {
            let effort = effort.to_lowercase();
            if matches!(effort.as_str(), "none" | "low" | "high") && !dropped.iter().any(|d| d == "reasoning_effort") {
                payload.insert("reasoning_effort".into(), json!(effort));
            }
        }

        if let Some(extra) = &model.extra_body {
            flatten_extra(&mut payload, extra);
        }
        if let Some(extra) = &provider.extra_body {
            flatten_extra(&mut payload, extra);
        }
        let effort_none = payload
            .get("reasoning_effort")
            .and_then(|v| v.as_str())
            .map(|v| v == "none")
            .unwrap_or(false);
        if effort_none {
            if let Some(kwargs) = payload.get("chat_template_kwargs").cloned() {
                if let Some(mut map) = kwargs.as_object().cloned() {
                    map.insert("enable_thinking".into(), json!(false));
                    payload.insert("chat_template_kwargs".into(), Value::Object(map));
                }
            }
        }

        if stream {
            payload.insert("stream".into(), json!(true));
            payload.insert("stream_options".into(), json!({ "include_usage": true }));
        }
        Value::Object(payload)
    }

    fn error_hint(status: u16, body: &str) -> String {
        let trimmed: String = body.chars().take(300).collect();
        match status {
            401 | 403 => format!("authentication failed ({status}) {trimmed}"),
            404 => format!("model or route not found ({status}) {trimmed}"),
            429 => format!("rate limited {trimmed}"),
            s if s >= 500 => format!("upstream error ({status}) {trimmed}"),
            _ => format!("request rejected ({status}) {trimmed}"),
        }
    }

    fn adapt_drop(status: u16, body: &str, dropped: &mut Vec<String>) -> bool {
        if status != 400 && status != 422 {
            return false;
        }
        let lower = body.to_lowercase();
        if (lower.contains("reasoning_effort") || lower.contains("reasoning effort"))
            && !dropped.iter().any(|d| d == "reasoning_effort")
        {
            dropped.push("reasoning_effort".into());
            return true;
        }
        if lower.contains("max_completion_tokens") && !dropped.iter().any(|d| d == "max_completion_tokens") {
            dropped.push("max_completion_tokens".into());
            return true;
        }
        for field in ["temperature", "top_p", "tool_choice"] {
            if lower.contains(&field.replace('_', " ")) && !dropped.iter().any(|d| d == &field.to_string()) {
                dropped.push(field.to_string());
                return true;
            }
        }
        if (lower.contains("tools") || lower.contains("function calling"))
            && (lower.contains("not supported") || lower.contains("unsupported"))
            && !dropped.iter().any(|d| d == "tools")
        {
            dropped.push("tools".into());
            return true;
        }
        false
    }

    /// Stream one completion from the first candidate that answers. With
    /// `max_tokens: None` each candidate gets its own output limit fitted to its
    /// configured window (OpenCode's `outputLimit`).
    #[allow(clippy::too_many_arguments)]
    pub async fn stream(
        &self,
        role: &str,
        messages: &[Value],
        tools: Option<&[Value]>,
        max_tokens: Option<u32>,
        temperature: f32,
        need_vision: bool,
        cancel: Option<&Arc<AtomicBool>>,
        on_status: &mut (dyn FnMut(Value) + Send),
        on_reasoning: &mut (dyn FnMut(&str) + Send),
        on_text: &mut (dyn FnMut(&str) + Send),
        on_tool: &mut (dyn FnMut(u64, &str, &str) + Send),
    ) -> Result<LlmOutcome, LlmError> {
        let settings = self.settings.get();
        let need_tools = tools.map(|t| !t.is_empty()).unwrap_or(false);
        let candidates = settings.candidates(role, need_tools, need_vision);
        let input_chars = estimate_input_chars(messages, tools);
        if candidates.is_empty() {
            return Err(LlmError::Failed(format!(
                "no model is configured for the '{role}' role — check config/arc.toml"
            )));
        }
        on_status(json!({
            "stage": "preparing",
            "role": role,
            "tools": tools.map(|t| t.len()).unwrap_or(0),
            "candidates": candidates
                .iter()
                .map(|(p, m)| format!("{}/{}", p.id, m.id))
                .collect::<Vec<_>>(),
        }));
        let mut last_error = String::new();
        println!(
            "[llm] role={role} candidates={:?}",
            candidates
                .iter()
                .map(|(p, m)| format!("{}/{}", p.id, m.id))
                .collect::<Vec<_>>()
        );
        for (index, (provider, model)) in candidates.iter().enumerate() {
            if let Some(flag) = cancel {
                if flag.load(Ordering::SeqCst) {
                    return Err(LlmError::Cancelled);
                }
            }
            if provider.api_key.is_empty() {
                last_error = format!(
                    "{}: no API key (set {} in .env)",
                    provider.id, provider.api_key_env
                );
                continue;
            }
            let reference = format!("{}/{}", provider.id, model.id);
            self.bus.publish(
                "model.selected",
                json!({ "provider": provider.id, "model": model.id, "ref": reference, "role": role }),
                None,
                None,
            );
            match self
                .stream_from(
                    provider,
                    model,
                    messages,
                    tools,
                    max_tokens,
                    input_chars,
                    temperature,
                    cancel,
                    &mut *on_status,
                    on_reasoning,
                    on_text,
                    on_tool,
                )
                .await
            {
                Ok(outcome) => {
                    let empty = outcome.text.trim().is_empty()
                        && outcome.tool_calls.is_empty()
                        && outcome.finish_reason != "length";
                    if empty {
                        last_error = format!("{reference}: the model returned an empty answer");
                    } else {
                        return Ok(outcome);
                    }
                }
                Err(LlmError::Cancelled) => return Err(LlmError::Cancelled),
                Err(LlmError::Failed(error)) => {
                    last_error = format!("{reference}: {error}");
                }
            }
            if let Some((next_provider, next_model)) = candidates.get(index + 1) {
                let next_ref = format!("{}/{}", next_provider.id, next_model.id);
                self.bus.publish(
                    "model.fallback",
                    json!({
                        "from": reference,
                        "to": next_ref,
                        "error": last_error,
                        "role": role,
                    }),
                    None,
                    None,
                );
                on_status(json!({
                    "stage": "fallback",
                    "from": reference,
                    "to": next_ref,
                    "reason": last_error,
                    "role": role,
                }));
            }
        }
        self.bus.publish("model.error", json!({ "errors": last_error, "role": role }), None, None);
        on_status(json!({ "stage": "error", "error": last_error, "role": role }));
        Err(LlmError::Failed(last_error))
    }

    #[allow(clippy::too_many_arguments)]
    async fn stream_from(
        &self,
        provider: &ProviderCfg,
        model: &ModelCfg,
        messages: &[Value],
        tools: Option<&[Value]>,
        max_tokens: Option<u32>,
        input_chars: usize,
        temperature: f32,
        cancel: Option<&Arc<AtomicBool>>,
        on_status: &mut (dyn FnMut(Value) + Send),
        on_reasoning: &mut (dyn FnMut(&str) + Send),
        on_text: &mut (dyn FnMut(&str) + Send),
        on_tool: &mut (dyn FnMut(u64, &str, &str) + Send),
    ) -> Result<LlmOutcome, LlmError> {
        let url = format!("{}/chat/completions", provider.base_url);
        let reference = format!("{}/{}", provider.id, model.id);
        let tool_count = tools.map(|t| t.len()).unwrap_or(0);
        let mut dropped: Vec<String> = Vec::new();
        let mut max_tokens = max_tokens.unwrap_or_else(|| output_limit(model, input_chars));
        let max_retries = provider.max_retries.min(10);
        let mut retries = 0u32;
        let mut attempt = 0u32;
        loop {
            attempt += 1;
            let mut adapted = 0u32;
            let result: Result<LlmOutcome, AttemptFailure> = async {
                loop {
                    let payload = self.build_payload(provider, model, messages, tools, max_tokens, temperature, true, &dropped);
                    if let Ok(path) = std::env::var("ARC_DUMP_PAYLOAD") {
                        let _ = std::fs::write(path, payload.to_string());
                    }
                    let payload_bytes = payload.to_string().len();
                    println!(
                        "[llm] POST {} model={} payload={}B tools={} max_tokens={} attempt={} effort={} thinking={}",
                        url,
                        model.id,
                        payload_bytes,
                        tools.map(|t| t.len()).unwrap_or(0),
                        max_tokens,
                        attempt,
                        payload.get("reasoning_effort").and_then(|v| v.as_str()).unwrap_or("-"),
                        payload
                            .get("chat_template_kwargs")
                            .and_then(|v| v.get("enable_thinking"))
                            .and_then(|v| v.as_bool())
                            .map(|v| v.to_string())
                            .unwrap_or_else(|| "-".into())
                    );
                    let send_started = tokio::time::Instant::now();
                    on_status(json!({
                        "stage": "connecting",
                        "provider": provider.id,
                        "model": model.id,
                        "ref": reference,
                        "attempt": attempt,
                        "tools": tool_count,
                        "payload_bytes": payload_bytes,
                    }));
                    let request = self
                        .http
                        .post(&url)
                        .bearer_auth(&provider.api_key)
                        .header("Accept", "text/event-stream")
                        .json(&payload)
                        .send();
                    tokio::pin!(request);
                    let headers_deadline = tokio::time::Instant::now() + Duration::from_secs(HEADERS_TIMEOUT_S);
                    let mut last_beat = tokio::time::Instant::now();
                    let response = loop {
                        tokio::select! {
                            result = &mut request => match result {
                                Ok(response) => break response,
                                Err(error) => {
                                    println!("[llm] send failed after {:.1}s: {error}", send_started.elapsed().as_secs_f64());
                                    return Err(AttemptFailure::Retryable {
                                        message: format!("connection failed: {error}"),
                                        retry_after: None,
                                    });
                                }
                            },
                            _ = tokio::time::sleep(Duration::from_millis(250)) => {
                                if let Some(flag) = cancel {
                                    if flag.load(Ordering::SeqCst) {
                                        return Err(AttemptFailure::Cancelled);
                                    }
                                }
                                if tokio::time::Instant::now() >= headers_deadline {
                                    println!("[llm] no response headers within {HEADERS_TIMEOUT_S}s");
                                    return Err(AttemptFailure::Retryable {
                                        message: format!(
                                            "no response within {HEADERS_TIMEOUT_S}s (the endpoint did not start answering)"
                                        ),
                                        retry_after: None,
                                    });
                                }
                                if last_beat.elapsed() >= Duration::from_secs(1) {
                                    last_beat = tokio::time::Instant::now();
                                    on_status(json!({
                                        "stage": "connecting",
                                        "provider": provider.id,
                                        "model": model.id,
                                        "ref": reference,
                                        "attempt": attempt,
                                        "elapsed_s": send_started.elapsed().as_secs_f64(),
                                    }));
                                }
                            }
                        }
                    };
                    println!(
                        "[llm] status={} headers in {:.1}s",
                        response.status().as_u16(),
                        send_started.elapsed().as_secs_f64()
                    );

                    let status = response.status();
                    if !status.is_success() {
                        let retry_after = retry_after_seconds(response.headers());
                        let body = response.text().await.unwrap_or_default();
                        if adapted < 3 && Self::adapt_drop(status.as_u16(), &body, &mut dropped) {
                            adapted += 1;
                            on_status(json!({
                                "stage": "retrying",
                                "provider": provider.id,
                                "model": model.id,
                                "ref": reference,
                                "attempt": attempt,
                                "detail": Self::error_hint(status.as_u16(), &body),
                            }));
                            continue;
                        }
                        if adapted < 4 && wants_smaller_max_tokens(status.as_u16(), &body) && max_tokens > 4096 {
                            max_tokens = (max_tokens / 2).max(4096);
                            adapted += 1;
                            println!("[llm] max_tokens rejected by the endpoint; retrying with {max_tokens}");
                            on_status(json!({
                                "stage": "retrying",
                                "provider": provider.id,
                                "model": model.id,
                                "ref": reference,
                                "attempt": attempt,
                                "detail": format!("max_tokens reduced to {max_tokens}"),
                            }));
                            continue;
                        }
                        let message = Self::error_hint(status.as_u16(), &body);
                        if is_retryable_status(status.as_u16()) {
                            return Err(AttemptFailure::Retryable { message, retry_after });
                        }
                        return Err(AttemptFailure::Fatal(message));
                    }
                    on_status(json!({
                        "stage": "waiting",
                        "provider": provider.id,
                        "model": model.id,
                        "ref": reference,
                        "attempt": attempt,
                        "elapsed_s": send_started.elapsed().as_secs_f64(),
                    }));

                    let mut outcome = LlmOutcome {
                        model: model.id.clone(),
                        provider: provider.id.clone(),
                        ..Default::default()
                    };
                    let mut slots: std::collections::BTreeMap<u64, (String, String, String)> = Default::default();
                    let mut buffer = String::new();
                    let mut stream = response.bytes_stream();
                    let started = tokio::time::Instant::now();
                    let mut first = true;
                    let mut done = false;
                    let mut last_beat = tokio::time::Instant::now();
                    let mut saw_reasoning = false;
                    let mut saw_text = false;
                    let mut output_started = false;
                    let mut announced_tools: std::collections::HashSet<u64> = Default::default();
                    while !done {
                        if let Some(flag) = cancel {
                            if flag.load(Ordering::SeqCst) {
                                return Err(AttemptFailure::Cancelled);
                            }
                        }
                        if started.elapsed() > Duration::from_secs(TOTAL_TIMEOUT_S) {
                            if !output_started {
                                return Err(AttemptFailure::Retryable {
                                    message: "the model call timed out".into(),
                                    retry_after: None,
                                });
                            }
                            break;
                        }
                        let wait = if first { FIRST_TOKEN_TIMEOUT_S } else { IDLE_TIMEOUT_S };
                        let deadline = tokio::time::Instant::now() + Duration::from_secs(wait);
                        enum Next {
                            Bytes(Vec<u8>),
                            Error(String),
                            End,
                            Timeout,
                        }
                        let next = loop {
                            if let Some(flag) = cancel {
                                if flag.load(Ordering::SeqCst) {
                                    return Err(AttemptFailure::Cancelled);
                                }
                            }
                            let now = tokio::time::Instant::now();
                            if now >= deadline {
                                break Next::Timeout;
                            }
                            let slice = (deadline - now).min(Duration::from_millis(200));
                            match tokio::time::timeout(slice, stream.next()).await {
                                Ok(Some(Ok(bytes))) => break Next::Bytes(bytes.to_vec()),
                                Ok(Some(Err(error))) => break Next::Error(error.to_string()),
                                Ok(None) => break Next::End,
                                Err(_) => {
                                    if last_beat.elapsed() >= Duration::from_secs(1) {
                                        last_beat = tokio::time::Instant::now();
                                        let stage = if first {
                                            "waiting"
                                        } else if !outcome.text.is_empty() {
                                            "writing"
                                        } else if !outcome.reasoning.is_empty() {
                                            "thinking"
                                        } else {
                                            "waiting"
                                        };
                                        on_status(json!({
                                            "stage": stage,
                                            "provider": provider.id,
                                            "model": model.id,
                                            "ref": reference,
                                            "attempt": attempt,
                                            "elapsed_s": started.elapsed().as_secs_f64(),
                                        }));
                                    }
                                    continue;
                                }
                            }
                        };
                        let chunk = match next {
                            Next::Bytes(bytes) => bytes,
                            Next::Error(error) => {
                                if !output_started {
                                    return Err(AttemptFailure::Retryable {
                                        message: format!("stream failed: {error}"),
                                        retry_after: None,
                                    });
                                }
                                println!("[llm] stream error after output started: {error}");
                                break;
                            }
                            Next::End => break,
                            Next::Timeout => {
                                println!(
                                    "[llm] stream stalled for {wait}s (text={}B reasoning={}B)",
                                    outcome.text.len(),
                                    outcome.reasoning.len()
                                );
                                if !output_started {
                                    return Err(AttemptFailure::Retryable {
                                        message: format!("no response within {wait}s"),
                                        retry_after: None,
                                    });
                                }
                                break;
                            }
                        };
                        if first {
                            println!(
                                "[llm] first chunk after {:.1}s ({}B)",
                                started.elapsed().as_secs_f64(),
                                chunk.len()
                            );
                        }
                        first = false;
                        buffer.push_str(&String::from_utf8_lossy(&chunk));
                        while let Some(position) = buffer.find('\n') {
                            let line: String = buffer.drain(..=position).collect();
                            let line = line.trim();
                            if line.is_empty() || !line.starts_with("data:") {
                                continue;
                            }
                            let data = line[5..].trim();
                            if data.is_empty() {
                                continue;
                            }
                            if data == "[DONE]" {
                                done = true;
                                break;
                            }
                            let Ok(event) = serde_json::from_str::<Value>(data) else {
                                continue;
                            };
                            if outcome.model.is_empty() {
                                if let Some(name) = event.get("model").and_then(|v| v.as_str()) {
                                    if !name.is_empty() {
                                        outcome.model = name.to_string();
                                    }
                                }
                            }
                            if let Some(usage) = event.get("usage") {
                                if !usage.is_null() {
                                    outcome.usage = Usage {
                                        prompt_tokens: usage
                                            .get("prompt_tokens")
                                            .and_then(|v| v.as_u64())
                                            .unwrap_or(0) as u32,
                                        completion_tokens: usage
                                            .get("completion_tokens")
                                            .and_then(|v| v.as_u64())
                                            .unwrap_or(0) as u32,
                                    };
                                }
                            }
                            let Some(choice) = event.get("choices").and_then(|v| v.as_array()).and_then(|a| a.first())
                            else {
                                continue;
                            };
                            if let Some(reason) = choice.get("finish_reason").and_then(|v| v.as_str()) {
                                if !reason.is_empty() {
                                    outcome.finish_reason = reason.to_string();
                                }
                            }
                            let delta = choice.get("delta").cloned().unwrap_or(Value::Null);
                            let reasoning = reasoning_from(&delta);
                            if !reasoning.is_empty() {
                                output_started = true;
                                if !saw_reasoning {
                                    saw_reasoning = true;
                                    on_status(json!({
                                        "stage": "thinking",
                                        "provider": provider.id,
                                        "model": model.id,
                                        "ref": reference,
                                        "attempt": attempt,
                                        "first_token_s": started.elapsed().as_secs_f64(),
                                    }));
                                }
                                outcome.reasoning.push_str(&reasoning);
                                on_reasoning(&reasoning);
                            }
                            if let Some(text) = delta.get("content").and_then(|v| v.as_str()) {
                                if !text.is_empty() {
                                    output_started = true;
                                    if !saw_text {
                                        saw_text = true;
                                        on_status(json!({
                                            "stage": "writing",
                                            "provider": provider.id,
                                            "model": model.id,
                                            "ref": reference,
                                            "attempt": attempt,
                                            "first_token_s": started.elapsed().as_secs_f64(),
                                        }));
                                    }
                                    outcome.text.push_str(text);
                                    on_text(text);
                                }
                            }
                            if let Some(calls) = delta.get("tool_calls").and_then(|v| v.as_array()) {
                                for fragment in calls {
                                    output_started = true;
                                    let index = fragment.get("index").and_then(|v| v.as_u64()).unwrap_or(0);
                                    let slot = slots.entry(index).or_default();
                                    if let Some(id) = fragment.get("id").and_then(|v| v.as_str()) {
                                        if !id.is_empty() {
                                            slot.0 = id.to_string();
                                        }
                                    }
                                    if let Some(function) = fragment.get("function") {
                                        if let Some(name) = function.get("name").and_then(|v| v.as_str()) {
                                            if !name.is_empty() {
                                                slot.1 = name.to_string();
                                            }
                                        }
                                        if let Some(args) = function.get("arguments").and_then(|v| v.as_str()) {
                                            slot.2.push_str(args);
                                        }
                                    }
                                    if !slot.1.is_empty() {
                                        on_tool(index, &slot.1, &slot.2);
                                        if announced_tools.insert(index) {
                                            on_status(json!({
                                                "stage": "tool_call",
                                                "provider": provider.id,
                                                "model": model.id,
                                                "ref": reference,
                                                "tool": slot.1.clone(),
                                                "attempt": attempt,
                                                "elapsed_s": started.elapsed().as_secs_f64(),
                                            }));
                                        }
                                    }
                                }
                            }
                        }
                    }
                    for (index, (id, name, raw)) in slots {
                        if name.is_empty() {
                            continue;
                        }
                        let (arguments, input_error) = parse_tool_arguments(&raw, &outcome.finish_reason);
                        outcome.tool_calls.push(ToolCall {
                            id: if id.is_empty() { format!("call_{index}") } else { id },
                            name,
                            arguments,
                            raw,
                            input_error,
                        });
                    }
                    println!(
                        "[llm] done model={} in {:.1}s text={}B reasoning={}B tool_calls={} finish={}",
                        outcome.model,
                        started.elapsed().as_secs_f64(),
                        outcome.text.len(),
                        outcome.reasoning.len(),
                        outcome.tool_calls.len(),
                        outcome.finish_reason
                    );
                    return Ok(outcome);
                }
            }
            .await;
            match result {
                Ok(outcome) => return Ok(outcome),
                Err(AttemptFailure::Cancelled) => return Err(LlmError::Cancelled),
                Err(AttemptFailure::Fatal(message)) => return Err(LlmError::Failed(message)),
                Err(AttemptFailure::Retryable { message, retry_after }) => {
                    if retries >= max_retries {
                        return Err(LlmError::Failed(message));
                    }
                    retries += 1;
                    let delay = retry_delay_s(retries, retry_after);
                    println!("[llm] retry {retries}/{max_retries} in {delay:.1}s: {message}");
                    on_status(json!({
                        "stage": "retrying",
                        "provider": provider.id,
                        "model": model.id,
                        "ref": reference,
                        "attempt": attempt + 1,
                        "delay_s": delay,
                        "detail": message,
                    }));
                    self.bus.publish(
                        "model.retry",
                        json!({
                            "provider": provider.id,
                            "model": model.id,
                            "ref": reference,
                            "attempt": attempt + 1,
                            "delay_s": delay,
                            "error": message,
                        }),
                        None,
                        None,
                    );
                    Self::pause_before_retry(cancel, delay).await?;
                }
            }
        }
    }

    async fn pause_before_retry(cancel: Option<&Arc<AtomicBool>>, delay_s: f64) -> Result<(), LlmError> {
        let deadline = tokio::time::Instant::now() + Duration::from_secs_f64(delay_s.max(0.0));
        loop {
            if let Some(flag) = cancel {
                if flag.load(Ordering::SeqCst) {
                    return Err(LlmError::Cancelled);
                }
            }
            let now = tokio::time::Instant::now();
            if now >= deadline {
                return Ok(());
            }
            let slice = (deadline - now).min(Duration::from_millis(100));
            tokio::time::sleep(slice).await;
        }
    }

    /// One non-streaming completion (vision questions, small helper calls).
    pub async fn complete(
        &self,
        role: &str,
        messages: &[Value],
        max_tokens: u32,
        temperature: f32,
        need_vision: bool,
    ) -> Result<LlmOutcome, LlmError> {
        let settings = self.settings.get();
        let candidates = settings.candidates(role, false, need_vision);
        if candidates.is_empty() {
            return Err(LlmError::Failed(format!("no model is configured for the '{role}' role")));
        }
        let mut last_error = String::new();
        for (provider, model) in candidates {
            if provider.api_key.is_empty() {
                last_error = format!("{}: no API key (set {} in .env)", provider.id, provider.api_key_env);
                continue;
            }
            let url = format!("{}/chat/completions", provider.base_url);
            let mut dropped: Vec<String> = Vec::new();
            let mut attempt = 0;
            loop {
                attempt += 1;
                let payload = self.build_payload(&provider, &model, messages, None, max_tokens, temperature, false, &dropped);
                let response = match self
                    .http
                    .post(&url)
                    .bearer_auth(&provider.api_key)
                    .json(&payload)
                    .timeout(Duration::from_secs(TOTAL_TIMEOUT_S))
                    .send()
                    .await
                {
                    Ok(response) => response,
                    Err(error) => {
                        last_error = format!("{}: connection failed: {error}", provider.id);
                        break;
                    }
                };
                let status = response.status();
                let body = response.text().await.unwrap_or_default();
                if !status.is_success() {
                    if attempt < 3 && Self::adapt_drop(status.as_u16(), &body, &mut dropped) {
                        continue;
                    }
                    last_error = format!("{}: {}", provider.id, Self::error_hint(status.as_u16(), &body));
                    break;
                }
                let Ok(parsed) = serde_json::from_str::<Value>(&body) else {
                    last_error = format!("{}: response was not JSON", provider.id);
                    break;
                };
                let message = parsed
                    .get("choices")
                    .and_then(|v| v.as_array())
                    .and_then(|a| a.first())
                    .and_then(|c| c.get("message"))
                    .cloned()
                    .unwrap_or(Value::Null);
                let usage = parsed.get("usage");
                let outcome = LlmOutcome {
                    text: message.get("content").and_then(|v| v.as_str()).unwrap_or("").to_string(),
                    reasoning: reasoning_from(&message),
                    tool_calls: Vec::new(),
                    usage: Usage {
                        prompt_tokens: usage.and_then(|u| u.get("prompt_tokens")).and_then(|v| v.as_u64()).unwrap_or(0) as u32,
                        completion_tokens: usage.and_then(|u| u.get("completion_tokens")).and_then(|v| v.as_u64()).unwrap_or(0) as u32,
                    },
                    model: parsed.get("model").and_then(|v| v.as_str()).unwrap_or(&model.id).to_string(),
                    provider: provider.id.clone(),
                    finish_reason: parsed
                        .get("choices")
                        .and_then(|v| v.as_array())
                        .and_then(|a| a.first())
                        .and_then(|c| c.get("finish_reason"))
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string(),
                };
                if outcome.text.trim().is_empty() {
                    last_error = format!("{}: the model returned an empty answer", provider.id);
                    break;
                }
                return Ok(outcome);
            }
        }
        Err(LlmError::Failed(last_error))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn model(max_output: u32, context: u32) -> ModelCfg {
        ModelCfg {
            id: "test/model".into(),
            label: "test".into(),
            roles: vec![],
            context_window: context,
            max_output_tokens: max_output,
            supports_tools: true,
            supports_vision: false,
            supports_reasoning: false,
            reasoning_effort: None,
            extra_body: None,
            quality: 50,
            enabled: true,
        }
    }

    #[test]
    fn parses_complete_object_arguments() {
        let (args, err) = parse_tool_arguments(r#"{"path":"a.txt","content":"hi"}"#, "tool_calls");
        assert_eq!(err, None);
        assert_eq!(args["path"], "a.txt");
    }

    #[test]
    fn empty_arguments_are_an_empty_object_unless_truncated() {
        let (args, err) = parse_tool_arguments("", "tool_calls");
        assert_eq!(err, None);
        assert!(args.as_object().unwrap().is_empty());
        let (_, err) = parse_tool_arguments("", "length");
        assert_eq!(err, Some(ToolInputError::Length));
    }

    #[test]
    fn truncated_json_with_length_finish_is_a_length_error() {
        let (args, err) =
            parse_tool_arguments(r#"{"path":"index.html","content":"<!DOCTYPE html><html"#, "length");
        assert_eq!(err, Some(ToolInputError::Length));
        assert!(args.as_object().unwrap().is_empty());
        assert!(ToolInputError::Length.message().contains("output token limit"));
    }

    #[test]
    fn invalid_json_without_length_is_malformed() {
        let (_, err) = parse_tool_arguments("{not json", "tool_calls");
        assert_eq!(err, Some(ToolInputError::Malformed));
    }

    #[test]
    fn non_object_json_is_malformed() {
        let (_, err) = parse_tool_arguments("[1,2,3]", "tool_calls");
        assert_eq!(err, Some(ToolInputError::Malformed));
    }

    #[test]
    fn output_limit_uses_configured_model_limit() {
        assert_eq!(output_limit(&model(32768, 131072), 0), 32768);
        assert_eq!(output_limit(&model(0, 0), 0), OUTPUT_TOKEN_FALLBACK);
    }

    #[test]
    fn output_limit_fits_remaining_context_room() {
        let limit = output_limit(&model(32768, 131072), 480_000);
        assert!(limit < 32768, "limit was {limit}");
        assert!(limit >= OUTPUT_TOKEN_MIN);
    }

    #[test]
    fn output_limit_never_below_minimum() {
        assert_eq!(output_limit(&model(32768, 8192), 10_000_000), OUTPUT_TOKEN_MIN);
    }

    #[test]
    fn retry_delay_backs_off_and_honors_retry_after() {
        assert_eq!(retry_delay_s(1, None), 1.5);
        assert_eq!(retry_delay_s(2, None), 3.0);
        assert_eq!(retry_delay_s(3, None), 6.0);
        assert_eq!(retry_delay_s(10, None), 10.0);
        assert_eq!(retry_delay_s(1, Some(4.0)), 4.0);
        assert_eq!(retry_delay_s(1, Some(120.0)), 30.0);
    }

    #[test]
    fn retryable_status_classification() {
        assert!(is_retryable_status(429));
        assert!(is_retryable_status(503));
        assert!(!is_retryable_status(401));
        assert!(!is_retryable_status(400));
    }
}
