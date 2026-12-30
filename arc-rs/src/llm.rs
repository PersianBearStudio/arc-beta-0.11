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
pub const TOTAL_TIMEOUT_S: u64 = 300;

#[derive(Clone, Debug, Default)]
pub struct Usage {
    pub prompt_tokens: u32,
    pub completion_tokens: u32,
}

#[derive(Clone, Debug)]
pub struct ToolCall {
    pub id: String,
    pub name: String,
    pub arguments: Value,
    pub raw: String,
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
            .user_agent("ARC/0.11 (+native agent core)")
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

    /// Stream one completion from the first candidate that answers.
    #[allow(clippy::too_many_arguments)]
    pub async fn stream(
        &self,
        role: &str,
        messages: &[Value],
        tools: Option<&[Value]>,
        max_tokens: u32,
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
                    if outcome.text.trim().is_empty() && outcome.tool_calls.is_empty() {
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
        max_tokens: u32,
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
        let mut attempt = 0;
        loop {
            attempt += 1;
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
                            return Err(LlmError::Failed(format!("connection failed: {error}")));
                        }
                    },
                    _ = tokio::time::sleep(Duration::from_millis(250)) => {
                        if let Some(flag) = cancel {
                            if flag.load(Ordering::SeqCst) {
                                return Err(LlmError::Cancelled);
                            }
                        }
                        if tokio::time::Instant::now() >= headers_deadline {
                            println!("[llm] no response headers within {HEADERS_TIMEOUT_S}s");
                            return Err(LlmError::Failed(format!(
                                "no response within {HEADERS_TIMEOUT_S}s (the endpoint did not start answering)"
                            )));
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
                let body = response.text().await.unwrap_or_default();
                if attempt < 3 && Self::adapt_drop(status.as_u16(), &body, &mut dropped) {
                    on_status(json!({
                        "stage": "retrying",
                        "provider": provider.id,
                        "model": model.id,
                        "ref": reference,
                        "attempt": attempt + 1,
                        "detail": Self::error_hint(status.as_u16(), &body),
                    }));
                    continue;
                }
                return Err(LlmError::Failed(Self::error_hint(status.as_u16(), &body)));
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
            let mut announced_tools: std::collections::HashSet<u64> = Default::default();
            while !done {
                if let Some(flag) = cancel {
                    if flag.load(Ordering::SeqCst) {
                        return Err(LlmError::Cancelled);
                    }
                }
                if started.elapsed() > Duration::from_secs(TOTAL_TIMEOUT_S) {
                    if outcome.text.is_empty() && outcome.tool_calls.is_empty() {
                        return Err(LlmError::Failed("the model call timed out".into()));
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
                            return Err(LlmError::Cancelled);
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
                        if outcome.text.is_empty() && outcome.tool_calls.is_empty() {
                            return Err(LlmError::Failed(format!("stream failed: {error}")));
                        }
                        break;
                    }
                    Next::End => break,
                    Next::Timeout => {
                        println!(
                            "[llm] stream stalled for {wait}s (text={}B reasoning={}B)",
                            outcome.text.len(),
                            outcome.reasoning.len()
                        );
                        if outcome.text.is_empty() && outcome.reasoning.is_empty() && outcome.tool_calls.is_empty() {
                            return Err(LlmError::Failed(format!("no response within {wait}s")));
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
                                prompt_tokens: usage.get("prompt_tokens").and_then(|v| v.as_u64()).unwrap_or(0) as u32,
                                completion_tokens: usage.get("completion_tokens").and_then(|v| v.as_u64()).unwrap_or(0) as u32,
                            };
                        }
                    }
                    let Some(choice) = event.get("choices").and_then(|v| v.as_array()).and_then(|a| a.first()) else {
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
                outcome.tool_calls.push(ToolCall {
                    id: if id.is_empty() { format!("call_{index}") } else { id },
                    name,
                    arguments: parse_arguments(&raw),
                    raw,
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
