//! Browser tools driven directly over the Chrome DevTools Protocol — no Playwright,
//! no Python. Launches Edge or Chrome with a dedicated profile, talks CDP over a
//! WebSocket, and keeps one page alive between tool calls.

use super::fs::{arg_bool, arg_str, arg_u64};
use super::{clip, register_artifact, AppState, ToolOutcome, TurnCtx};
use base64::Engine;
use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio::net::TcpStream;
use tokio::sync::Mutex;
use tokio_tungstenite::tungstenite::Message;
use tokio_tungstenite::{connect_async, MaybeTlsStream, WebSocketStream};

pub struct BrowserSession {
    inner: Mutex<Option<Cdp>>,
}

impl BrowserSession {
    pub fn new() -> Self {
        Self {
            inner: Mutex::new(None),
        }
    }
}

struct Cdp {
    ws: WebSocketStream<MaybeTlsStream<TcpStream>>,
    next_id: u64,
    child: Option<tokio::process::Child>,
    port: u16,
}

fn port_file(state: &Arc<AppState>) -> PathBuf {
    state.settings.get().data_dir().join("cache").join("arc-browser.port")
}

pub fn find_browser_path() -> Option<PathBuf> {
    find_browser()
}

fn find_browser() -> Option<PathBuf> {
    if let Ok(explicit) = std::env::var("ARC_BROWSER_PATH") {
        let path = PathBuf::from(explicit);
        if path.is_file() {
            return Some(path);
        }
    }
    #[cfg(windows)]
    let candidates: Vec<&str> = vec![
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ];
    #[cfg(target_os = "macos")]
    let candidates: Vec<&str> = vec![
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    ];
    #[cfg(all(unix, not(target_os = "macos")))]
    let candidates: Vec<&str> = vec![
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/usr/bin/microsoft-edge",
        "/usr/bin/microsoft-edge-stable",
        "/snap/bin/chromium",
        "/usr/bin/brave-browser",
    ];
    if let Some(found) = candidates.iter().map(PathBuf::from).find(|p| p.is_file()) {
        return Some(found);
    }
    // Fall back to PATH lookup (covers Flatpak wrappers, Nix, custom installs, Windows installs).
    let names = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "msedge", "chrome"];
    if let Ok(path_var) = std::env::var("PATH") {
        for dir in std::env::split_paths(&path_var) {
            for name in names {
                let candidate = dir.join(name);
                if candidate.is_file() {
                    return Some(candidate);
                }
                #[cfg(windows)]
                {
                    let exe = dir.join(format!("{name}.exe"));
                    if exe.is_file() {
                        return Some(exe);
                    }
                }
            }
        }
    }
    None
}

async fn free_port() -> u16 {
    if let Ok(listener) = tokio::net::TcpListener::bind("127.0.0.1:0").await {
        if let Ok(addr) = listener.local_addr() {
            return addr.port();
        }
    }
    9333
}

async fn attach(port: u16, state: &Arc<AppState>) -> Result<Cdp, String> {
    let base = format!("http://127.0.0.1:{port}");
    let response = state
        .http
        .get(format!("{base}/json/version"))
        .timeout(Duration::from_millis(900))
        .send()
        .await
        .map_err(|e| format!("no browser on port {port}: {e}"))?;
    if !response.status().is_success() {
        return Err(format!("port {port} did not answer as a browser"));
    }
    let version: Value = response
        .json()
        .await
        .map_err(|e| format!("unexpected answer on port {port}: {e}"))?;
    if version.get("webSocketDebuggerUrl").is_none() {
        return Err(format!("port {port} is not a browser"));
    }
    let mut ws_url = String::new();
    if let Ok(list) = state.http.get(format!("{base}/json/list")).timeout(Duration::from_millis(900)).send().await {
        if let Ok(targets) = list.json::<Value>().await {
            if let Some(targets) = targets.as_array() {
                for target in targets {
                    if target.get("type").and_then(|v| v.as_str()) == Some("page") {
                        if let Some(url) = target.get("webSocketDebuggerUrl").and_then(|v| v.as_str()) {
                            ws_url = url.to_string();
                            break;
                        }
                    }
                }
            }
        }
    }
    if ws_url.is_empty() {
        ws_url = new_page_target(state, &base).await?;
    }
    let (ws, _) = connect_async(&ws_url)
        .await
        .map_err(|e| format!("cannot attach to the browser page: {e}"))?;
    let mut cdp = Cdp {
        ws,
        next_id: 1,
        child: None,
        port,
    };
    let _ = cdp.call("Page.enable", json!({})).await;
    let _ = cdp.call("Runtime.enable", json!({})).await;
    Ok(cdp)
}

