//! Shell and system tools. Every command runs hidden (no console window flashes)
//! with a hard timeout, and PowerShell is forced to UTF-8 so Persian output survives.

use super::fs::{arg_bool, arg_str, arg_u64};
use super::{clip, resolve_path, AppState, ToolOutcome, TurnCtx};
use serde_json::{json, Value};
use std::process::Stdio;
use std::sync::Arc;
use std::time::Duration;
use tokio::io::AsyncReadExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

pub struct CommandOutput {
    pub code: i32,
    pub stdout: String,
    pub stderr: String,
    pub timed_out: bool,
}

pub async fn run_command(
    program: &str,
    args: &[String],
    cwd: Option<&std::path::Path>,
    timeout_s: u64,
) -> Result<CommandOutput, String> {
    let mut command = tokio::process::Command::new(program);
    command.args(args);
    command.stdin(Stdio::null());
    command.stdout(Stdio::piped());
    command.stderr(Stdio::piped());
    command.env("PYTHONIOENCODING", "utf-8");
    if let Some(dir) = cwd {
        if dir.is_dir() {
            command.current_dir(dir);
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    let mut child = command.spawn().map_err(|e| format!("cannot start {program}: {e}"))?;
    let pid = child.id();
    let out_buf = Arc::new(tokio::sync::Mutex::new(Vec::new()));
    let err_buf = Arc::new(tokio::sync::Mutex::new(Vec::new()));
    let mut out_task = tokio::spawn(read_pipe(child.stdout.take(), out_buf.clone()));
    let mut err_task = tokio::spawn(read_pipe(child.stderr.take(), err_buf.clone()));
    let mut timed_out = false;
    let status = match tokio::time::timeout(Duration::from_secs(timeout_s.max(1)), child.wait()).await {
        Ok(result) => result.map_err(|e| format!("wait failed: {e}"))?,
        Err(_) => {
            timed_out = true;
            kill_tree(pid).await;
            let _ = child.kill().await;
            let _ = child.wait().await;
            std::process::ExitStatus::default()
        }
    };
    // A detached grandchild (for example `cmd /c start ...`) inherits the pipes and
    // can keep them open after the child exits. Drain what arrived, then stop waiting.
    let drained = tokio::time::timeout(Duration::from_millis(1200), async {
        let _ = (&mut out_task).await;
        let _ = (&mut err_task).await;
    })
    .await;
    if drained.is_err() {
        out_task.abort();
        err_task.abort();
    }
    let out_bytes = out_buf.lock().await.clone();
    let err_bytes = err_buf.lock().await.clone();
    Ok(CommandOutput {
        code: status.code().unwrap_or(-1),
        stdout: String::from_utf8_lossy(&out_bytes).to_string(),
        stderr: String::from_utf8_lossy(&err_bytes).to_string(),
        timed_out,
    })
}

async fn read_pipe<R: tokio::io::AsyncRead + Unpin>(
    pipe: Option<R>,
    buf: Arc<tokio::sync::Mutex<Vec<u8>>>,
) {
    let Some(pipe) = pipe else { return };
    let mut reader = tokio::io::BufReader::new(pipe);
    let mut chunk = [0u8; 8192];
    loop {
        match reader.read(&mut chunk).await {
            Ok(0) | Err(_) => break,
            Ok(n) => buf.lock().await.extend_from_slice(&chunk[..n]),
        }
    }
}

/// Kill the whole process tree so a timed-out command cannot leave children holding the pipes.
#[cfg(windows)]
async fn kill_tree(pid: Option<u32>) {
    let Some(pid) = pid else { return };
    let mut cmd = tokio::process::Command::new("taskkill");
    cmd.args(["/PID", &pid.to_string(), "/T", "/F"]);
    cmd.stdin(Stdio::null());
    cmd.stdout(Stdio::null());
    cmd.stderr(Stdio::null());
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    let _ = tokio::time::timeout(Duration::from_secs(5), cmd.status()).await;
}

#[cfg(not(windows))]
async fn kill_tree(_pid: Option<u32>) {}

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

/// Run a command through bash (or sh when bash is missing) on Linux and macOS.
#[cfg(not(windows))]
async fn run_posix(
    command: &str,
    cwd: Option<&std::path::Path>,
    timeout_s: u64,
) -> Result<CommandOutput, String> {
    match run_command("bash", &["-c".into(), command.to_string()], cwd, timeout_s).await {
        Err(error) if error.starts_with("cannot start bash") => {
            run_command("sh", &["-c".into(), command.to_string()], cwd, timeout_s).await
        }
        other => other,
    }
}

fn decode_ps(output: &str) -> String {
    let trimmed = output.trim_end_matches(['\r', '\n']).to_string();
    trimmed
}

fn format_output(result: &CommandOutput, label: &str) -> ToolOutcome {
    let stdout = decode_ps(&result.stdout);
    let stderr = decode_ps(&result.stderr);
    let mut body = String::new();
    if !stdout.is_empty() {
        body.push_str(&stdout);
    }
    if !stderr.is_empty() {
        if !body.is_empty() {
            body.push('\n');
        }
        body.push_str("[stderr]\n");
        body.push_str(&stderr);
    }
    if body.is_empty() {
        body = "(no output)".to_string();
    }
    let clipped = clip(&body, 24_000);
    if result.timed_out {
        return ToolOutcome::ok_data(
            format!("{label} timed out after the timeout; partial output:\n{clipped}"),
            json!({ "code": -1, "timed_out": true, "stdout": stdout, "stderr": stderr }),
        )
        .with_error_flag();
    }
    let header = format!("exit code {}\n{clipped}", result.code);
    let mut outcome = ToolOutcome::ok_data(header, json!({
        "code": result.code,
        "timed_out": false,
        "stdout": clip(&stdout, 60_000),
        "stderr": clip(&stderr, 20_000),
    }));
    if result.code != 0 {
        outcome.ok = false;
        outcome.error = Some(format!("command exited with code {}", result.code));
    }
    outcome
}

trait OutcomeExt {
    fn with_error_flag(self) -> Self;
}
impl OutcomeExt for ToolOutcome {
    fn with_error_flag(mut self) -> Self {
        self.ok = false;
        if self.error.is_none() {
            self.error = Some("the command timed out".into());
        }
        self
    }
}

pub async fn shell_run(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    if !state.settings.get().allow_shell {
        return ToolOutcome::fail("shell access is disabled by policy");
    }
    let command = arg_str(args, "command").unwrap_or_default();
    if command.trim().is_empty() {
        return ToolOutcome::fail("command is required");
    }
    let cwd = match arg_str(args, "cwd") {
        Some(raw) if !raw.trim().is_empty() => resolve_path(&tctx.workspace(), &raw),
        _ => tctx.workspace(),
    };
    let timeout_s = arg_u64(args, "timeout_s", 120).clamp(1, 600);
    let fail_on_error = arg_bool(args, "fail_on_error", true);
    #[cfg(windows)]
    {
        let prelude = format!(
            "$ErrorActionPreference = '{}'; [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; $OutputEncoding = [System.Text.Encoding]::UTF8; $ProgressPreference = 'SilentlyContinue'; ",
            if fail_on_error { "Stop" } else { "Continue" }
        );
        let script = format!("{prelude}{command}");
        match run_command("powershell", &powershell(&script), Some(&cwd), timeout_s).await {
            Ok(result) => format_output(&result, "PowerShell command"),
            Err(error) => ToolOutcome::fail(error),
        }
    }
    #[cfg(not(windows))]
    {
        let prelude = if fail_on_error { "set -e; " } else { "" };
        let script = format!("{prelude}{command}");
        match run_posix(&script, Some(&cwd), timeout_s).await {
            Ok(result) => format_output(&result, "shell command"),
            Err(error) => ToolOutcome::fail(error),
        }
    }
}

pub async fn shell_run_cmd(state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    if !state.settings.get().allow_shell {
        return ToolOutcome::fail("shell access is disabled by policy");
    }
    let command = arg_str(args, "command").unwrap_or_default();
    if command.trim().is_empty() {
        return ToolOutcome::fail("command is required");
    }
    let cwd = match arg_str(args, "cwd") {
        Some(raw) if !raw.trim().is_empty() => resolve_path(&tctx.workspace(), &raw),
        _ => tctx.workspace(),
    };
    let timeout_s = arg_u64(args, "timeout_s", 120).clamp(1, 600);
    #[cfg(windows)]
    {
        let wrapped = format!("chcp 65001 >nul & {command}");
        match run_command("cmd", &["/C".into(), wrapped], Some(&cwd), timeout_s).await {
            Ok(result) => format_output(&result, "cmd command"),
            Err(error) => ToolOutcome::fail(error),
        }
    }
    #[cfg(not(windows))]
    {
        match run_posix(&command, Some(&cwd), timeout_s).await {
            Ok(result) => format_output(&result, "shell command"),
            Err(error) => ToolOutcome::fail(error),
        }
    }
}

pub async fn process_list(_state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let filter = arg_str(args, "filter").unwrap_or_default();
    let limit = arg_u64(args, "limit", 40).clamp(1, 200);
    let sort = arg_str(args, "sort").unwrap_or_else(|| "memory".into());
    let order = match sort.as_str() {
        "name" => "ProcessName",
        "cpu" => "CPU",
        _ => "WorkingSet64",
    };
    #[cfg(not(windows))]
    {
        let _ = (&order, &sort);
        let args: Vec<String> = if cfg!(target_os = "macos") {
            vec!["-axo".into(), "pid=,rss=,%cpu=,comm=".into(), "-m".into()]
        } else {
            vec!["-eo".into(), "pid=,rss=,%cpu=,comm=".into(), "--sort=-rss".into()]
        };
        let result = match run_command("ps", &args, None, 30).await {
            Ok(result) => result,
            Err(error) => return ToolOutcome::fail(error),
        };
        let needle = filter.to_lowercase();
        let mut rows: Vec<(i64, String, f64, f64)> = Vec::new();
        for line in result.stdout.lines() {
            let parts: Vec<&str> = line.split_whitespace().collect();
            if parts.len() < 4 {
                continue;
            }
            let pid = parts[0].parse::<i64>().unwrap_or(0);
            let rss_mb = parts[1].parse::<f64>().unwrap_or(0.0) / 1024.0;
            let cpu = parts[2].parse::<f64>().unwrap_or(0.0);
            let comm = parts[3..].join(" ");
            let name = comm.rsplit('/').next().unwrap_or(&comm).to_string();
            if !needle.is_empty()
                && !name.to_lowercase().contains(&needle)
                && !comm.to_lowercase().contains(&needle)
            {
                continue;
            }
            rows.push((pid, name, rss_mb, cpu));
        }
        rows.truncate(limit as usize);
        if rows.is_empty() {
            return ToolOutcome::ok_data("No processes matched.", json!({ "processes": [] }));
        }
        let lines: Vec<String> = rows
            .iter()
            .map(|(pid, name, mb, cpu)| format!("pid {pid}  {name}  {mb:.1} MB  cpu {cpu:.1}%"))
            .collect();
        let json_rows: Vec<Value> = rows
            .iter()
            .map(|(pid, name, mb, cpu)| json!({ "pid": pid, "name": name, "mem_mb": mb, "cpu": cpu }))
            .collect();
        return ToolOutcome::ok_data(
            format!("{} process(es):\n{}", rows.len(), lines.join("\n")),
            json!({ "processes": json_rows }),
        );
    }
    #[cfg(windows)]
    let filter_clause = if filter.trim().is_empty() {
        String::new()
    } else {
        format!(
            " | Where-Object {{ $_.ProcessName -like '*{}*' }}",
            filter.replace('\'', "''")
        )
    };
    #[cfg(windows)]
    {
    let script = format!(
        "$ErrorActionPreference='SilentlyContinue'; Get-Process{filter_clause} | Sort-Object {order} -Descending | Select-Object -First {limit} Id, ProcessName, @{{n='mem_mb';e={{[math]::Round($_.WorkingSet64/1MB,1)}}}}, @{{n='start';e={{ if ($_.StartTime) {{ $_.StartTime.ToString('yyyy-MM-dd HH:mm') }} else {{ '' }} }}}} | ConvertTo-Json -Compress"
    );
    match run_command("powershell", &powershell(&script), None, 40).await {
        Ok(result) => {
            let text = result.stdout.trim();
            let parsed: Value = serde_json::from_str(text).unwrap_or_else(|_| json!([]));
            let rows: Vec<Value> = match parsed {
                Value::Array(items) => items,
                Value::Object(_) => vec![parsed],
                _ => Vec::new(),
            };
            if rows.is_empty() {
                return ToolOutcome::ok_data("No processes matched.", json!({ "processes": [] }));
            }
            let lines: Vec<String> = rows
                .iter()
                .map(|row| {
                    format!(
                        "pid {}  {}  {} MB  {}",
                        row["Id"].as_i64().unwrap_or(0),
                        row["ProcessName"].as_str().unwrap_or("?"),
                        row["mem_mb"].as_f64().unwrap_or(0.0),
                        row["start"].as_str().unwrap_or("")
                    )
                })
                .collect();
            ToolOutcome::ok_data(format!("{} process(es):\n{}", rows.len(), lines.join("\n")), json!({ "processes": rows }))
        }
        Err(error) => ToolOutcome::fail(error),
    }
    }
}

pub async fn process_kill(_state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let pid = args.get("pid").and_then(|v| v.as_i64());
    let name = arg_str(args, "name");
    let force = arg_bool(args, "force", false);
    #[cfg(windows)]
    {
        let force_flag = if force { "-Force" } else { "" };
        let script = if let Some(pid) = pid {
            format!("Stop-Process -Id {pid} {force_flag} -ErrorAction Stop; 'killed pid {pid}'")
        } else if let Some(name) = name.clone().filter(|n| !n.trim().is_empty()) {
            let safe = name.replace('\'', "''");
            format!("Stop-Process -Name '{safe}' {force_flag} -ErrorAction Stop; 'killed {safe}'")
        } else {
            return ToolOutcome::fail("provide either pid or name");
        };
        match run_command("powershell", &powershell(&script), None, 30).await {
            Ok(result) if result.code == 0 => ToolOutcome::ok(decode_ps(&result.stdout)),
            Ok(result) => ToolOutcome::fail(clip(&format!("{} {}", result.stderr, result.stdout), 400)),
            Err(error) => ToolOutcome::fail(error),
        }
    }
    #[cfg(not(windows))]
    {
        let signal = if force { "-KILL" } else { "-TERM" };
        let command = if let Some(pid) = pid {
            format!("kill {signal} {pid} && echo 'killed pid {pid}'")
        } else if let Some(name) = name.clone().filter(|n| !n.trim().is_empty()) {
            let safe = name.replace('\'', "''");
            format!("pkill {signal} -f '{safe}' && echo 'killed {safe}'")
        } else {
            return ToolOutcome::fail("provide either pid or name");
        };
        match run_posix(&command, None, 15).await {
            Ok(result) if result.code == 0 => ToolOutcome::ok(decode_ps(&result.stdout)),
            Ok(result) => ToolOutcome::fail(clip(&format!("{} {}", result.stderr, result.stdout), 400)),
            Err(error) => ToolOutcome::fail(error),
        }
    }
}

pub async fn app_launch(_state: &Arc<AppState>, tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let target = arg_str(args, "target").unwrap_or_default();
    if target.trim().is_empty() {
        return ToolOutcome::fail("target is required");
    }
    let extra_args = arg_str(args, "args").unwrap_or_default();
    let cwd = match arg_str(args, "cwd") {
        Some(raw) if !raw.trim().is_empty() => Some(resolve_path(&tctx.workspace(), &raw)),
        _ => None,
    };
    let lower = target.to_lowercase();
    let is_url = lower.starts_with("http://")
        || lower.starts_with("https://")
        || lower.starts_with("file://")
        || lower.starts_with("mailto:");
    let resolved = if is_url {
        target.clone()
    } else {
        resolve_path(&tctx.workspace(), &target).to_string_lossy().to_string()
    };
    let resolved_path = std::path::Path::new(&resolved);
    let exists = !is_url && resolved_path.exists();

    // Executables are started directly so arguments and cwd apply; documents,
    // folders and URLs go through the shell's file association (start / open /
    // xdg-open) — spawning a .html or a folder directly fails on Windows.
    #[cfg(windows)]
    {
        let ext = if exists {
            resolved_path.extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase()
        } else {
            String::new()
        };
        let direct = exists && matches!(ext.as_str(), "exe" | "com");
        if !direct {
            let mut cmd = tokio::process::Command::new("cmd");
            cmd.args(["/C", "start", "", &resolved]);
            if !extra_args.trim().is_empty() {
                for piece in extra_args.split_whitespace() {
                    cmd.arg(piece);
                }
            }
            if let Some(dir) = cwd {
                cmd.current_dir(dir);
            }
            cmd.stdin(Stdio::null());
            cmd.stdout(Stdio::null());
            cmd.stderr(Stdio::piped());
            {
                use std::os::windows::process::CommandExt;
                cmd.creation_flags(CREATE_NO_WINDOW);
            }
            return match cmd.output().await {
                Ok(output) if output.status.success() => {
                    ToolOutcome::ok_data(format!("Launched {resolved}"), json!({ "target": resolved }))
                }
                Ok(output) => {
                    let detail = String::from_utf8_lossy(&output.stderr).trim().to_string();
                    let detail = if detail.is_empty() {
                        format!("start exited with code {}", output.status.code().unwrap_or(-1))
                    } else {
                        detail
                    };
                    ToolOutcome::fail(format!("cannot launch {resolved}: {detail}"))
                }
                Err(error) => ToolOutcome::fail(format!("cannot launch {resolved}: {error}")),
            };
        }
    }
    #[cfg(not(windows))]
    {
        let direct = exists && {
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                resolved_path
                    .metadata()
                    .map(|meta| meta.is_file() && (meta.permissions().mode() & 0o111) != 0)
                    .unwrap_or(false)
            }
            #[cfg(not(unix))]
            {
                resolved_path.is_file()
            }
        };
        if !direct {
            let opener = if cfg!(target_os = "macos") { "open" } else { "xdg-open" };
            let mut cmd = tokio::process::Command::new(opener);
            cmd.arg(&resolved);
            if let Some(dir) = cwd {
                cmd.current_dir(dir);
            }
            cmd.stdin(Stdio::null());
            cmd.stdout(Stdio::null());
            cmd.stderr(Stdio::piped());
            return match cmd.output().await {
                Ok(output) if output.status.success() => {
                    ToolOutcome::ok_data(format!("Launched {resolved}"), json!({ "target": resolved }))
                }
                Ok(output) => {
                    let detail = String::from_utf8_lossy(&output.stderr).trim().to_string();
                    ToolOutcome::fail(format!(
                        "cannot launch {resolved}: {} (install xdg-open / xdg-utils on Linux)",
                        if detail.is_empty() { "opener failed".to_string() } else { detail }
                    ))
                }
                Err(error) => ToolOutcome::fail(format!(
                    "cannot launch {resolved}: {error} (install xdg-open / xdg-utils on Linux)"
                )),
            };
        }
    }
    let path = std::path::PathBuf::from(&resolved);
    let mut cmd = tokio::process::Command::new(&path);
    if !extra_args.trim().is_empty() {
        for piece in extra_args.split_whitespace() {
            cmd.arg(piece);
        }
    }
    if let Some(dir) = cwd {
        cmd.current_dir(dir);
    }
    cmd.stdin(Stdio::null());
    match cmd.spawn() {
        Ok(child) => {
            let pid = child.id().unwrap_or(0);
            ToolOutcome::ok_data(
                format!("Launched {} (pid {})", path.display(), pid),
                json!({ "target": path.to_string_lossy(), "pid": pid }),
            )
        }
        Err(error) => ToolOutcome::fail(format!("cannot launch {}: {error}", path.display())),
    }
}

pub async fn system_info(_state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let section = arg_str(args, "section").unwrap_or_else(|| "all".into());
    #[cfg(not(windows))]
    {
        let _ = &section;
        let script = r#"
echo "os: $(uname -srm)"
echo "host: $(hostname 2>/dev/null || echo unknown)"
echo "user: $(whoami 2>/dev/null || echo unknown)"
echo "cores: $( (nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo unknown) )"
if [ -r /proc/meminfo ]; then
  awk '/MemTotal/ {t=$2} /MemAvailable/ {a=$2} END {printf "memory: %.1f GB total, %.1f GB available\n", t/1048576, a/1048576}' /proc/meminfo
elif command -v sysctl >/dev/null 2>&1; then
  bytes=$(sysctl -n hw.memsize 2>/dev/null || echo 0)
  awk -v b="$bytes" 'BEGIN {printf "memory: %.1f GB total\n", b/1073741824}'
fi
df -h / 2>/dev/null | awk 'NR==2 {printf "disk /: %s total, %s used, %s free (%s)\n", $2, $3, $4, $5}'
uptime 2>/dev/null | sed 's/^/uptime: /'
"#;
        return match run_command("sh", &["-c".into(), script.into()], None, 30).await {
            Ok(result) => ToolOutcome::ok_data(decode_ps(&result.stdout), json!({ "text": decode_ps(&result.stdout) })),
            Err(error) => ToolOutcome::fail(error),
        };
    }
    #[cfg(windows)]
    let script = r#"
$ErrorActionPreference='SilentlyContinue'
$out = [ordered]@{}
$os = Get-CimInstance Win32_OperatingSystem
$out.os = @{ caption = $os.Caption; version = $os.Version; build = $os.BuildNumber; arch = $env:PROCESSOR_ARCHITECTURE; computer = $env:COMPUTERNAME; user = $env:USERNAME; uptime_min = [math]::Round(((Get-Date) - $os.LastBootUpTime).TotalMinutes, 1) }
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$out.cpu = @{ name = $cpu.Name; cores = $cpu.NumberOfCores; logical = $cpu.NumberOfLogicalProcessors; load = $cpu.LoadPercentage }
$out.memory = @{ total_mb = [math]::Round($os.TotalVisibleMemorySize/1024, 0); free_mb = [math]::Round($os.FreePhysicalMemory/1024, 0) }
$out.disks = @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object { @{ drive = $_.DeviceID; label = $_.VolumeName; total_gb = [math]::Round($_.Size/1GB, 1); free_gb = [math]::Round($_.FreeSpace/1GB, 1) } })
$bat = Get-CimInstance Win32_Battery | Select-Object -First 1
if ($bat) { $out.battery = @{ charge = $bat.EstimatedChargeRemaining; status = $bat.BatteryStatus } } else { $out.battery = $null }
$out.displays = @(Get-CimInstance Win32_VideoController | ForEach-Object { @{ name = $_.Name; width = $_.CurrentHorizontalResolution; height = $_.CurrentVerticalResolution } })
$out | ConvertTo-Json -Depth 5 -Compress
"#;
    #[cfg(windows)]
    match run_command("powershell", &powershell(script), None, 40).await {
        Ok(result) => {
            let parsed: Value = serde_json::from_str(result.stdout.trim()).unwrap_or(Value::Null);
            if parsed.is_null() {
                return ToolOutcome::fail(clip(&format!("system_info failed: {}", result.stderr), 400));
            }
            let text = match section.as_str() {
                "all" => serde_json::to_string_pretty(&parsed).unwrap_or_default(),
                key => parsed.get(key).cloned().unwrap_or(Value::Null).to_string(),
            };
            ToolOutcome::ok_data(text, parsed)
        }
        Err(error) => ToolOutcome::fail(error),
    }
}

