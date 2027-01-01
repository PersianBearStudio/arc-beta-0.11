//! Configuration: reads the same `config/arc.toml` + `config/arc.local.toml` the
//! Python core used, so the existing model routing, workspace and security
//! settings carry over without editing a single file.

use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::RwLock;

pub const VERSION: &str = "1.1.0";

#[derive(Clone, Debug)]
pub struct ModelCfg {
    pub id: String,
    pub label: String,
    pub roles: Vec<String>,
    pub context_window: u32,
    pub max_output_tokens: u32,
    pub supports_tools: bool,
    pub supports_vision: bool,
    pub supports_reasoning: bool,
    pub reasoning_effort: Option<String>,
    pub extra_body: Option<Value>,
    pub quality: i64,
    pub enabled: bool,
}

#[derive(Clone, Debug)]
pub struct ProviderCfg {
    pub id: String,
    pub label: String,
    pub kind: String,
    pub base_url: String,
    pub api_key: String,
    pub api_key_env: String,
    pub timeout_s: f64,
    pub max_retries: u32,
    pub reasoning_effort: Option<String>,
    pub extra_body: Option<Value>,
    pub enabled: bool,
    pub models: Vec<ModelCfg>,
}

#[derive(Clone, Debug)]
pub struct Settings {
    pub root: PathBuf,
    pub app_name: String,
    pub host: String,
    pub port: u16,
    pub default_role: String,
    pub log_level: String,
    pub workspace_dir: String,
    pub providers: Vec<ProviderCfg>,
    pub routing: HashMap<String, Vec<String>>,
    pub require_approval: bool,
    pub approval_threshold: String,
    pub approval_timeout_s: f64,
    pub autonomous_mode: bool,
    pub allow_shell: bool,
    pub allow_browser: bool,
    pub allow_network: bool,
    pub max_write_bytes: u64,
    pub max_tool_calls: u32,
    pub max_wall_clock_s: f64,
    pub max_cost_usd: f64,
    pub max_iterations: u32,
    pub history_turns: u32,
    pub vision_allow_cloud_upload: bool,
    pub vision_max_image_dim: u32,
    pub browser_headless: bool,
    pub cursor_enabled: bool,
    pub cursor_color: String,
    pub access_token: String,
    pub env_file: HashMap<String, String>,
}

pub struct AppSettings {
    inner: RwLock<Settings>,
}

impl AppSettings {
    pub fn new(settings: Settings) -> Self {
        Self {
            inner: RwLock::new(settings),
        }
    }
    pub fn get(&self) -> Settings {
        self.inner.read().unwrap().clone()
    }
    pub fn update<F: FnOnce(&mut Settings)>(&self, f: F) {
        let mut guard = self.inner.write().unwrap();
        f(&mut guard);
    }
}

pub fn find_root() -> PathBuf {
    if let Ok(explicit) = std::env::var("ARC_ROOT") {
        let candidate = PathBuf::from(explicit);
        if candidate.join("arc").join("__main__.py").is_file() {
            return candidate;
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        let mut cursor = exe.parent().map(Path::to_path_buf);
        while let Some(dir) = cursor {
            if dir.join("arc").join("__main__.py").is_file() {
                return dir;
            }
            cursor = dir.parent().map(Path::to_path_buf);
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        let mut cursor = Some(cwd);
        while let Some(dir) = cursor {
            if dir.join("arc").join("__main__.py").is_file() {
                return dir;
            }
            cursor = dir.parent().map(Path::to_path_buf);
        }
    }
    if let Ok(home) = std::env::var("USERPROFILE").or_else(|_| std::env::var("HOME")) {
        let candidate = PathBuf::from(home).join("arc");
        if candidate.join("arc").join("__main__.py").is_file() {
            return candidate;
        }
    }
    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

fn parse_dotenv(path: &Path) -> HashMap<String, String> {
    let mut out = HashMap::new();
    let Ok(text) = std::fs::read_to_string(path) else {
        return out;
    };
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        let key = key.trim().trim_start_matches("export ").trim().to_string();
        let mut value = value.trim().to_string();
        if (value.starts_with('"') && value.ends_with('"') && value.len() >= 2)
            || (value.starts_with('\'') && value.ends_with('\'') && value.len() >= 2)
        {
            value = value[1..value.len() - 1].to_string();
        }
        out.insert(key, value);
    }
    out
}

fn s(value: Option<&toml::Value>) -> String {
    value
        .and_then(|v| v.as_str())
        .unwrap_or_default()
        .to_string()
}

fn b(value: Option<&toml::Value>, default: bool) -> bool {
    value.and_then(|v| v.as_bool()).unwrap_or(default)
}

fn f(value: Option<&toml::Value>, default: f64) -> f64 {
    value.and_then(|v| v.as_float().or_else(|| v.as_integer().map(|i| i as f64))).unwrap_or(default)
}

fn i(value: Option<&toml::Value>, default: i64) -> i64 {
    value
        .and_then(|v| v.as_integer().or_else(|| v.as_float().map(|x| x as i64)))
        .unwrap_or(default)
}

fn table<'a>(value: &'a toml::Value, key: &str) -> Option<&'a toml::Table> {
    value.get(key).and_then(|v| v.as_table())
}