async fn new_page_target(state: &Arc<AppState>, base: &str) -> Result<String, String> {
    for attempt in 0..10 {
        let request = if attempt % 2 == 0 {
            state.http.put(format!("{base}/json/new?about:blank"))
        } else {
            state.http.get(format!("{base}/json/new?about:blank"))
        };
        if let Ok(response) = request.timeout(Duration::from_secs(5)).send().await {
            if let Ok(body) = response.json::<Value>().await {
                if let Some(url) = body.get("webSocketDebuggerUrl").and_then(|v| v.as_str()) {
                    return Ok(url.to_string());
                }
            }
        }
        tokio::time::sleep(Duration::from_millis(300)).await;
    }
    Err("the browser did not create a page target".into())
}

async fn launch(headless: bool, state: &Arc<AppState>) -> Result<Cdp, String> {
    let exe = find_browser().ok_or_else(|| {
        "no Chromium browser found (install Microsoft Edge, Google Chrome or Chromium, or set ARC_BROWSER_PATH)".to_string()
    })?;
    let cache = state.settings.get().data_dir().join("cache");
    let _ = std::fs::create_dir_all(&cache);
    let port_path = port_file(state);

    // A controlled browser from an earlier run (or a lost connection) may still be alive.
    if let Ok(saved) = std::fs::read_to_string(&port_path) {
        if let Ok(port) = saved.trim().parse::<u16>() {
            if let Ok(cdp) = attach(port, state).await {
                return Ok(cdp);
            }
        }
        let _ = std::fs::remove_file(&port_path);
    }

    let shared = cache.join("arc-browser");
    let cdp = match launch_with(&exe, headless, &shared, state).await {
        Ok(cdp) => cdp,
        Err(first) => {
            // The shared profile can be locked by a browser we no longer control.
            let stamp = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis()).unwrap_or(0);
            let fresh = cache.join(format!("arc-browser-{stamp}"));
            launch_with(&exe, headless, &fresh, state)
                .await
                .map_err(|second| format!("{first}; a fresh browser profile also failed: {second}"))?
        }
    };
    let _ = std::fs::write(&port_path, cdp.port.to_string());
    Ok(cdp)
}

async fn launch_with(exe: &PathBuf, headless: bool, profile: &PathBuf, state: &Arc<AppState>) -> Result<Cdp, String> {
    let port = free_port().await;
    let _ = std::fs::create_dir_all(profile);
    let mut args: Vec<String> = vec![
        format!("--remote-debugging-port={port}"),
        format!("--user-data-dir={}", profile.to_string_lossy()),
        "--no-first-run".into(),
        "--no-default-browser-check".into(),
        "--disable-background-networking".into(),
        "--disable-popup-blocking".into(),
        "--disable-sync".into(),
        "--disable-features=msEdgeFirstRunExperience,msEdgeSidebarV2,Translate".into(),
        "--window-size=1360,900".into(),
        "--window-position=60,40".into(),
        "about:blank".into(),
    ];
    if headless {
        args.insert(0, "--headless=new".into());
        args.insert(1, "--disable-gpu".into());
    }
    let mut command = tokio::process::Command::new(exe);
    command.args(&args);
    command.stdin(std::process::Stdio::null());
    command.stdout(std::process::Stdio::null());
    command.stderr(std::process::Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000);
    }
    let mut child = command
        .spawn()
        .map_err(|e| format!("cannot start {}: {e}", exe.display()))?;

    // Wait for the DevTools endpoint to answer.
    let base = format!("http://127.0.0.1:{port}");
    let mut ready = false;
    for _ in 0..80 {
        if let Ok(response) = state.http.get(format!("{base}/json/version")).timeout(Duration::from_millis(800)).send().await {
            if response.status().is_success() {
                ready = true;
                break;
            }
        }
        if let Ok(Some(_)) = child.try_wait() {
            break;
        }
        tokio::time::sleep(Duration::from_millis(250)).await;
    }
    if !ready {
        let _ = child.kill().await;
        let _ = child.wait().await;
        return Err("the browser did not expose its debugging port in time".into());
    }

    // Open a page target and connect to its WebSocket.
    let ws_url = match new_page_target(state, &base).await {
        Ok(url) => url,
        Err(error) => {
            let _ = child.kill().await;
            let _ = child.wait().await;
            return Err(error);
        }
    };
    let (ws, _) = connect_async(&ws_url)
        .await
        .map_err(|e| format!("cannot attach to the browser page: {e}"))?;
    let mut cdp = Cdp {
        ws,
        next_id: 1,
        child: Some(child),
        port,
    };
    let _ = cdp.call("Page.enable", json!({})).await;
    let _ = cdp.call("Runtime.enable", json!({})).await;
    Ok(cdp)
}

