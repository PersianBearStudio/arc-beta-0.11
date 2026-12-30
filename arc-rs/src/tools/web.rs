//! Web tools: fetch a page as readable text, search DuckDuckGo.

use super::fs::{arg_str, arg_u64};
use super::{clip, AppState, ToolOutcome, TurnCtx};
use serde_json::{json, Value};
use std::sync::Arc;
use std::time::Duration;

fn decode_entities(text: &str) -> String {
    text.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&apos;", "'")
        .replace("&mdash;", "—")
        .replace("&ndash;", "–")
        .replace("&hellip;", "…")
        .replace("&zwnj;", "\u{200c}")
        .replace("&lrm;", "")
        .replace("&rlm;", "")
}

fn remove_blocks(html: &str, tag: &str) -> String {
    let mut out = String::with_capacity(html.len());
    let lower = html.to_lowercase();
    let open = format!("<{tag}");
    let close = format!("</{tag}");
    let mut cursor = 0usize;
    while let Some(start) = lower[cursor..].find(&open) {
        let start = cursor + start;
        out.push_str(&html[cursor..start]);
        match lower[start..].find(&close) {
            Some(end_rel) => {
                let end = start + end_rel;
                match lower[end..].find('>') {
                    Some(gt) => cursor = end + gt + 1,
                    None => cursor = html.len(),
                }
            }
            None => {
                cursor = html.len();
            }
        }
    }
    if cursor < html.len() {
        out.push_str(&html[cursor..]);
    }
    out
}

pub fn html_to_text(html: &str) -> String {
    let mut text = html.to_string();
    for tag in ["script", "style", "noscript", "svg", "head"] {
        text = remove_blocks(&text, tag);
    }
    // Drop comments.
    while let Some(start) = text.find("<!--") {
        match text[start..].find("-->") {
            Some(end) => text.replace_range(start..start + end + 3, " "),
            None => {
                text.truncate(start);
                break;
            }
        }
    }
    let mut with_breaks = String::with_capacity(text.len());
    let bytes = text.as_bytes();
    let mut index = 0usize;
    while index < bytes.len() {
        if bytes[index] == b'<' {
            if let Some(rel_end) = text[index..].find('>') {
                let tag = &text[index..=index + rel_end];
                let lower = tag.to_lowercase();
                let block = ["<br", "</p", "</div", "</li", "</tr", "</h1", "</h2", "</h3", "</h4", "</h5", "</h6", "</section", "</article", "</table", "</ul", "</ol", "<hr"];
                if block.iter().any(|b| lower.starts_with(b)) {
                    with_breaks.push('\n');
                }
                index += rel_end + 1;
                continue;
            }
        }
        let ch = text[index..].chars().next().unwrap_or(' ');
        with_breaks.push(ch);
        index += ch.len_utf8();
    }
    let decoded = decode_entities(&with_breaks);
    let mut lines: Vec<String> = Vec::new();
    for raw in decoded.lines() {
        let collapsed: String = raw.split_whitespace().collect::<Vec<_>>().join(" ");
        if collapsed.is_empty() {
            if lines.last().map(|l| !l.is_empty()).unwrap_or(false) {
                lines.push(String::new());
            }
        } else {
            lines.push(collapsed);
        }
    }
    while lines.last().map(|l| l.is_empty()).unwrap_or(false) {
        lines.pop();
    }
    lines.join("\n")
}