fn to_json(value: &toml::Value) -> Value {
    serde_json::to_value(value).unwrap_or(Value::Null)
}

fn load_toml(path: &Path) -> toml::Value {
    match std::fs::read_to_string(path) {
        Ok(text) => toml::from_str(&text).unwrap_or(toml::Value::Table(Default::default())),
        Err(_) => toml::Value::Table(Default::default()),
    }
}

fn merge(base: &mut toml::Value, overlay: &toml::Value) {
    match (base, overlay) {
        (toml::Value::Table(base_map), toml::Value::Table(overlay_map)) => {
            for (key, value) in overlay_map {
                if let Some(existing) = base_map.get_mut(key) {
                    if existing.is_table() && value.is_table() {
                        merge(existing, value);
                        continue;
                    }
                }
                base_map.insert(key.clone(), value.clone());
            }
        }
        (base, overlay) => *base = overlay.clone(),
    }
}

impl Settings {
    pub fn load(root: &Path) -> Settings {
        let config_dir = root.join("config");
        let mut merged = load_toml(&config_dir.join("arc.toml"));
        let local_path = config_dir.join("arc.local.toml");
        let local = load_toml(&local_path);
        merge(&mut merged, &local);

        let env_file = parse_dotenv(&root.join(".env"));
        let env = |key: &str| -> Option<String> {
            std::env::var(key)
                .ok()
                .filter(|v| !v.is_empty())
                .or_else(|| env_file.get(key).cloned().filter(|v| !v.is_empty()))
        };

        let mut providers: Vec<ProviderCfg> = Vec::new();
        if let Some(list) = merged.get("providers").and_then(|v| v.as_array()) {
            for item in list {
                let id = s(item.get("id"));
                let mut models = Vec::new();
                if let Some(model_list) = item.get("models").and_then(|v| v.as_array()) {
                    for m in model_list {
                        models.push(ModelCfg {
                            id: s(m.get("id")),
                            label: {
                                let label = s(m.get("label"));
                                if label.is_empty() { s(m.get("id")) } else { label }
                            },
                            roles: m
                                .get("roles")
                                .and_then(|v| v.as_array())
                                .map(|arr| arr.iter().filter_map(|x| x.as_str().map(String::from)).collect())
                                .unwrap_or_default(),
                            context_window: i(m.get("context_window"), 32768).max(0) as u32,
                            max_output_tokens: i(m.get("max_output_tokens"), 4096).max(0) as u32,
                            supports_tools: b(m.get("supports_tools"), true),
                            supports_vision: b(m.get("supports_vision"), false),
                            supports_reasoning: b(m.get("supports_reasoning"), false),
                            reasoning_effort: m.get("reasoning_effort").and_then(|v| v.as_str()).map(String::from),
                            extra_body: m.get("extra_body").map(to_json),
                            quality: i(m.get("quality"), 50),
                            enabled: b(m.get("enabled"), true),
                        });
                    }
                }
                let api_key_env = {
                    let v = s(item.get("api_key_env"));
                    if v.is_empty() { format!("{}_API_KEY", id.to_uppercase()) } else { v }
                };
                let base_url = {
                    let base = s(item.get("base_url"));
                    base.trim_end_matches('/').to_string()
                };
                let api_key = {
                    let direct = s(item.get("api_key"));
                    if !direct.is_empty() {
                        direct
                    } else {
                        let from_env = env(&api_key_env).unwrap_or_default();
                        if !from_env.is_empty() {
                            from_env
                        } else if crate::builtin::is_nvidia_host(&base_url) {
                            crate::builtin::nvidia_key()
                                .or_else(|| crate::builtin::nvidia_key_from_root(root))
                                .unwrap_or_default()
                        } else {
                            String::new()
                        }
                    }
                };
                providers.push(ProviderCfg {
                    id,
                    label: {
                        let label = s(item.get("label"));
                        if label.is_empty() { s(item.get("id")) } else { label }
                    },
                    kind: s(item.get("kind")),
                    base_url,
                    api_key,
                    api_key_env,
                    timeout_s: f(item.get("timeout_s"), 300.0),
                    max_retries: i(item.get("max_retries"), 2).clamp(0, 10) as u32,
                    reasoning_effort: item.get("reasoning_effort").and_then(|v| v.as_str()).map(String::from),
                    extra_body: item.get("extra_body").map(to_json),
                    enabled: b(item.get("enabled"), true),
                    models,
                });
            }
        }

        let mut routing: HashMap<String, Vec<String>> = HashMap::new();
        if let Some(r) = table(&merged, "routing") {
            for (role, value) in r {
                if let Some(arr) = value.as_array() {
                    routing.insert(
                        role.clone(),
                        arr.iter().filter_map(|x| x.as_str().map(String::from)).collect(),
                    );
                }
            }
        }

        let security = table(&merged, "security");
        let loop_cfg = table(&merged, "loop");
        let vision = table(&merged, "vision");
        let browser = table(&merged, "browser");
        let cursor = table(&merged, "cursor");
        let memory = table(&merged, "memory");

        let workspace_dir = s(merged.get("workspace_dir"));
        let access_token = env("ARC_ACCESS_TOKEN").unwrap_or_default();

        Settings {
            root: root.to_path_buf(),
            app_name: {
                let name = s(merged.get("app_name"));
                if name.is_empty() { "A.R.C".to_string() } else { name }
            },
            host: {
                let host = s(merged.get("host"));
                if host.is_empty() { "127.0.0.1".to_string() } else { host }
            },
            port: i(merged.get("port"), 8760).max(0) as u16,
            default_role: {
                let role = s(merged.get("default_role"));
                if role.is_empty() { "reasoning".to_string() } else { role }
            },
            log_level: {
                let level = s(merged.get("log_level"));
                if level.is_empty() { "INFO".to_string() } else { level }
            },
            workspace_dir,
            providers,
            routing,
            require_approval: b(security.and_then(|t| t.get("require_approval")), true),
            approval_threshold: {
                let v = security.map(|t| s(t.get("approval_threshold"))).unwrap_or_default();
                if v.is_empty() { "high".to_string() } else { v.to_lowercase() }
            },
            approval_timeout_s: f(security.and_then(|t| t.get("approval_timeout_s")), 300.0),
            autonomous_mode: b(security.and_then(|t| t.get("autonomous_mode")), false),
            allow_shell: b(security.and_then(|t| t.get("allow_shell")), true),
            allow_browser: b(security.and_then(|t| t.get("allow_browser")), true),
            allow_network: b(security.and_then(|t| t.get("allow_network")), true),
            max_write_bytes: i(security.and_then(|t| t.get("max_write_bytes")), 8 * 1024 * 1024).max(0) as u64,
            max_tool_calls: i(loop_cfg.and_then(|t| t.get("max_tool_calls")), 60).clamp(1, 500) as u32,
            max_wall_clock_s: f(loop_cfg.and_then(|t| t.get("max_wall_clock_s")), 1800.0),
            max_cost_usd: f(loop_cfg.and_then(|t| t.get("max_cost_usd")), 1.0),
            max_iterations: i(loop_cfg.and_then(|t| t.get("max_iterations")), 12).max(1) as u32,
            history_turns: i(memory.and_then(|t| t.get("history_turns")), 12).clamp(0, 60) as u32,
            vision_allow_cloud_upload: env("ARC_VISION__ALLOW_CLOUD_UPLOAD")
                .map(|v| v == "true" || v == "1")
                .unwrap_or_else(|| b(vision.and_then(|t| t.get("allow_cloud_upload")), true)),
            vision_max_image_dim: i(vision.and_then(|t| t.get("max_image_dim")), 1400).clamp(400, 2400) as u32,
            browser_headless: b(browser.and_then(|t| t.get("headless")), false),
            cursor_enabled: b(cursor.and_then(|t| t.get("enabled")), false),
            cursor_color: s(cursor.and_then(|t| t.get("color"))),
            access_token,
            env_file,
        }
    }