impl Cdp {
    async fn call(&mut self, method: &str, params: Value) -> Result<Value, String> {
        let id = self.next_id;
        self.next_id += 1;
        let payload = json!({ "id": id, "method": method, "params": params });
        self.ws
            .send(Message::Text(payload.to_string().into()))
            .await
            .map_err(|e| format!("browser connection lost: {e}"))?;
        let deadline = tokio::time::Instant::now() + Duration::from_secs(40);
        loop {
            let remaining = deadline.saturating_duration_since(tokio::time::Instant::now());
            if remaining.is_zero() {
                return Err(format!("browser did not answer {method} in time"));
            }
            let next = tokio::time::timeout(remaining, self.ws.next())
                .await
                .map_err(|_| format!("browser did not answer {method} in time"))?;
            match next {
                Some(Ok(Message::Text(text))) => {
                    let Ok(value) = serde_json::from_str::<Value>(text.as_str()) else { continue };
                    if value.get("id").and_then(|v| v.as_u64()) == Some(id) {
                        if let Some(error) = value.get("error") {
                            return Err(format!(
                                "{method} failed: {}",
                                error.get("message").and_then(|v| v.as_str()).unwrap_or("unknown error")
                            ));
                        }
                        return Ok(value.get("result").cloned().unwrap_or(Value::Null));
                    }
                }
                Some(Ok(Message::Ping(data))) => {
                    let _ = self.ws.send(Message::Pong(data)).await;
                }
                Some(Ok(Message::Close(_))) => return Err("the browser closed the page".into()),
                Some(Ok(_)) => {}
                Some(Err(error)) => return Err(format!("browser connection error: {error}")),
                None => return Err("the browser connection ended".into()),
            }
        }
    }

    async fn evaluate(&mut self, expression: &str) -> Result<Value, String> {
        let result = self
            .call(
                "Runtime.evaluate",
                json!({
                    "expression": expression,
                    "returnByValue": true,
                    "awaitPromise": true,
                    "userGesture": true,
                }),
            )
            .await?;
        if let Some(exception) = result.get("exceptionDetails") {
            let text = exception
                .get("exception")
                .and_then(|e| e.get("description"))
                .and_then(|v| v.as_str())
                .or_else(|| exception.get("text").and_then(|v| v.as_str()))
                .unwrap_or("JavaScript error");
            return Err(format!("page script failed: {text}"));
        }
        Ok(result.get("result").and_then(|r| r.get("value")).cloned().unwrap_or(Value::Null))
    }

    async fn page_summary(&mut self) -> Result<Value, String> {
        let script = r#"(() => {
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const text = clean(document.body ? document.body.innerText : '').slice(0, 6000);
  const links = [...document.querySelectorAll('a[href]')].slice(0, 60).map(a => ({ text: clean(a.innerText).slice(0, 120), href: a.href }));
  const inputs = [...document.querySelectorAll('input, textarea, select')].slice(0, 40).map(i => ({ tag: i.tagName.toLowerCase(), type: i.type || '', name: i.name || '', id: i.id || '', placeholder: i.placeholder || '', label: clean((i.labels && i.labels[0] && i.labels[0].innerText) || i.getAttribute('aria-label') || '') }));
  const buttons = [...document.querySelectorAll('button, [role=button], input[type=submit], input[type=button]')].slice(0, 60).map(b => ({ text: clean(b.innerText || b.value || b.getAttribute('aria-label') || '').slice(0, 80) }));
  return JSON.stringify({ title: document.title, url: location.href, ready: document.readyState, text, links, inputs, buttons });
})()"#;
        let raw = self.evaluate(script).await?;
        let text = raw.as_str().unwrap_or("{}");
        Ok(serde_json::from_str(text).unwrap_or_else(|_| json!({ "title": "", "url": "", "text": "" })))
    }
}

