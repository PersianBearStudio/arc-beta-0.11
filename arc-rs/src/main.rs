//! A.R.C native core — entry point.

mod agent;
mod approvals;
mod builtin;
mod bus;
mod config;
mod db;
mod desktop;
mod llm;
mod piper;
mod questions;
mod server;
mod tiny_ava;
mod tools;
mod voice;

use crate::approvals::ApprovalBroker;
use crate::bus::{now, EventBus};
use crate::questions::QuestionBroker;
use crate::config::{find_root, AppSettings, Settings, VERSION};
use crate::db::Store;
use crate::llm::LlmClient;
use crate::tools::browser::BrowserSession;
use crate::tools::AppState;
use std::collections::HashMap;
use std::sync::Arc;
use tokio::sync::Mutex;

fn build_state(settings: Settings) -> Result<Arc<AppState>, String> {
    let root = settings.root.clone();
    let db_path = settings.db_path();
    let db = Arc::new(Store::open(&db_path)?);
    let stale = db.fail_stale_missions("interrupted: the core restarted before this turn finished");
    if stale > 0 {
        println!("marked {stale} unfinished mission(s) as failed after restart");
    }
    let bus = Arc::new(EventBus::new());
    let settings = Arc::new(AppSettings::new(settings));
    let llm = Arc::new(LlmClient::new(settings.clone(), bus.clone()));
    let approvals = Arc::new(ApprovalBroker::new());
    let http = reqwest::Client::builder()
        .connect_timeout(std::time::Duration::from_secs(20))
        .user_agent("ARC/1.0 (+native agent core)")
        .build()
        .map_err(|e| format!("cannot build the HTTP client: {e}"))?;
    let voice = Arc::new(voice::VoiceEngine::new(&root, bus.clone(), http.clone()));
    if settings.get().cursor_enabled && desktop::available() {
        desktop::controller().set_enabled(true, Some(&settings.get().cursor_color));
    }
    Ok(Arc::new(AppState {
        settings,
        db,
        bus,
        llm,
        approvals,
        questions: Arc::new(QuestionBroker::new()),
        todos: std::sync::Mutex::new(HashMap::new()),
        browser: Arc::new(BrowserSession::new()),
        http,
        voice,
        turns: Mutex::new(HashMap::new()),
        cancel_by_mission: Mutex::new(HashMap::new()),
        started_at: now(),
    }))
}

#[tokio::main]
async fn main() {
    // More than one rustls crypto backend can end up in the dependency graph
    // (reqwest, ort's downloader), so pin ring as the process default up front.
    let _ = rustls::crypto::ring::default_provider().install_default();
    let args: Vec<String> = std::env::args().collect();
    let mut host: Option<String> = None;
    let mut port: Option<u16> = None;
    let mut mode = "serve".to_string();
    let mut prompt: Option<String> = None;
    let mut session_id: Option<String> = None;
    let mut index = 1;
    while index < args.len() {
        match args[index].as_str() {
            "--host" => {
                host = args.get(index + 1).cloned();
                index += 2;
            }
            "--port" => {
                port = args.get(index + 1).and_then(|v| v.parse().ok());
                index += 2;
            }
            "--version" | "-V" => {
                println!("A.R.C native core {VERSION}");
                return;
            }
            "serve" => {
                mode = "serve".into();
                index += 1;
            }
            "chat" => {
                mode = "chat".into();
                prompt = args.get(index + 1).cloned();
                index += 2;
            }
            "--session" => {
                session_id = args.get(index + 1).cloned();
                index += 2;
            }
            other => {
                if prompt.is_none() && mode == "chat" {
                    prompt = Some(other.to_string());
                }
                index += 1;
            }
        }
    }

    let root = find_root();
    let settings = Settings::load(&root);
    let bind_host = host.unwrap_or_else(|| settings.host.clone());
    let bind_port = port.unwrap_or(settings.port);
    let state = match build_state(settings) {
        Ok(state) => state,
        Err(error) => {
            eprintln!("A.R.C could not start: {error}");
            std::process::exit(1);
        }
    };

    if mode == "chat" {
        let Some(text) = prompt else {
            eprintln!("usage: arc-core chat \"your request\"");
            std::process::exit(2);
        };
        let outcome = agent::run_single_turn(state.clone(), &text, session_id.as_deref()).await;
        println!("{}", outcome["text"].as_str().unwrap_or(""));
        if outcome["ok"].as_bool() != Some(true) {
            std::process::exit(1);
        }
        return;
    }

    let address = format!("{bind_host}:{bind_port}");
    let listener = match tokio::net::TcpListener::bind(&address).await {
        Ok(listener) => listener,
        Err(error) => {
            eprintln!("cannot listen on {address}: {error}");
            std::process::exit(1);
        }
    };
    let tool_count = tools::definitions().len();
    let router = server::build_router(state.clone());
    println!("A.R.C native core {VERSION} (Rust) starting on http://{address}");
    println!("kernel started ({tool_count} tools, workspace {})", state.settings.get().workspace().display());
    state.bus.publish(
        "kernel.started",
        serde_json::json!({
            "tools": tool_count,
            "providers": state.settings.get().providers.iter().filter(|p| p.enabled).map(|p| p.id.clone()).collect::<Vec<_>>(),
            "memory_backend": "sqlite",
            "engine": "rust",
        }),
        None,
        None,
    );
    let shutdown = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    if let Err(error) = axum::serve(listener, router).with_graceful_shutdown(shutdown).await {
        eprintln!("server error: {error}");
        std::process::exit(1);
    }
    state.bus.publish("kernel.stopped", serde_json::json!({}), None, None);
}