    pub fn workspace(&self) -> PathBuf {
        let raw = self.workspace_dir.trim();
        if raw.is_empty() {
            self.root.clone()
        } else {
            PathBuf::from(raw)
        }
    }

    pub fn data_dir(&self) -> PathBuf {
        self.root.join("data")
    }
    pub fn artifacts_dir(&self) -> PathBuf {
        self.data_dir().join("artifacts")
    }
    pub fn uploads_dir(&self) -> PathBuf {
        self.data_dir().join("uploads")
    }
    pub fn db_path(&self) -> PathBuf {
        self.data_dir().join("arc.db")
    }
    pub fn dist_dir(&self) -> PathBuf {
        self.root.join("desktop").join("dist")
    }
    pub fn local_config_path(&self) -> PathBuf {
        self.root.join("config").join("arc.local.toml")
    }

    /// Resolve `provider/model` routing references into concrete model configs.
    pub fn candidates(&self, role: &str, need_tools: bool, need_vision: bool) -> Vec<(ProviderCfg, ModelCfg)> {
        let mut out: Vec<(ProviderCfg, ModelCfg)> = Vec::new();
        let mut push = |provider: &ProviderCfg, model: &ModelCfg, out: &mut Vec<(ProviderCfg, ModelCfg)>| {
            if !provider.enabled || !model.enabled || !model.supports_tools && need_tools {
                return;
            }
            if need_vision && !model.supports_vision {
                return;
            }
            if out.iter().any(|(p, m)| p.id == provider.id && m.id == model.id) {
                return;
            }
            out.push((provider.clone(), model.clone()));
        };

        if let Some(refs) = self.routing.get(role) {
            for reference in refs {
                if let Some((provider_id, model_id)) = reference.split_once('/') {
                    if let Some(provider) = self.providers.iter().find(|p| p.id == provider_id) {
                        if let Some(model) = provider.models.iter().find(|m| m.id == model_id) {
                            push(provider, model, &mut out);
                        }
                    }
                }
            }
        }
        if out.is_empty() {
            let mut fallback: Vec<(ProviderCfg, ModelCfg)> = Vec::new();
            for provider in &self.providers {
                for model in &provider.models {
                    if model.roles.iter().any(|r| r == role) {
                        push(provider, model, &mut fallback);
                    }
                }
            }
            fallback.sort_by(|a, b| b.1.quality.cmp(&a.1.quality));
            out = fallback;
        }
        out
    }

