//! The `computer` tool: genuine mouse and keyboard control of the desktop,
//! plus window listing/focus and virtual-pointer actions.

use super::fs::{arg_bool, arg_str, arg_u64};
use super::{AppState, ToolOutcome, TurnCtx};
use serde_json::{json, Value};
use std::sync::Arc;

fn arg_i64(args: &Value, key: &str) -> Option<i64> {
    args.get(key).and_then(|value| {
        value
            .as_i64()
            .or_else(|| value.as_u64().map(|v| v as i64))
            .or_else(|| value.as_f64().map(|v| v.round() as i64))
    })
}

fn glide(x: i64, y: i64) {
    let controller = crate::desktop::controller();
    if controller.is_enabled() {
        controller.move_to(x as f64, y as f64, true);
    }
}

fn raise_target(args: &Value) -> Option<Value> {
    if let Some(hwnd) = arg_i64(args, "hwnd") {
        if hwnd > 0 {
            crate::desktop::foreground(hwnd as isize);
            return None;
        }
    }
    let title = arg_str(args, "window").unwrap_or_default();
    if title.trim().is_empty() {
        return None;
    }
    let found = crate::desktop::find_window(&title)?;
    let hwnd = found.get("hwnd").and_then(|v| v.as_i64()).unwrap_or(0);
    if hwnd > 0 {
        crate::desktop::foreground(hwnd as isize);
    }
    Some(found)
}

fn point(args: &Value) -> Option<(i64, i64)> {
    match (arg_i64(args, "x"), arg_i64(args, "y")) {
        (Some(x), Some(y)) => Some((x, y)),
        _ => None,
    }
}

