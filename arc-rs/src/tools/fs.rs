//! Filesystem tools: list, read, write, mkdir, move, delete, search, patch.

use super::{clip, resolve_path, AppState, ToolOutcome, TurnCtx};
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

pub fn arg_str(args: &Value, key: &str) -> Option<String> {
    args.get(key).and_then(|v| v.as_str()).map(|s| s.to_string())
}

pub fn arg_bool(args: &Value, key: &str, default: bool) -> bool {
    args.get(key).and_then(|v| v.as_bool()).unwrap_or(default)
}

pub fn arg_u64(args: &Value, key: &str, default: u64) -> u64 {
    args.get(key)
        .and_then(|v| v.as_u64().or_else(|| v.as_i64().map(|i| i.max(0) as u64)).or_else(|| v.as_f64().map(|f| f.max(0.0) as u64)))
        .unwrap_or(default)
}

fn civil_from_days(days: i64) -> (i64, u32, u32) {
    let z = days + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = (z - era * 146097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (if m <= 2 { y + 1 } else { y }, m, d)
}

pub fn fmt_time(time: SystemTime) -> String {
    let secs = time.duration_since(UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0);
    let days = secs.div_euclid(86400);
    let rem = secs.rem_euclid(86400);
    let (y, m, d) = civil_from_days(days);
    format!("{y:04}-{m:02}-{d:02} {:02}:{:02}", rem / 3600, (rem % 3600) / 60)
}

pub fn glob_match(pattern: &str, text: &str) -> bool {
    fn inner(p: &[char], t: &[char]) -> bool {
        match p.first() {
            None => t.is_empty(),
            Some('*') => inner(&p[1..], t) || (!t.is_empty() && inner(p, &t[1..])),
            Some('?') => !t.is_empty() && inner(&p[1..], &t[1..]),
            Some(c) => !t.is_empty() && t[0].to_lowercase().eq(c.to_lowercase()) && inner(&p[1..], &t[1..]),
        }
    }
    let p: Vec<char> = pattern.chars().collect();
    let t: Vec<char> = text.chars().collect();
    inner(&p, &t)
}

fn human_size(bytes: u64) -> String {
    const UNITS: [&str; 5] = ["B", "KB", "MB", "GB", "TB"];
    let mut value = bytes as f64;
    let mut unit = 0;
    while value >= 1024.0 && unit < UNITS.len() - 1 {
        value /= 1024.0;
        unit += 1;
    }
    if unit == 0 {
        format!("{bytes} B")
    } else {
        format!("{value:.1} {}", UNITS[unit])
    }
}

pub async fn fs_list(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let raw = arg_str(args, "path").unwrap_or_default();
    let target = resolve_path(&tctx.workspace(), &raw);
    if !target.exists() {
        return ToolOutcome::fail(format!("path not found: {}", target.display()));
    }
    if !target.is_dir() {
        return ToolOutcome::fail(format!("not a directory: {}", target.display()));
    }
    let pattern = arg_str(args, "pattern").unwrap_or_else(|| "*".into());
    let recursive = arg_bool(args, "recursive", false);
    let hidden = arg_bool(args, "include_hidden", false);
    let limit = arg_u64(args, "limit", 200).min(2000) as usize;

    let mut entries: Vec<Value> = Vec::new();
    let mut lines: Vec<String> = Vec::new();
    let mut queue: Vec<(PathBuf, usize)> = vec![(target.clone(), 0)];
    while let Some((dir, depth)) = queue.pop() {
        if entries.len() >= limit {
            break;
        }
        let Ok(read) = fs::read_dir(&dir) else { continue };
        let mut children: Vec<PathBuf> = read.filter_map(|e| e.ok().map(|e| e.path())).collect();
        children.sort_by_key(|p| p.file_name().map(|n| n.to_string_lossy().to_lowercase()).unwrap_or_default());
        for path in children {
            let name = path.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
            if !hidden && name.starts_with('.') {
                continue;
            }
            if name == "node_modules" || name == ".git" || name == "target" || name == "__pycache__" {
                continue;
            }
            let Ok(meta) = fs::metadata(&path) else { continue };
            let is_dir = meta.is_dir();
            if !glob_match(&pattern, &name) && !(pattern == "*") {
                if !(is_dir && recursive) {
                    continue;
                }
            }
            if pattern != "*" && !is_dir && !glob_match(&pattern, &name) {
                continue;
            }
            let modified = meta.modified().map(fmt_time).unwrap_or_default();
            let rel = path.strip_prefix(&target).map(|p| p.to_string_lossy().to_string()).unwrap_or_else(|_| name.clone());
            let size = if is_dir { 0 } else { meta.len() };
            entries.push(json!({
                "name": name,
                "path": path.to_string_lossy(),
                "kind": if is_dir { "dir" } else { "file" },
                "size": size,
                "modified": modified,
            }));
            if is_dir {
                lines.push(format!("[DIR]  {rel}/"));
            } else {
                lines.push(format!("[FILE] {rel}  ({}, {modified})", human_size(size)));
            }
            if entries.len() >= limit {
                break;
            }
            if recursive && is_dir && depth < 8 {
                queue.push((path, depth + 1));
            }
        }
    }
    let summary = if lines.is_empty() {
        format!("No entries matched in {}", target.display())
    } else {
        format!("{} entries in {}:\n{}", lines.len(), target.display(), lines.join("\n"))
    };
    ToolOutcome::ok_data(summary, json!({ "path": target.to_string_lossy(), "entries": entries }))
}

pub async fn fs_read(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let raw = arg_str(args, "path").unwrap_or_default();
    if raw.trim().is_empty() {
        return ToolOutcome::fail("path is required");
    }
    let target = resolve_path(&tctx.workspace(), &raw);
    if !target.is_file() {
        return ToolOutcome::fail(format!("file not found: {}", target.display()));
    }
    let offset = arg_u64(args, "offset", 0) as usize;
    let limit = arg_u64(args, "limit", 200_000).min(2_097_152) as usize;
    let Ok(bytes) = fs::read(&target) else {
        return ToolOutcome::fail(format!("cannot read {}", target.display()));
    };
    let total = bytes.len();
    let sample = &bytes[..bytes.len().min(4096)];
    if sample.contains(&0) {
        return ToolOutcome::fail(format!(
            "{} looks like a binary file ({}); use screen_ocr or screen_describe for images",
            target.display(),
            human_size(total as u64)
        ));
    }
    let slice = &bytes[offset.min(total)..(offset + limit).min(total)];
    let text = String::from_utf8_lossy(slice).to_string();
    let header = format!(
        "{} ({} bytes, showing {}-{} of {})\n",
        target.display(),
        total,
        offset.min(total),
        (offset + limit).min(total),
        total
    );
    ToolOutcome::ok_data(format!("{header}{text}"), json!({
        "path": target.to_string_lossy(),
        "total_bytes": total,
        "offset": offset,
        "text": text,
    }))
}

pub async fn fs_write(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let raw = arg_str(args, "path").unwrap_or_default();
    if raw.trim().is_empty() {
        return ToolOutcome::fail("path is required");
    }
    let Some(content) = args.get("content").and_then(|v| v.as_str()) else {
        return ToolOutcome::fail("content is required");
    };
    let target = resolve_path(&tctx.workspace(), &raw);
    let max_bytes = state.settings.get().max_write_bytes;
    if content.len() as u64 > max_bytes {
        return ToolOutcome::fail(format!(
            "refusing to write {} bytes (limit {})",
            content.len(),
            max_bytes
        ));
    }
    let mode = arg_str(args, "mode").unwrap_or_else(|| "overwrite".into());
    let create_dirs = arg_bool(args, "create_dirs", true);
    if create_dirs {
        if let Some(parent) = target.parent() {
            if let Err(error) = fs::create_dir_all(parent) {
                return ToolOutcome::fail(format!("cannot create {}: {error}", parent.display()));
            }
        }
    }
    let result = if mode == "append" {
        use std::io::Write;
        fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(&target)
            .and_then(|mut file| file.write_all(content.as_bytes()))
    } else {
        fs::write(&target, content.as_bytes())
    };
    match result {
        Ok(_) => ToolOutcome::ok_data(
            format!("Wrote {} bytes to {}", content.len(), target.display()),
            json!({ "path": target.to_string_lossy(), "bytes": content.len(), "mode": mode }),
        ),
        Err(error) => ToolOutcome::fail(format!("cannot write {}: {error}", target.display())),
    }
}

pub async fn fs_mkdir(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let raw = arg_str(args, "path").unwrap_or_default();
    if raw.trim().is_empty() {
        return ToolOutcome::fail("path is required");
    }
    let target = resolve_path(&tctx.workspace(), &raw);
    match fs::create_dir_all(&target) {
        Ok(_) => ToolOutcome::ok_data(
            format!("Created directory {}", target.display()),
            json!({ "path": target.to_string_lossy() }),
        ),
        Err(error) => ToolOutcome::fail(format!("cannot create {}: {error}", target.display())),
    }
}

pub async fn fs_move(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let source = resolve_path(&tctx.workspace(), &arg_str(args, "source").unwrap_or_default());
    let destination = resolve_path(&tctx.workspace(), &arg_str(args, "destination").unwrap_or_default());
    if !source.exists() {
        return ToolOutcome::fail(format!("source not found: {}", source.display()));
    }
    let overwrite = arg_bool(args, "overwrite", false);
    if destination.exists() {
        if !overwrite {
            return ToolOutcome::fail(format!("destination already exists: {} (pass overwrite=true to replace)", destination.display()));
        }
        let _ = if destination.is_dir() {
            fs::remove_dir_all(&destination)
        } else {
            fs::remove_file(&destination)
        };
    }
    if let Some(parent) = destination.parent() {
        let _ = fs::create_dir_all(parent);
    }
    match fs::rename(&source, &destination) {
        Ok(_) => ToolOutcome::ok_data(
            format!("Moved {} -> {}", source.display(), destination.display()),
            json!({ "source": source.to_string_lossy(), "destination": destination.to_string_lossy() }),
        ),
        Err(error) => {
            // Rename across drives fails on Windows; fall back to copy + remove.
            let copied = if source.is_dir() {
                Err(std::io::Error::other("cannot copy directories across drives"))
            } else {
                fs::copy(&source, &destination).map(|_| ())
            };
            match copied {
                Ok(_) => {
                    let _ = if source.is_dir() { fs::remove_dir_all(&source) } else { fs::remove_file(&source) };
                    ToolOutcome::ok_data(
                        format!("Moved {} -> {}", source.display(), destination.display()),
                        json!({ "source": source.to_string_lossy(), "destination": destination.to_string_lossy() }),
                    )
                }
                Err(_) => ToolOutcome::fail(format!("cannot move: {error}")),
            }
        }
    }
}

pub async fn fs_delete(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    if !arg_bool(args, "confirm", false) {
        return ToolOutcome::fail("confirm must be true: deleting is irreversible");
    }
    let recursive = arg_bool(args, "recursive", false);
    let items: Vec<String> = args
        .get("paths")
        .and_then(|v| v.as_array())
        .map(|arr| arr.iter().filter_map(|x| x.as_str().map(String::from)).collect())
        .unwrap_or_default();
    if items.is_empty() {
        return ToolOutcome::fail("paths is required");
    }
    let _ = state;
    let mut deleted: Vec<String> = Vec::new();
    let mut errors: Vec<String> = Vec::new();
    for raw in items.iter().take(200) {
        let target = resolve_path(&tctx.workspace(), raw);
        if !target.exists() {
            errors.push(format!("not found: {}", target.display()));
            continue;
        }
        let result = if target.is_dir() {
            if recursive {
                fs::remove_dir_all(&target)
            } else {
                fs::remove_dir(&target)
            }
        } else {
            fs::remove_file(&target)
        };
        match result {
            Ok(_) => deleted.push(target.to_string_lossy().to_string()),
            Err(error) => errors.push(format!("{}: {error}", target.display())),
        }
    }
    if deleted.is_empty() && !errors.is_empty() {
        return ToolOutcome::fail(errors.join("; "));
    }
    let mut message = format!("Deleted {} item(s): {}", deleted.len(), deleted.join(", "));
    if !errors.is_empty() {
        message.push_str(&format!("\nFailed: {}", errors.join("; ")));
    }
    ToolOutcome::ok_data(message, json!({ "deleted": deleted, "errors": errors }))
}

fn walk_files(root: &Path, depth: usize, out: &mut Vec<PathBuf>, cap: usize) {
    if out.len() >= cap || depth > 10 {
        return;
    }
    let Ok(read) = fs::read_dir(root) else { return };
    let mut children: Vec<PathBuf> = read.filter_map(|e| e.ok().map(|e| e.path())).collect();
    children.sort();
    for path in children {
        if out.len() >= cap {
            break;
        }
        let name = path.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
        if name == "node_modules" || name == ".git" || name == "target" || name == "__pycache__" || name == ".venv" {
            continue;
        }
        let Ok(meta) = fs::symlink_metadata(&path) else { continue };
        if meta.is_dir() {
            walk_files(&path, depth + 1, out, cap);
        } else if meta.is_file() {
            out.push(path);
        }
    }
}

pub async fn fs_search(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let query = arg_str(args, "query").unwrap_or_default();
    if query.trim().is_empty() {
        return ToolOutcome::fail("query is required");
    }
    let raw_path = arg_str(args, "path").unwrap_or_default();
    let root = resolve_path(&tctx.workspace(), &raw_path);
    if !root.is_dir() {
        return ToolOutcome::fail(format!("directory not found: {}", root.display()));
    }
    let mode = arg_str(args, "mode").unwrap_or_else(|| "content".into());
    let max_results = arg_u64(args, "max_results", 50).min(500) as usize;
    let extensions: Vec<String> = args
        .get("extensions")
        .and_then(|v| v.as_array())
        .map(|arr| arr.iter().filter_map(|x| x.as_str().map(|s| s.to_lowercase())).collect())
        .unwrap_or_default();

    let mut files: Vec<PathBuf> = Vec::new();
    walk_files(&root, 0, &mut files, 5000);
    let mut matches: Vec<Value> = Vec::new();
    let mut lines: Vec<String> = Vec::new();
    let needle = query.to_lowercase();
    for file in files {
        if matches.len() >= max_results {
            break;
        }
        let name = file.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
        let ext = file.extension().map(|e| format!(".{}", e.to_string_lossy().to_lowercase())).unwrap_or_default();
        if !extensions.is_empty() && !extensions.iter().any(|e| e == &ext || e == ext.trim_start_matches('.')) {
            continue;
        }
        if mode == "name" {
            if glob_match(&query, &name) || name.to_lowercase().contains(&needle) {
                let rel = file.strip_prefix(&root).map(|p| p.to_string_lossy().to_string()).unwrap_or_else(|_| name.clone());
                matches.push(json!({ "path": file.to_string_lossy(), "name": name }));
                lines.push(rel);
            }
            continue;
        }
        let Ok(meta) = fs::metadata(&file) else { continue };
        if meta.len() > 2_000_000 {
            continue;
        }
        let Ok(bytes) = fs::read(&file) else { continue };
        if bytes[..bytes.len().min(2048)].contains(&0) {
            continue;
        }
        let text = String::from_utf8_lossy(&bytes);
        for (index, line) in text.lines().enumerate() {
            if line.to_lowercase().contains(&needle) {
                let rel = file.strip_prefix(&root).map(|p| p.to_string_lossy().to_string()).unwrap_or_else(|_| name.clone());
                let entry = format!("{}:{}: {}", rel, index + 1, clip(line.trim(), 240));
                lines.push(entry.clone());
                matches.push(json!({ "path": file.to_string_lossy(), "line": index + 1, "text": clip(line.trim(), 240) }));
                if matches.len() >= max_results {
                    break;
                }
            }
        }
    }
    if lines.is_empty() {
        return ToolOutcome::ok_data(format!("No matches for '{query}' in {}", root.display()), json!({ "matches": [] }));
    }
    let summary = format!("{} match(es) for '{query}' in {}:\n{}", lines.len(), root.display(), lines.join("\n"));
    ToolOutcome::ok_data(summary, json!({ "matches": matches }))
}

pub async fn code_apply_patch(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let raw = arg_str(args, "path").unwrap_or_default();
    if raw.trim().is_empty() {
        return ToolOutcome::fail("path is required");
    }
    let target = resolve_path(&tctx.workspace(), &raw);
    let create_if_missing = arg_bool(args, "create_if_missing", false);
    if let Some(content) = args.get("content").and_then(|v| v.as_str()) {
        let max_bytes = state.settings.get().max_write_bytes;
        if content.len() as u64 > max_bytes {
            return ToolOutcome::fail(format!("refusing to write {} bytes (limit {max_bytes})", content.len()));
        }
        if let Some(parent) = target.parent() {
            let _ = fs::create_dir_all(parent);
        }
        return match fs::write(&target, content.as_bytes()) {
            Ok(_) => ToolOutcome::ok_data(
                format!("Replaced {} ({} bytes)", target.display(), content.len()),
                json!({ "path": target.to_string_lossy(), "bytes": content.len() }),
            ),
            Err(error) => ToolOutcome::fail(format!("cannot write {}: {error}", target.display())),
        };
    }
    let Some(find) = args.get("find").and_then(|v| v.as_str()) else {
        return ToolOutcome::fail("provide either `find`+`replace` or `content`");
    };
    let replace = args.get("replace").and_then(|v| v.as_str()).unwrap_or("");
    if !target.exists() {
        if create_if_missing {
            if let Some(parent) = target.parent() {
                let _ = fs::create_dir_all(parent);
            }
            return match fs::write(&target, replace.as_bytes()) {
                Ok(_) => ToolOutcome::ok_data(
                    format!("Created {} ({} bytes)", target.display(), replace.len()),
                    json!({ "path": target.to_string_lossy(), "created": true }),
                ),
                Err(error) => ToolOutcome::fail(format!("cannot write {}: {error}", target.display())),
            };
        }
        return ToolOutcome::fail(format!("file not found: {}", target.display()));
    }
    let Ok(text) = fs::read_to_string(&target) else {
        return ToolOutcome::fail(format!("cannot read {} as UTF-8 text", target.display()));
    };
    let occurrences = text.matches(find).count();
    if occurrences != 1 {
        return ToolOutcome::fail(format!(
            "the anchor must appear exactly once in {} — found {occurrences} occurrence(s); nothing was written",
            target.display()
        ));
    }
    let updated = text.replacen(find, replace, 1);
    match fs::write(&target, updated.as_bytes()) {
        Ok(_) => ToolOutcome::ok_data(
            format!("Patched {} (replaced {} chars with {})", target.display(), find.len(), replace.len()),
            json!({ "path": target.to_string_lossy() }),
        ),
        Err(error) => ToolOutcome::fail(format!("cannot write {}: {error}", target.display())),
    }
}
