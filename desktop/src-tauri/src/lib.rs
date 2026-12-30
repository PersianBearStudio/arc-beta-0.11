//! A.R.C desktop shell — native launcher (Rust + Tauri 2).
//!
//! Responsibilities, in order:
//!   1. Look for the local Python kernel on 127.0.0.1:8760 (`/api/health`).
//!   2. If it is not running, start it hidden from the project checkout and wait
//!      until it answers, so the UI connects on its first attempt.
//!   3. Host the React control surface in a native WebView2 window.
//!   4. Stop the kernel again on exit — but only when this shell started it.

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const KERNEL_HOST: &str = "127.0.0.1";
const KERNEL_PORT: u16 = 8760;
const HEALTH_TIMEOUT_MS: u64 = 400;
const STARTUP_WAIT: Duration = Duration::from_secs(75);

/// A Windows job object that terminates every process inside it the moment the
/// last handle to it closes — i.e. when this shell exits, crashes or is killed.
#[cfg(windows)]
mod job {
    use std::ffi::c_void;
    use std::os::windows::io::AsRawHandle;
    use std::process::Child;
    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };

    pub fn bind_to_shell(child: &Child) -> Option<usize> {
        unsafe {
            let handle = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if handle.is_null() {
                return None;
            }
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let configured = SetInformationJobObject(
                handle,
                JobObjectExtendedLimitInformation,
                &info as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION as *const c_void,
                std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            );
            let assigned = configured != 0
                && AssignProcessToJobObject(handle, child.as_raw_handle() as HANDLE) != 0;
            if assigned {
                Some(handle as usize)
            } else {
                CloseHandle(handle);
                None
            }
        }
    }

    pub fn close(handle: usize) {
        unsafe {
            CloseHandle(handle as HANDLE);
        }
    }
}

/// The kernel process this shell started (if any). Shared with the exit handler.
#[derive(Clone, Default)]
struct KernelHandle {
    child: Arc<Mutex<Option<Child>>>,
    #[cfg(windows)]
    job: Arc<Mutex<Option<usize>>>,
}

impl KernelHandle {
    fn set(&self, child: Child) {
        #[cfg(windows)]
        {
            let bound = job::bind_to_shell(&child);
            if let Ok(mut slot) = self.job.lock() {
                *slot = bound;
            }
        }
        if let Ok(mut slot) = self.child.lock() {
            *slot = Some(child);
        }
    }

    /// Terminate the whole kernel process tree. On Windows the venv `python.exe`
    /// is a launcher that spawns the real interpreter, so killing just the direct
    /// child would leave the server running — `taskkill /T` takes the tree down.
    fn stop(&self) {
        let child = self.child.lock().ok().and_then(|mut slot| slot.take());
        let Some(mut child) = child else { return };
        let pid = child.id();
        #[cfg(windows)]
        {
            let job = self.job.lock().ok().and_then(|mut slot| slot.take());
            if let Some(handle) = job {
                job::close(handle);
                let _ = child.wait();
                return;
            }
            let mut kill = Command::new("taskkill");
            kill.args(["/F", "/T", "/PID", &pid.to_string()]);
            kill.stdin(Stdio::null());
            kill.stdout(Stdio::null());
            kill.stderr(Stdio::null());
            #[cfg(windows)]
            {
                use std::os::windows::process::CommandExt;
                const CREATE_NO_WINDOW: u32 = 0x0800_0000;
                kill.creation_flags(CREATE_NO_WINDOW);
            }
            if kill.status().is_ok() {
                let _ = child.wait();
                return;
            }
        }
        let _ = child.kill();
        let _ = child.wait();
    }
}

/// True when the kernel answers `GET /api/health` with HTTP 200.
fn kernel_healthy() -> bool {
    let Ok(addr) = format!("{KERNEL_HOST}:{KERNEL_PORT}").parse::<SocketAddr>() else {
        return false;
    };
    let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(HEALTH_TIMEOUT_MS))
    else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(900)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(900)));
    let request = format!(
        "GET /api/health HTTP/1.1\r\nHost: {KERNEL_HOST}:{KERNEL_PORT}\r\nConnection: close\r\n\r\n"
    );
    if stream.write_all(request.as_bytes()).is_err() {
        return false;
    }
    let mut buf = [0u8; 128];
    let Ok(read) = stream.read(&mut buf) else {
        return false;
    };
    let head = String::from_utf8_lossy(&buf[..read]);
    head.starts_with("HTTP/1.1 200") || head.starts_with("HTTP/1.0 200")
}