fn summary_text(summary: &Value) -> String {
    let mut out = String::new();
    out.push_str(&format!(
        "Title: {}\nURL: {}\n\nText:\n{}\n",
        summary["title"].as_str().unwrap_or(""),
        summary["url"].as_str().unwrap_or(""),
        clip(summary["text"].as_str().unwrap_or(""), 4000)
    ));
    if let Some(links) = summary["links"].as_array() {
        if !links.is_empty() {
            out.push_str("\nLinks:\n");
            for link in links.iter().take(25) {
                out.push_str(&format!("- {} -> {}\n", clip(link["text"].as_str().unwrap_or(""), 80), link["href"].as_str().unwrap_or("")));
            }
        }
    }
    if let Some(inputs) = summary["inputs"].as_array() {
        if !inputs.is_empty() {
            out.push_str("\nInputs:\n");
            for input in inputs.iter().take(15) {
                out.push_str(&format!(
                    "- {} name='{}' id='{}' placeholder='{}' label='{}'\n",
                    input["tag"].as_str().unwrap_or("input"),
                    input["name"].as_str().unwrap_or(""),
                    input["id"].as_str().unwrap_or(""),
                    input["placeholder"].as_str().unwrap_or(""),
                    input["label"].as_str().unwrap_or("")
                ));
            }
        }
    }
    if let Some(buttons) = summary["buttons"].as_array() {
        if !buttons.is_empty() {
            let labels: Vec<String> = buttons
                .iter()
                .take(25)
                .map(|b| format!("'{}'", clip(b["text"].as_str().unwrap_or(""), 50)))
                .collect();
            out.push_str(&format!("\nButtons: {}\n", labels.join(", ")));
        }
    }
    out
}

async fn acquire(state: &Arc<AppState>) -> Result<tokio::sync::MutexGuard<'_, Option<Cdp>>, String> {
    if !state.settings.get().allow_browser {
        return Err("browser control is disabled by policy".into());
    }
    let headless = state.settings.get().browser_headless;
    let mut guard = state.browser.inner.lock().await;
    let alive = match guard.as_mut() {
        None => false,
        Some(cdp) => cdp.call("Runtime.evaluate", json!({ "expression": "1" })).await.is_ok(),
    };
    if !alive {
        *guard = None;
        let cdp = launch(headless, state).await?;
        *guard = Some(cdp);
    }
    Ok(guard)
}

fn normalize_url(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.starts_with("http://") || trimmed.starts_with("https://") || trimmed.starts_with("file://") || trimmed.starts_with("about:") {
        trimmed.to_string()
    } else if trimmed.contains('.') && !trimmed.contains(' ') {
        format!("https://{trimmed}")
    } else {
        format!("https://www.google.com/search?q={}", trimmed.replace(' ', "+"))
    }
}

pub async fn browser_open(state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let raw = arg_str(args, "url").unwrap_or_default();
    if raw.trim().is_empty() {
        return ToolOutcome::fail("url is required");
    }
    let url = normalize_url(&raw);
    let mut guard = match acquire(state).await {
        Ok(guard) => guard,
        Err(error) => return ToolOutcome::fail(error),
    };
    let Some(cdp) = guard.as_mut() else {
        return ToolOutcome::fail("browser is not available");
    };
    if let Err(error) = cdp.call("Page.navigate", json!({ "url": url })).await {
        return ToolOutcome::fail(error);
    }
    let wait = arg_str(args, "wait").unwrap_or_else(|| "load".into());
    let deadline = tokio::time::Instant::now() + Duration::from_secs(25);
    loop {
        let ready = cdp
            .evaluate("document.readyState")
            .await
            .ok()
            .and_then(|v| v.as_str().map(|s| s.to_string()))
            .unwrap_or_default();
        let done = if wait == "domcontentloaded" {
            ready == "interactive" || ready == "complete"
        } else {
            ready == "complete"
        };
        if done && tokio::time::Instant::now() < deadline {
            break;
        }
        if tokio::time::Instant::now() >= deadline {
            break;
        }
        tokio::time::sleep(Duration::from_millis(250)).await;
    }
    if wait == "networkidle" {
        tokio::time::sleep(Duration::from_millis(900)).await;
    }
    match cdp.page_summary().await {
        Ok(summary) => ToolOutcome::ok_data(summary_text(&summary), summary),
        Err(error) => ToolOutcome::fail(error),
    }
}