pub async fn clipboard_get(_state: &Arc<AppState>, _tctx: &TurnCtx, _args: &Value) -> ToolOutcome {
    #[cfg(windows)]
    {
        let script = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; Get-Clipboard -Raw";
        return match run_command("powershell", &powershell(script), None, 20).await {
            Ok(result) => {
                let text = result.stdout.trim_end_matches(['\r', '\n']).to_string();
                if text.is_empty() {
                    ToolOutcome::ok_data("The clipboard is empty or has no text.", json!({ "text": "" }))
                } else {
                    ToolOutcome::ok_data(clip(&text, 8000), json!({ "text": clip(&text, 60_000) }))
                }
            }
            Err(error) => ToolOutcome::fail(error),
        };
    }
    #[cfg(not(windows))]
    {
        let candidates: Vec<(&str, Vec<String>)> = if cfg!(target_os = "macos") {
            vec![("pbpaste", vec![])]
        } else {
            vec![
                ("wl-paste", vec!["--no-newline".into()]),
                ("xclip", vec!["-selection".into(), "clipboard".into(), "-o".into()]),
                ("xsel", vec!["--clipboard".into(), "--output".into()]),
            ]
        };
        let mut last_err = String::new();
        for (program, args) in candidates {
            match run_command(program, &args, None, 10).await {
                Ok(result) if result.code == 0 => {
                    let text = result.stdout.trim_end_matches(['\r', '\n']).to_string();
                    if text.is_empty() {
                        return ToolOutcome::ok_data("The clipboard is empty or has no text.", json!({ "text": "" }));
                    }
                    return ToolOutcome::ok_data(clip(&text, 8000), json!({ "text": clip(&text, 60_000) }));
                }
                Ok(result) => last_err = format!("{program}: {}", clip(&result.stderr, 120)),
                Err(error) => last_err = error,
            }
        }
        ToolOutcome::fail(format!(
            "clipboard is unavailable ({last_err}); install wl-clipboard or xclip on Linux"
        ))
    }
}