fn is_project_root(path: &Path) -> bool {
    path.join("arc").join("__main__.py").is_file()
}

/// Locate the checkout that contains the Python kernel.
///
/// Order: explicit `ARC_ROOT`, then the executable's ancestors (works for
/// `desktop/src-tauri/target/release/arc-desktop.exe`), then the working
/// directory, then the usual install locations.
fn find_project_root() -> Option<PathBuf> {
    if let Ok(explicit) = std::env::var("ARC_ROOT") {
        let candidate = PathBuf::from(explicit);
        if is_project_root(&candidate) {
            return Some(candidate);
        }
    }
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        let mut cursor = exe.parent().map(Path::to_path_buf);
        while let Some(dir) = cursor {
            candidates.push(dir.clone());
            cursor = dir.parent().map(Path::to_path_buf);
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        candidates.push(cwd);
    }
    if let Ok(home) = std::env::var("USERPROFILE") {
        candidates.push(PathBuf::from(&home).join("arc"));
        candidates.push(PathBuf::from(&home).join("A.R.C"));
    }
    candidates.into_iter().find(|dir| is_project_root(dir))
}

fn python_executable(root: &Path) -> PathBuf {
    let venv = root.join(".venv").join("Scripts").join("python.exe");
    if venv.is_file() {
        return venv;
    }
    PathBuf::from("python")
}

/// The native Rust core, when it has been built (`scripts/build-core.ps1`).
fn rust_core(root: &Path) -> Option<PathBuf> {
    let candidates = [
        root.join("bin").join("arc-core.exe"),
        root.join("arc-rs").join("target").join("release").join("arc-core.exe"),
    ];
    candidates.into_iter().find(|path| path.is_file())
}

fn spawn_kernel(root: &Path) -> std::io::Result<Child> {
    let log_dir = root.join("data").join("logs");
    let _ = std::fs::create_dir_all(&log_dir);
    let log_path = log_dir.join("desktop-kernel.log");
    let stdout = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)?;
    let stderr = stdout.try_clone()?;

    let mut command = if let Some(core) = rust_core(root) {
        println!("launching the native Rust core: {}", core.display());
        let mut command = Command::new(core);
        command
            .arg("serve")
            .arg("--host")
            .arg(KERNEL_HOST)
            .arg("--port")
            .arg(KERNEL_PORT.to_string());
        command
    } else {
        println!("the Rust core is not built; falling back to the Python kernel");
        let mut command = Command::new(python_executable(root));
        command
            .arg("-m")
            .arg("arc")
            .arg("serve")
            .arg("--host")
            .arg(KERNEL_HOST)
            .arg("--port")
            .arg(KERNEL_PORT.to_string())
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1");
        command
    };
    command
        .current_dir(root)
        .stdin(Stdio::null())
        .stdout(Stdio::from(stdout))
        .stderr(Stdio::from(stderr));
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    command.spawn()
}

fn ensure_kernel(handle: KernelHandle) {
    if kernel_healthy() {
        println!("A.R.C kernel is already running on {KERNEL_HOST}:{KERNEL_PORT}");
        return;
    }
    let Some(root) = find_project_root() else {
        eprintln!(
            "A.R.C kernel checkout not found — set ARC_ROOT to the folder that contains arc/__main__.py"
        );
        return;
    };
    match spawn_kernel(&root) {
        Ok(child) => {
            println!("started the A.R.C kernel from {}", root.display());
            handle.set(child);
        }
        Err(error) => {
            eprintln!("could not start the A.R.C kernel: {error}");
            return;
        }
    }
    let deadline = Instant::now() + STARTUP_WAIT;
    while Instant::now() < deadline {
        if kernel_healthy() {
            println!("A.R.C kernel is ready on http://{KERNEL_HOST}:{KERNEL_PORT}");
            return;
        }
        thread::sleep(Duration::from_millis(350));
    }
    eprintln!("the A.R.C kernel did not answer within {}s", STARTUP_WAIT.as_secs());
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let handle = KernelHandle::default();
    let boot_handle = handle.clone();

    let app = tauri::Builder::default()
        .setup(move |app| {
            println!("A.R.C desktop shell ready (identifier: {})", app.config().identifier);
            thread::spawn(move || ensure_kernel(boot_handle));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building the A.R.C desktop shell");

    app.run(move |_app_handle, event| {
        if let tauri::RunEvent::Exit = event {
            handle.stop();
        }
    });
}