pub async fn computer(state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let action = arg_str(args, "action").unwrap_or_else(|| "click".into()).trim().to_lowercase();
    let button = arg_str(args, "button").unwrap_or_else(|| "left".into());
    let restore = arg_bool(args, "restore_cursor", true);
    let cursor_on = state.settings.get().cursor_enabled;

    match action.as_str() {
        "windows" => {
            let list = tokio::task::spawn_blocking(crate::desktop::list_windows)
                .await
                .unwrap_or_default();
            let mut text = String::from("Visible windows (screen pixels):\n");
            for window in list.iter().take(40) {
                let rect = window.get("rect").and_then(|v| v.as_array()).cloned().unwrap_or_default();
                let nums: Vec<i64> = rect.iter().filter_map(|v| v.as_i64()).collect();
                let rect_text = if nums.len() == 4 {
                    format!("x={} y={} w={} h={}", nums[0], nums[1], nums[2], nums[3])
                } else {
                    String::new()
                };
                text.push_str(&format!(
                    "- hwnd={} '{}' {}\n",
                    window.get("hwnd").and_then(|v| v.as_i64()).unwrap_or(0),
                    window.get("title").and_then(|v| v.as_str()).unwrap_or(""),
                    rect_text
                ));
            }
            if list.is_empty() {
                text.push_str("(none)\n");
            }
            let _ = cursor_on;
            ToolOutcome::ok_data(text, json!({ "windows": list }))
        }
        "position" => {
            let (x, y) = crate::desktop::cursor_position();
            let foreground = crate::desktop::foreground_window();
            let pointer = crate::desktop::controller().status();
            let data = json!({
                "cursor": { "x": x, "y": y },
                "foreground": foreground,
                "virtual_pointer": pointer,
            });
            let title = foreground
                .as_ref()
                .and_then(|f| f.get("title"))
                .and_then(|v| v.as_str())
                .unwrap_or("");
            ToolOutcome::ok_data(
                format!(
                    "Real cursor at ({x}, {y}); foreground window: {}{}",
                    if title.is_empty() { "(none)" } else { title },
                    if pointer.get("enabled").and_then(|v| v.as_bool()).unwrap_or(false) {
                        format!(
                            " · virtual pointer at ({}, {})",
                            pointer["position"]["x"].as_i64().unwrap_or(0),
                            pointer["position"]["y"].as_i64().unwrap_or(0)
                        )
                    } else {
                        String::new()
                    }
                ),
                data,
            )
        }
        "move" => {
            let Some((x, y)) = point(args) else {
                return ToolOutcome::fail("move needs x and y");
            };
            let raised = tokio::task::spawn_blocking(move || {
                glide(x, y);
                crate::desktop::move_to(x as i32, y as i32);
                crate::desktop::cursor_position()
            })
            .await;
            match raised {
                Ok((cx, cy)) => ToolOutcome::ok_data(
                    format!("Moved the pointer to ({cx}, {cy})."),
                    json!({ "action": "move", "x": cx, "y": cy }),
                ),
                Err(error) => ToolOutcome::fail(format!("move failed: {error}")),
            }
        }
        "click" | "double_click" | "right_click" => {
            let raised = {
                let args = args.clone();
                tokio::task::spawn_blocking(move || raise_target(&args)).await.ok().flatten()
            };
            let Some((x, y)) = point(args) else {
                return ToolOutcome::fail(format!("{action} needs x and y (screen pixels)"));
            };
            if (x, y) == (0, 0) {
                return ToolOutcome::fail(
                    "refusing to click blindly at (0,0); locate the target with screen_capture + screen_describe or computer action=windows",
                );
            }
            let clicks = if action == "double_click" { 2 } else { arg_u64(args, "clicks", 1).clamp(1, 3) };
            let active = if action == "right_click" { "right".to_string() } else { button.clone() };
            let result = tokio::task::spawn_blocking(move || {
                glide(x, y);
                crate::desktop::controller().press();
                crate::desktop::click(x as i32, y as i32, &active, clicks as u32, restore)
            })
            .await;
            match result {
                Ok(Ok(info)) => ToolOutcome::ok_data(
                    format!(
                        "{} click x{} at ({x}, {y}).{}",
                        if action == "right_click" { "right" } else { button.as_str() },
                        clicks,
                        raised
                            .as_ref()
                            .and_then(|w| w.get("title"))
                            .and_then(|v| v.as_str())
                            .map(|t| format!(" Target window: {t}."))
                            .unwrap_or_default()
                    ),
                    json!({ "action": action, "info": info, "window": raised }),
                ),
                Ok(Err(error)) => ToolOutcome::fail(format!("{action} failed: {error}")),
                Err(error) => ToolOutcome::fail(format!("{action} task failed: {error}")),
            }
        }
        "scroll" => {
            let Some((x, y)) = point(args) else {
                return ToolOutcome::fail("scroll needs x and y");
            };
            let amount = arg_i64(args, "amount").unwrap_or(-3) as i32;
            let horizontal = arg_bool(args, "horizontal", false);
            let result = tokio::task::spawn_blocking(move || {
                glide(x, y);
                crate::desktop::scroll(x as i32, y as i32, amount, horizontal)
            })
            .await;
            match result {
                Ok(Ok(info)) => ToolOutcome::ok_data(
                    format!("Scrolled {amount} notch(es) at ({x}, {y})."),
                    json!({ "action": "scroll", "info": info }),
                ),
                Ok(Err(error)) => ToolOutcome::fail(format!("scroll failed: {error}")),
                Err(error) => ToolOutcome::fail(format!("scroll task failed: {error}")),
            }
        }
        "drag" => {
            let Some((x, y)) = point(args) else {
                return ToolOutcome::fail("drag needs a start (x, y)");
            };
            let (Some(to_x), Some(to_y)) = (arg_i64(args, "to_x"), arg_i64(args, "to_y")) else {
                return ToolOutcome::fail("drag needs to_x and to_y");
            };
            let active = button.clone();
            let result = tokio::task::spawn_blocking(move || {
                glide(x, y);
                crate::desktop::drag(x as i32, y as i32, to_x as i32, to_y as i32, &active, restore)
            })
            .await;
            match result {
                Ok(Ok(info)) => ToolOutcome::ok_data(
                    format!("Dragged from ({x}, {y}) to ({to_x}, {to_y})."),
                    json!({ "action": "drag", "info": info }),
                ),
                Ok(Err(error)) => ToolOutcome::fail(format!("drag failed: {error}")),
                Err(error) => ToolOutcome::fail(format!("drag task failed: {error}")),
            }
        }
        "type" => {
            let text = arg_str(args, "text").unwrap_or_default();
            if text.is_empty() {
                return ToolOutcome::fail("type needs text");
            }
            let focus_first = arg_bool(args, "focus_first", false);
            if focus_first {
                if let Some((x, y)) = point(args) {
                    let _ = tokio::task::spawn_blocking(move || {
                        glide(x, y);
                        crate::desktop::click(x as i32, y as i32, "left", 1, true)
                    })
                    .await;
                    tokio::time::sleep(std::time::Duration::from_millis(120)).await;
                }
            }
            let result = tokio::task::spawn_blocking(move || crate::desktop::type_text(&text)).await;
            match result {
                Ok(Ok(count)) => ToolOutcome::ok_data(
                    format!("Typed {count} character(s)."),
                    json!({ "action": "type", "characters": count }),
                ),
                Ok(Err(error)) => ToolOutcome::fail(format!("type failed: {error}")),
                Err(error) => ToolOutcome::fail(format!("type task failed: {error}")),
            }
        }
        "key" => {
            let keys = arg_str(args, "keys").unwrap_or_default();
            if keys.trim().is_empty() {
                return ToolOutcome::fail("key needs keys, e.g. 'enter', 'ctrl+s', 'alt+f4'");
            }
            let raised = {
                let args = args.clone();
                tokio::task::spawn_blocking(move || raise_target(&args)).await.ok().flatten()
            };
            let result = tokio::task::spawn_blocking(move || crate::desktop::press_keys(&keys)).await;
            match result {
                Ok(Ok(chord)) => ToolOutcome::ok_data(
                    format!("Pressed {chord}."),
                    json!({ "action": "key", "keys": chord, "window": raised }),
                ),
                Ok(Err(error)) => ToolOutcome::fail(format!("key failed: {error}")),
                Err(error) => ToolOutcome::fail(format!("key task failed: {error}")),
            }
        }
        other => ToolOutcome::fail(format!(
            "unknown action '{other}'; expected one of move, click, double_click, right_click, type, key, scroll, drag, windows, position"
        )),
    }
}