pub async fn browser_read(state: &Arc<AppState>, _tctx: &TurnCtx, _args: &Value) -> ToolOutcome {
    let mut guard = match acquire(state).await {
        Ok(guard) => guard,
        Err(error) => return ToolOutcome::fail(error),
    };
    let Some(cdp) = guard.as_mut() else {
        return ToolOutcome::fail("browser is not available");
    };
    match cdp.page_summary().await {
        Ok(summary) => ToolOutcome::ok_data(summary_text(&summary), summary),
        Err(error) => ToolOutcome::fail(error),
    }
}

pub async fn browser_click(state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let selector = arg_str(args, "selector").unwrap_or_default();
    let text = arg_str(args, "text").unwrap_or_default();
    let role = arg_str(args, "role").unwrap_or_default();
    let name = arg_str(args, "name").unwrap_or_default();
    if selector.is_empty() && text.is_empty() && name.is_empty() {
        return ToolOutcome::fail("provide selector, text, or role+name");
    }
    let mut guard = match acquire(state).await {
        Ok(guard) => guard,
        Err(error) => return ToolOutcome::fail(error),
    };
    let Some(cdp) = guard.as_mut() else {
        return ToolOutcome::fail("browser is not available");
    };
    let script = format!(
        r#"(() => {{
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const selector = {selector};
  const text = {text};
  const role = {role};
  const name = {name};
  let el = null;
  if (selector) {{ try {{ el = document.querySelector(selector); }} catch (e) {{}} }}
  if (!el && text) {{
    const nodes = [...document.querySelectorAll('a, button, [role=button], input[type=submit], input[type=button], [onclick], li, span, div, label, h1, h2, h3, td')];
    const needle = text.toLowerCase();
    const visible = (n) => n.offsetParent !== null || n.getClientRects().length > 0;
    el = nodes.find(n => clean(n.innerText).toLowerCase() === needle && visible(n)) || nodes.find(n => clean(n.innerText).toLowerCase().includes(needle) && visible(n)) || null;
  }}
  if (!el && (role || name)) {{
    const want = (name || '').toLowerCase();
    const roleMap = {{ button: 'button, [role=button], input[type=submit], input[type=button]', link: 'a[href], [role=link]' }};
    const pool = [...document.querySelectorAll(roleMap[role] || 'a, button, [role], input, [onclick]')];
    el = pool.find(n => clean(n.innerText || n.value || n.getAttribute('aria-label') || n.title).toLowerCase().includes(want)) || null;
  }}
  if (!el) return JSON.stringify({{ ok: false, error: 'no element matched those criteria' }});
  el.scrollIntoView({{ block: 'center' }});
  const label = clean(el.innerText || el.value || el.getAttribute('aria-label') || '').slice(0, 120);
  el.click();
  return JSON.stringify({{ ok: true, tag: el.tagName.toLowerCase(), text: label }});
}})()"#,
        selector = json!(selector),
        text = json!(text),
        role = json!(role),
        name = json!(name)
    );
    match cdp.evaluate(&script).await {
        Ok(raw) => {
            let parsed: Value = serde_json::from_str(raw.as_str().unwrap_or("{}")).unwrap_or_else(|_| json!({ "ok": false }));
            if parsed["ok"].as_bool() != Some(true) {
                return ToolOutcome::fail(parsed["error"].as_str().unwrap_or("click failed").to_string());
            }
            tokio::time::sleep(Duration::from_millis(700)).await;
            let summary = cdp.page_summary().await.unwrap_or_else(|_| json!({}));
            ToolOutcome::ok_data(
                format!(
                    "Clicked <{}> '{}'. Now on: {} ({})",
                    parsed["tag"].as_str().unwrap_or("?"),
                    parsed["text"].as_str().unwrap_or(""),
                    summary["title"].as_str().unwrap_or(""),
                    summary["url"].as_str().unwrap_or("")
                ),
                json!({ "clicked": parsed, "page": summary }),
            )
        }
        Err(error) => ToolOutcome::fail(error),
    }
}

