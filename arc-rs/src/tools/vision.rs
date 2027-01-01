//! Vision tools: screen capture, showing images to the user, and asking a
//! vision-capable model about an image.

use super::fs::{arg_str, arg_u64};
use super::shell::run_command;
use super::{register_artifact, resolve_path, AppState, ToolOutcome, TurnCtx};
use base64::Engine;
use serde_json::{json, Value};
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

#[cfg(windows)]
fn powershell(script: &str) -> Vec<String> {
    vec![
        "-NoProfile".into(),
        "-NonInteractive".into(),
        "-ExecutionPolicy".into(),
        "Bypass".into(),
        "-Command".into(),
        script.to_string(),
    ]
}

pub async fn capture_screen(
    state: &Arc<AppState>,
    monitor: u64,
    region: Option<&str>,
) -> Result<(String, u32, u32), String> {
    let dir = state.settings.get().artifacts_dir();
    let _ = std::fs::create_dir_all(&dir);
    let stamp = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let path = dir.join(format!("screen-{stamp}.png"));
    #[cfg(not(windows))]
    {
        let _ = (monitor, region);
        let target = path.to_string_lossy().to_string();
        let candidates: Vec<(&str, Vec<String>)> = if cfg!(target_os = "macos") {
            vec![("screencapture", vec!["-x".into(), target.clone()])]
        } else {
            vec![
                ("gnome-screenshot", vec!["-f".into(), target.clone()]),
                ("scrot", vec![target.clone()]),
                ("grim", vec![target.clone()]),
                ("import", vec!["-window".into(), "root".into(), target.clone()]),
            ]
        };
        let mut last_err = String::new();
        for (program, args) in candidates {
            match run_command(program, &args, None, 30).await {
                Ok(result) if result.code == 0 && path.is_file() => {
                    return Ok((target, 0, 0));
                }
                Ok(result) => {
                    last_err = format!(
                        "{program}: {}",
                        super::clip(&format!("{} {}", result.stderr, result.stdout), 120)
                    )
                }
                Err(error) => last_err = error,
            }
        }
        return Err(format!(
            "screen capture is unavailable ({last_err}); install gnome-screenshot, scrot or grim"
        ));
    }
    #[cfg(windows)]
    {
    let path_str = path.to_string_lossy().replace('\'', "''");
    let region_code = match region {
        Some(raw) if !raw.trim().is_empty() => {
            let parts: Vec<i64> = raw
                .split(',')
                .filter_map(|p| p.trim().parse::<i64>().ok())
                .collect();
            if parts.len() != 4 {
                return Err("region must be 'x,y,width,height'".into());
            }
            format!("$b = New-Object System.Drawing.Rectangle({}, {}, {}, {})", parts[0], parts[1], parts[2], parts[3])
        }
        _ => match monitor {
            0 => "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen".to_string(),
            1 => "$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds".to_string(),
            n => format!(
                "$s = [System.Windows.Forms.Screen]::AllScreens; if ($s.Length -ge {n}) {{ $b = $s[{idx}].Bounds }} else {{ $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds }}",
                idx = n.saturating_sub(1)
            ),
        },
    };
    let overlay = crate::desktop::cursor_overlay_position();
    let cursor_code = match overlay {
        Some((cx, cy, color)) => {
            let (r, g, b) = crate::desktop::parse_hex_color(&color);
            format!(
                "$arcX = {cx} - $b.X; $arcY = {cy} - $b.Y; if ($arcX -ge 0 -and $arcY -ge 0 -and $arcX -lt $b.Width -and $arcY -lt $b.Height) {{ $arcPts = @((New-Object System.Drawing.Point($arcX, $arcY)), (New-Object System.Drawing.Point(($arcX - 14), ($arcY - 8))), (New-Object System.Drawing.Point(($arcX - 9), $arcY)), (New-Object System.Drawing.Point(($arcX - 14), ($arcY + 8)))); $g.FillPolygon((New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(235, {r}, {g}, {b}))), $arcPts); $arcPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(230, 255, 255, 255), 1); $g.DrawPolygon($arcPen, $arcPts); $arcPen.Dispose() }} "
            )
        }
        None => String::new(),
    };
    let script = format!(
        "Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; Add-Type -TypeDefinition 'using System.Runtime.InteropServices; public class ArcDpi {{ [DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware(); }}'; [ArcDpi]::SetProcessDPIAware() | Out-Null; {region_code}; $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; $g = [System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); {cursor_code}$bmp.Save('{path_str}', [System.Drawing.Imaging.ImageFormat]::Png); $g.Dispose(); $bmp.Dispose(); Write-Output (\"$($b.Width)x$($b.Height)\")"
    );
    let result = run_command("powershell", &powershell(&script), None, 30).await?;
    if result.code != 0 || !path.is_file() {
        return Err(format!(
            "screen capture failed: {}",
            super::clip(&format!("{} {}", result.stderr, result.stdout), 300)
        ));
    }
    let size = result.stdout.trim().to_string();
    let (width, height) = size
        .split_once('x')
        .map(|(w, h)| (w.trim().parse::<u32>().unwrap_or(0), h.trim().parse::<u32>().unwrap_or(0)))
        .unwrap_or((0, 0));
    Ok((path.to_string_lossy().to_string(), width, height))
    }
}