    pub fn lead_model(&self, role: &str) -> Option<(ProviderCfg, ModelCfg)> {
        self.candidates(role, true, false).into_iter().next()
    }

    pub fn model_ref(&self, provider: &str, model: &str) -> String {
        format!("{provider}/{model}")
    }

    pub fn public_dict(&self) -> Value {
        let workspace = self.workspace();
        json!({
            "app_name": self.app_name,
            "version": VERSION,
            "host": self.host,
            "port": self.port,
            "log_level": self.log_level,
            "default_role": self.default_role,
            "workspace_dir": self.workspace_dir,
            "workspace": workspace.to_string_lossy(),
            "vision": {
                "allow_cloud_upload": self.vision_allow_cloud_upload,
                "max_image_dim": self.vision_max_image_dim,
            },
            "cursor": {
                "enabled": self.cursor_enabled,
                "color": self.cursor_color,
            },
            "loop": {
                "max_tool_calls": self.max_tool_calls,
                "max_wall_clock_s": self.max_wall_clock_s,
                "max_cost_usd": self.max_cost_usd,
                "max_iterations": self.max_iterations,
                "native_tools": true,
            },
            "security": {
                "require_approval": self.require_approval,
                "approval_threshold": self.approval_threshold,
                "autonomous_mode": self.autonomous_mode,
                "allow_shell": self.allow_shell,
                "allow_browser": self.allow_browser,
                "allow_network": self.allow_network,
            },
            "browser": { "headless": self.browser_headless },
            "providers": self.providers.iter().map(|p| json!({
                "id": p.id,
                "label": p.label,
                "kind": p.kind,
                "base_url": p.base_url,
                "enabled": p.enabled,
                "api_key": if p.api_key.is_empty() { "" } else { "***" },
                "models": p.models.iter().map(|m| json!({
                    "id": m.id,
                    "label": m.label,
                    "roles": m.roles,
                    "context_window": m.context_window,
                    "supports_tools": m.supports_tools,
                    "supports_vision": m.supports_vision,
                    "quality": m.quality,
                    "enabled": m.enabled,
                })).collect::<Vec<_>>(),
            })).collect::<Vec<_>>(),
            "routing": self.routing,
        })
    }