pub async fn browser_type(state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let value = args.get("value").and_then(|v| v.as_str()).unwrap_or("").to_string();
    let selector = arg_str(args, "selector").unwrap_or_default();
    let label = arg_str(args, "label").unwrap_or_default();
    let submit = arg_bool(args, "submit", false);
    let mut guard = match acquire(state).await {
        Ok(guard) => guard,
        Err(error) => return ToolOutcome::fail(error),
    };
    let Some(cdp) = guard.as_mut() else {
        return ToolOutcome::fail("browser is not available");
    };
    let script = format!(
        r#"(() => {{
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const selector = {selector};
  const label = {label};
  const value = {value};
  const submit = {submit};
  let el = null;
  if (selector) {{ try {{ el = document.querySelector(selector); }} catch (e) {{}} }}
  if (!el && label) {{
    const want = label.toLowerCase();
    const fields = [...document.querySelectorAll('input, textarea, [contenteditable=true]')];
    el = fields.find(f => {{
      const hay = [f.placeholder, f.getAttribute('aria-label'), f.name, f.id, (f.labels && f.labels[0] && f.labels[0].innerText) || ''].join(' ').toLowerCase();
      return hay.includes(want);
    }}) || null;
  }}
  if (!el) {{
    el = document.querySelector('input:not([type=hidden]), textarea, [contenteditable=true]');
  }}
  if (!el) return JSON.stringify({{ ok: false, error: 'no input field found' }});
  el.focus();
  if (el.tagName === 'TEXTAREA') {{
    const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
    setter.call(el, value);
  }} else if (el.isContentEditable) {{
    el.innerText = value;
  }} else {{
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
    setter.call(el, value);
  }}
  el.dispatchEvent(new Event('input', {{ bubbles: true }}));
  el.dispatchEvent(new Event('change', {{ bubbles: true }}));
  if (submit) {{
    if (el.form && el.form.requestSubmit) {{ el.form.requestSubmit(); }}
    else {{ el.dispatchEvent(new KeyboardEvent('keydown', {{ key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }})); }}
  }}
  return JSON.stringify({{ ok: true, tag: el.tagName.toLowerCase(), name: el.name || el.id || '' }});
}})()"#,
        selector = json!(selector),
        label = json!(label),
        value = json!(value),
        submit = json!(submit)
    );
    match cdp.evaluate(&script).await {
        Ok(raw) => {
            let parsed: Value = serde_json::from_str(raw.as_str().unwrap_or("{}")).unwrap_or_else(|_| json!({ "ok": false }));
            if parsed["ok"].as_bool() != Some(true) {
                return ToolOutcome::fail(parsed["error"].as_str().unwrap_or("typing failed").to_string());
            }
            if submit {
                tokio::time::sleep(Duration::from_millis(900)).await;
            }
            ToolOutcome::ok_data(
                format!("Typed {} characters into <{}>{}.", value.chars().count(), parsed["tag"].as_str().unwrap_or("input"), if submit { " and submitted" } else { "" }),
                json!({ "field": parsed, "submitted": submit }),
            )
        }
        Err(error) => ToolOutcome::fail(error),
    }
}