pub async fn screen_capture(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let monitor = arg_u64(args, "monitor", 1);
    let region = arg_str(args, "region");
    let label = arg_str(args, "label").unwrap_or_else(|| "Screen capture".into());
    match capture_screen(state, monitor, region.as_deref()).await {
        Ok((path, width, height)) => {
            let artifact = register_artifact(state, tctx, "image", Some(&path), &label, json!({ "width": width, "height": height }));
            ToolOutcome::ok_data(
                format!("Screenshot saved: {path} ({width}x{height}). Use send_image with this path to show it to the user, or screen_describe to read it."),
                json!({ "path": path, "width": width, "height": height }),
            )
            .with_artifacts(vec![artifact])
        }
        Err(error) => ToolOutcome::fail(error),
    }
}

fn mime_for(path: &std::path::Path) -> Option<&'static str> {
    let ext = path.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default();
    match ext.as_str() {
        "png" => Some("image/png"),
        "jpg" | "jpeg" => Some("image/jpeg"),
        "webp" => Some("image/webp"),
        "gif" => Some("image/gif"),
        "bmp" => Some("image/bmp"),
        _ => None,
    }
}

pub async fn send_image(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let raw = arg_str(args, "path").unwrap_or_default();
    if raw.trim().is_empty() {
        return ToolOutcome::fail("path is required");
    }
    let target = resolve_path(&tctx.workspace(), &raw);
    if !target.is_file() {
        return ToolOutcome::fail(format!("image not found: {}", target.display()));
    }
    if mime_for(&target).is_none() {
        return ToolOutcome::fail(format!(
            "{} is not a supported image (png, jpg, webp, gif, bmp)",
            target.display()
        ));
    }
    let caption = arg_str(args, "caption").unwrap_or_default();
    let label = if caption.trim().is_empty() {
        target.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_else(|| "Image".into())
    } else {
        caption.clone()
    };
    let path = target.to_string_lossy().to_string();
    let artifact = register_artifact(state, tctx, "image", Some(&path), &label, json!({ "caption": caption }));
    ToolOutcome::ok_data(
        format!("Image shown to the user: {path}{}", if caption.is_empty() { String::new() } else { format!(" — {caption}") }),
        json!({ "path": path, "label": label }),
    )
    .with_artifacts(vec![artifact])
}