fn percent_encode(input: &str) -> String {
    let mut out = String::new();
    for byte in input.as_bytes() {
        let ch = *byte as char;
        if ch.is_ascii_alphanumeric() || matches!(ch, '-' | '_' | '.' | '~') {
            out.push(ch);
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}

fn percent_decode(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out: Vec<u8> = Vec::new();
    let mut index = 0usize;
    while index < bytes.len() {
        if bytes[index] == b'%' && index + 2 < bytes.len() {
            if let Ok(value) = u8::from_str_radix(&input[index + 1..index + 3], 16) {
                out.push(value);
                index += 3;
                continue;
            }
        }
        out.push(bytes[index]);
        index += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}

pub async fn web_fetch(state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    if !state.settings.get().allow_network {
        return ToolOutcome::fail("network access is disabled by policy");
    }
    let raw_url = arg_str(args, "url").unwrap_or_default();
    let url = if raw_url.starts_with("http://") || raw_url.starts_with("https://") {
        raw_url.clone()
    } else if raw_url.contains('.') && !raw_url.contains(' ') {
        format!("https://{raw_url}")
    } else {
        return ToolOutcome::fail("url must be an absolute http(s) URL");
    };
    let max_chars = arg_u64(args, "max_chars", 12_000).clamp(400, 60_000) as usize;
    let format = arg_str(args, "format").unwrap_or_else(|| "text".into());
    let response = match state
        .http
        .get(&url)
        .header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36")
        .header("Accept", "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8")
        .header("Accept-Language", "en-US,en;q=0.9,fa;q=0.8")
        .timeout(Duration::from_secs(30))
        .send()
        .await
    {
        Ok(response) => response,
        Err(error) => return ToolOutcome::fail(format!("cannot fetch {url}: {error}")),
    };
    let status = response.status();
    if !status.is_success() {
        return ToolOutcome::fail(format!("{url} answered HTTP {}", status.as_u16()));
    }
    let content_type = response
        .headers()
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .to_lowercase();
    let final_url = response.url().to_string();
    let body = match response.text().await {
        Ok(body) => body,
        Err(error) => return ToolOutcome::fail(format!("cannot read the response: {error}")),
    };
    let is_json = content_type.contains("json");
    let text = if format == "raw" || is_json {
        body.clone()
    } else if format == "html" {
        body.clone()
    } else if content_type.contains("html") || body.trim_start().starts_with('<') {
        html_to_text(&body)
    } else {
        body.clone()
    };
    let clipped = clip(&text, max_chars);
    let title = extract_title(&body);
    let header = if title.is_empty() {
        format!("{final_url} ({}, {} chars)\n", content_type, text.chars().count())
    } else {
        format!("{title}\n{final_url} ({}, {} chars)\n", content_type, text.chars().count())
    };
    ToolOutcome::ok_data(
        format!("{header}{clipped}"),
        json!({ "url": final_url, "status": status.as_u16(), "content_type": content_type, "title": title, "text": clipped }),
    )
}

fn extract_title(html: &str) -> String {
    let lower = html.to_lowercase();
    if let Some(start) = lower.find("<title") {
        if let Some(gt) = lower[start..].find('>') {
            let from = start + gt + 1;
            if let Some(end) = lower[from..].find("</title>") {
                let raw = &html[from..from + end];
                return clip(&decode_entities(raw.trim()), 200);
            }
        }
    }
    String::new()
}

pub async fn web_search(state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    if !state.settings.get().allow_network {
        return ToolOutcome::fail("network access is disabled by policy");
    }
    let query = arg_str(args, "query").unwrap_or_default();
    if query.trim().is_empty() {
        return ToolOutcome::fail("query is required");
    }
    let max_results = arg_u64(args, "max_results", 8).clamp(1, 25) as usize;
    let url = format!("https://html.duckduckgo.com/html/?q={}", percent_encode(query.trim()));
    let response = match state
        .http
        .get(&url)
        .header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36")
        .header("Accept-Language", "en-US,en;q=0.9")
        .timeout(Duration::from_secs(30))
        .send()
        .await
    {
        Ok(response) => response,
        Err(error) => return ToolOutcome::fail(format!("search failed: {error}")),
    };
    if !response.status().is_success() {
        return ToolOutcome::fail(format!("search endpoint answered HTTP {}", response.status().as_u16()));
    }
    let html = response.text().await.unwrap_or_default();
    let mut results: Vec<Value> = Vec::new();
    let mut cursor = 0usize;
    while results.len() < max_results {
        let Some(rel) = html[cursor..].find("result__a") else { break };
        let at = cursor + rel;
        let tag_start = html[..at].rfind('<').unwrap_or(at);
        let tag_end = html[at..].find('>').map(|i| at + i).unwrap_or(at);
        let tag = &html[tag_start..=tag_end.min(html.len().saturating_sub(1))];
        let href = tag
            .split("href=\"")
            .nth(1)
            .and_then(|rest| rest.split('"').next())
            .unwrap_or("");
        let mut link = href.to_string();
        if let Some(uddg) = href.split("uddg=").nth(1) {
            let encoded = uddg.split('&').next().unwrap_or("");
            link = percent_decode(encoded);
        }
        let title_end = html[tag_end..].find("</a>").map(|i| tag_end + i).unwrap_or(tag_end);
        let title = html_to_text(&html[tag_end.saturating_add(1)..title_end]);
        let snippet = {
            let after = &html[title_end..];
            match after.find("result__snippet") {
                Some(pos) => {
                    let start = title_end + pos;
                    let gt = html[start..].find('>').map(|i| start + i + 1).unwrap_or(start);
                    let end = html[gt..].find("</a>").map(|i| gt + i).unwrap_or(gt);
                    html_to_text(&html[gt..end])
                }
                None => String::new(),
            }
        };
        cursor = title_end.saturating_add(4);
        if link.starts_with("http") && !title.is_empty() {
            results.push(json!({ "title": clip(&title, 200), "url": link, "snippet": clip(&snippet, 400) }));
        }
    }
    if results.is_empty() {
        return ToolOutcome::ok_data(format!("No search results for '{query}'."), json!({ "results": [] }));
    }
    let lines: Vec<String> = results
        .iter()
        .enumerate()
        .map(|(i, item)| {
            format!(
                "{}. {}\n   {}\n   {}",
                i + 1,
                item["title"].as_str().unwrap_or(""),
                item["url"].as_str().unwrap_or(""),
                item["snippet"].as_str().unwrap_or("")
            )
        })
        .collect();
    ToolOutcome::ok_data(format!("Search results for '{query}':\n{}", lines.join("\n")), json!({ "results": results }))
}