pub async fn clipboard_set(_state: &Arc<AppState>, _tctx: &TurnCtx, args: &Value) -> ToolOutcome {
    let text = args.get("text").and_then(|v| v.as_str()).unwrap_or("");
    #[cfg(not(windows))]
    {
        use tokio::io::AsyncWriteExt;
        let candidates: Vec<(&str, Vec<String>)> = if cfg!(target_os = "macos") {
            vec![("pbcopy", vec![])]
        } else {
            vec![
                ("wl-copy", vec![]),
                ("xclip", vec!["-selection".into(), "clipboard".into()]),
                ("xsel", vec!["--clipboard".into(), "--input".into()]),
            ]
        };
        let mut last_err = String::new();
        for (program, args) in candidates {
            let mut cmd = tokio::process::Command::new(program);
            cmd.args(&args)
                .stdin(Stdio::piped())
                .stdout(Stdio::null())
                .stderr(Stdio::piped());
            let mut child = match cmd.spawn() {
                Ok(child) => child,
                Err(error) => {
                    last_err = format!("{program}: {error}");
                    continue;
                }
            };
            if let Some(mut stdin) = child.stdin.take() {
                let _ = stdin.write_all(text.as_bytes()).await;
                let _ = stdin.shutdown().await;
            }
            match tokio::time::timeout(Duration::from_secs(10), child.wait()).await {
                Ok(Ok(status)) if status.success() => {
                    return ToolOutcome::ok(format!("Copied {} characters to the clipboard.", text.chars().count()));
                }
                Ok(Ok(status)) => last_err = format!("{program} exited with {status}"),
                _ => last_err = format!("{program} timed out"),
            }
        }
        return ToolOutcome::fail(format!(
            "clipboard is unavailable ({last_err}); install wl-clipboard or xclip on Linux"
        ));
    }
    #[cfg(windows)]
    {
    let temp = std::env::temp_dir().join(format!("arc-clip-{}.txt", uuid::Uuid::new_v4().simple()));
    if let Err(error) = std::fs::write(&temp, text.as_bytes()) {
        return ToolOutcome::fail(format!("cannot stage clipboard text: {error}"));
    }
    let script = format!(
        "Set-Clipboard -Value (Get-Content -Raw -Encoding UTF8 '{}'); 'ok'",
        temp.to_string_lossy().replace('\'', "''")
    );
    let result = run_command("powershell", &powershell(&script), None, 20).await;
    let _ = std::fs::remove_file(&temp);
    match result {
        Ok(r) if r.code == 0 => ToolOutcome::ok(format!("Copied {} characters to the clipboard.", text.chars().count())),
        Ok(r) => ToolOutcome::fail(clip(&format!("{} {}", r.stderr, r.stdout), 400)),
        Err(error) => ToolOutcome::fail(error),
    }
    }
}