/// Extract text from an image with the Windows OCR engine (WinRT). Used as a
/// local fallback when the cloud vision model is unavailable.
#[cfg(windows)]
pub async fn ocr_image(path: &std::path::Path) -> Result<String, String> {
    const SCRIPT: &str = r#"Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
function Await($task, $type) {
    $method = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
    $net = $method.MakeGenericMethod($type).Invoke($null, @($task))
    $net.Wait(-1) | Out-Null
    $net.Result
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) {
    $lang = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Select-Object -First 1
    if ($lang) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang) }
}
if (-not $engine) { Write-Error 'no OCR language is installed'; exit 1 }
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('__PATH__')) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
($result.Lines | ForEach-Object { $_.Text }) -join [Environment]::NewLine
"#;
    let target = path.to_string_lossy().replace('\'', "''");
    let script = SCRIPT.replace("__PATH__", &target);
    let result = run_command("powershell", &powershell(&script), None, 45).await?;
    if result.code != 0 {
        return Err(format!(
            "OCR failed: {}",
            super::clip(&format!("{} {}", result.stderr, result.stdout), 240)
        ));
    }
    let text = result.stdout.trim().to_string();
    if text.is_empty() {
        return Err("OCR found no text in the image".into());
    }
    Ok(text.chars().take(6000).collect())
}

#[cfg(not(windows))]
pub async fn ocr_image(path: &std::path::Path) -> Result<String, String> {
    let _ = path;
    Err("the OCR fallback is only available on Windows".into())
}

pub async fn screen_describe(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let settings = state.settings.get();
    if !settings.vision_allow_cloud_upload {
        return ToolOutcome::fail(
            "sending images to the vision model is disabled (vision.allow_cloud_upload = false)",
        );
    }
    let question = arg_str(args, "question")
        .unwrap_or_else(|| "Describe the screen and any open dialog. Include any visible text, buttons and their labels.".into());
    let (path, _width, _height) = match arg_str(args, "image_path").filter(|p| !p.trim().is_empty()) {
        Some(raw) => {
            let target = resolve_path(&tctx.workspace(), &raw);
            if !target.is_file() {
                return ToolOutcome::fail(format!("image not found: {}", target.display()));
            }
            (target.to_string_lossy().to_string(), 0, 0)
        }
        None => {
            let monitor = arg_u64(args, "monitor", 1);
            match capture_screen(state, monitor, None).await {
                Ok(captured) => captured,
                Err(error) => return ToolOutcome::fail(error),
            }
        }
    };
    let target = std::path::PathBuf::from(&path);
    let Some(mime) = mime_for(&target) else {
        return ToolOutcome::fail(format!("{path} is not a supported image"));
    };
    let Ok(bytes) = std::fs::read(&target) else {
        return ToolOutcome::fail(format!("cannot read {path}"));
    };
    if bytes.len() > 12 * 1024 * 1024 {
        return ToolOutcome::fail(format!("{path} is too large to send to the vision model ({} bytes)", bytes.len()));
    }
    let data_url = format!(
        "data:{mime};base64,{}",
        base64::engine::general_purpose::STANDARD.encode(&bytes)
    );
    let messages = vec![
        json!({
            "role": "system",
            "content": "You are a precise vision assistant. Answer the question about the image concisely and concretely, quoting any visible text exactly."
        }),
        json!({
            "role": "user",
            "content": [
                { "type": "text", "text": question },
                { "type": "image_url", "image_url": { "url": data_url } }
            ]
        }),
    ];
    match state.llm.complete("vision", &messages, 1500, 0.2, true).await {
        Ok(outcome) => {
            let text = outcome.text.trim().to_string();
            let reply = if text.is_empty() { "The vision model returned no description.".to_string() } else { text.clone() };
            ToolOutcome::ok_data(reply, json!({ "image": path, "answer": text, "model": outcome.model }))
        }
        Err(error) => {
            let error_text = error.to_string();
            match ocr_image(&target).await {
                Ok(text) => {
                    let reply = format!(
                        "The vision model is unavailable right now ({error_text}), so this is the text read from the image by local OCR:\n{text}"
                    );
                    ToolOutcome::ok_data(
                        reply,
                        json!({ "image": path, "answer": text, "engine": "ocr", "vision_error": error_text }),
                    )
                }
                Err(ocr_error) => ToolOutcome::fail(format!(
                    "vision model failed: {error_text}; local OCR fallback also failed: {ocr_error}"
                )),
            }
        }
    }
}