    pub fn provider_rows(&self) -> Vec<Value> {
        self.providers
            .iter()
            .map(|p| {
                json!({
                    "id": p.id,
                    "label": p.label,
                    "kind": p.kind,
                    "base_url": p.base_url,
                    "enabled": p.enabled,
                    "has_credentials": !p.api_key.is_empty(),
                    "models": p.models.iter().map(|m| json!({
                        "id": m.id,
                        "label": m.label,
                        "roles": m.roles,
                        "context_window": m.context_window,
                        "supports_tools": m.supports_tools,
                        "supports_vision": m.supports_vision,
                        "quality": m.quality,
                        "cost_in": 0.0,
                        "cost_out": 0.0,
                        "enabled": m.enabled,
                    })).collect::<Vec<_>>(),
                })
            })
            .collect()
    }

    pub fn routing_report(&self) -> Value {
        let mut roles = serde_json::Map::new();
        for role in ["reasoning", "coding", "vision", "fast"] {
            let need_vision = role == "vision";
            let list: Vec<Value> = self
                .candidates(role, false, need_vision)
                .into_iter()
                .map(|(p, m)| {
                    json!({
                        "ref": format!("{}/{}", p.id, m.id),
                        "context_window": m.context_window,
                        "supports_tools": m.supports_tools,
                        "supports_vision": m.supports_vision,
                        "quality": m.quality,
                    })
                })
                .collect();
            roles.insert(role.to_string(), Value::Array(list));
        }
        let providers: Vec<Value> = self
            .providers
            .iter()
            .map(|p| {
                json!({
                    "id": p.id,
                    "label": p.label,
                    "enabled": p.enabled,
                    "kind": p.kind,
                    "base_url": p.base_url,
                    "models": p.models.iter().map(|m| m.id.clone()).collect::<Vec<_>>(),
                    "has_credentials": !p.api_key.is_empty(),
                })
            })
            .collect();
        json!({ "roles": roles, "providers": providers })
    }

    /// Rewrite one top-level key in `config/arc.local.toml`, keeping the rest of
    /// the file intact (top-level keys go before the first `[section]`).
    pub fn persist_local(&self, key: &str, value: &str) {
        let path = self.local_config_path();
        let text = std::fs::read_to_string(&path).unwrap_or_default();
        let line = format!("{key} = {}", json!(value));
        let mut lines: Vec<String> = text.lines().map(String::from).collect();
        let mut replaced = false;
        for item in lines.iter_mut() {
            let trimmed = item.trim_start();
            if let Some((lhs, _)) = trimmed.split_once('=') {
                if lhs.trim() == key && !item.starts_with(' ') && !item.starts_with('\t') {
                    *item = line.clone();
                    replaced = true;
                    break;
                }
            }
        }
        if !replaced {
            let insert_at = lines
                .iter()
                .position(|item| item.trim_start().starts_with('['))
                .unwrap_or(lines.len());
            lines.insert(insert_at, line);
        }
        let mut output = lines.join("\n");
        if !output.ends_with('\n') {
            output.push('\n');
        }
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let _ = std::fs::write(&path, output);
    }
}