pub async fn browser_screenshot(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let full_page = arg_bool(args, "full_page", true);
    let mut guard = match acquire(state).await {
        Ok(guard) => guard,
        Err(error) => return ToolOutcome::fail(error),
    };
    let Some(cdp) = guard.as_mut() else {
        return ToolOutcome::fail("browser is not available");
    };
    let shot = match cdp
        .call(
            "Page.captureScreenshot",
            json!({ "format": "png", "fromSurface": true, "captureBeyondViewport": full_page }),
        )
        .await
    {
        Ok(result) => result,
        Err(error) => return ToolOutcome::fail(error),
    };
    let Some(encoded) = shot.get("data").and_then(|v| v.as_str()) else {
        return ToolOutcome::fail("the browser returned no screenshot data");
    };
    let Ok(bytes) = base64::engine::general_purpose::STANDARD.decode(encoded) else {
        return ToolOutcome::fail("could not decode the screenshot");
    };
    let dir = state.settings.get().artifacts_dir();
    let _ = std::fs::create_dir_all(&dir);
    let stamp = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let path = dir.join(format!("browser-{stamp}.png"));
    if let Err(error) = std::fs::write(&path, &bytes) {
        return ToolOutcome::fail(format!("cannot save screenshot: {error}"));
    }
    let path_str = path.to_string_lossy().to_string();
    let artifact = register_artifact(state, tctx, "image", Some(&path_str), "Browser screenshot", json!({ "bytes": bytes.len() }));
    let title = cdp.page_summary().await.ok().and_then(|s| s["title"].as_str().map(String::from)).unwrap_or_default();
    ToolOutcome::ok_data(
        format!("Screenshot saved: {path_str} (page: {title}). Use send_image with this path to show it to the user."),
        json!({ "path": path_str, "title": title }),
    )
    .with_artifacts(vec![artifact])
}

pub async fn browser_eval(state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let script = arg_str(args, "script").unwrap_or_default();
    if script.trim().is_empty() {
        return ToolOutcome::fail("script is required");
    }
    let mut guard = match acquire(state).await {
        Ok(guard) => guard,
        Err(error) => return ToolOutcome::fail(error),
    };
    let Some(cdp) = guard.as_mut() else {
        return ToolOutcome::fail("browser is not available");
    };
    match cdp.evaluate(&script).await {
        Ok(value) => {
            let text = match &value {
                Value::String(s) => s.clone(),
                other => other.to_string(),
            };
            ToolOutcome::ok_data(clip(&text, 8000), json!({ "result": value }))
        }
        Err(error) => ToolOutcome::fail(error),
    }
}

pub async fn browser_wait(state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let selector = arg_str(args, "selector").unwrap_or_default();
    let text = arg_str(args, "text").unwrap_or_default();
    let timeout_ms = arg_u64(args, "timeout_ms", 15_000).clamp(500, 60_000);
    if selector.is_empty() && text.is_empty() {
        return ToolOutcome::fail("provide selector or text to wait for");
    }
    let mut guard = match acquire(state).await {
        Ok(guard) => guard,
        Err(error) => return ToolOutcome::fail(error),
    };
    let Some(cdp) = guard.as_mut() else {
        return ToolOutcome::fail("browser is not available");
    };
    let script = format!(
        "(() => {{ const s = {}; const t = {}; if (s && document.querySelector(s)) return 'yes'; if (t && (document.body ? document.body.innerText : '').toLowerCase().includes(t.toLowerCase())) return 'yes'; return 'no'; }})()",
        json!(selector),
        json!(text)
    );
    let deadline = tokio::time::Instant::now() + Duration::from_millis(timeout_ms);
    loop {
        if let Ok(value) = cdp.evaluate(&script).await {
            if value.as_str() == Some("yes") {
                return ToolOutcome::ok(format!("Found within {} ms.", timeout_ms));
            }
        }
        if tokio::time::Instant::now() >= deadline {
            return ToolOutcome::fail(format!("timed out after {timeout_ms} ms waiting for the content"));
        }
        tokio::time::sleep(Duration::from_millis(350)).await;
    }
}

pub async fn browser_close(state: &Arc<AppState>, _tctx: &TurnCtx, _args: &Value) -> ToolOutcome {
    let mut guard = state.browser.inner.lock().await;
    if let Some(mut cdp) = guard.take() {
        let port_path = port_file(state);
        if cdp.child.is_some() {
            let _ = cdp.ws.close(None).await;
            if let Some(child) = cdp.child.as_mut() {
                let _ = child.kill().await;
            }
            let _ = std::fs::remove_file(&port_path);
        } else {
            let closed = cdp.call("Browser.close", json!({})).await.is_ok();
            let _ = cdp.ws.close(None).await;
            if closed {
                let _ = std::fs::remove_file(&port_path);
            }
        }
        ToolOutcome::ok("Browser closed.")
    } else {
        ToolOutcome::ok("No browser session was open.")
    }
}
