//! Desktop control: genuine mouse/keyboard input through Win32 `SendInput`,
//! window listing/focus, and the always-on-top virtual pointer that glides
//! alongside the user's real mouse without ever taking focus.

use serde_json::{json, Value};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

pub fn available() -> bool {
    cfg!(windows)
}

fn now_s() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

// ---------------------------------------------------------------------------
// Pure motion + key parsing (testable everywhere)
// ---------------------------------------------------------------------------

struct Spring {
    x: f64,
    y: f64,
    vx: f64,
    vy: f64,
    tx: f64,
    ty: f64,
    angle: f64,
}

const STIFFNESS: f64 = 190.0;
const DAMPING: f64 = 24.0;
const SETTLE_DISTANCE: f64 = 0.8;
const SETTLE_SPEED: f64 = 24.0;
const TURN_SPEED: f64 = 40.0;

impl Spring {
    fn new(x: f64, y: f64) -> Self {
        Self { x, y, vx: 0.0, vy: 0.0, tx: x, ty: y, angle: 0.0 }
    }

    fn distance(&self) -> f64 {
        ((self.tx - self.x).powi(2) + (self.ty - self.y).powi(2)).sqrt()
    }

    fn speed(&self) -> f64 {
        (self.vx * self.vx + self.vy * self.vy).sqrt()
    }

    fn settled(&self) -> bool {
        self.distance() < SETTLE_DISTANCE && self.speed() < SETTLE_SPEED
    }

    fn step(&mut self, dt: f64) {
        if dt <= 0.0 {
            return;
        }
        let dt = dt.min(0.05);
        let ax = STIFFNESS * (self.tx - self.x) - DAMPING * self.vx;
        let ay = STIFFNESS * (self.ty - self.y) - DAMPING * self.vy;
        self.vx += ax * dt;
        self.vy += ay * dt;
        self.x += self.vx * dt;
        self.y += self.vy * dt;
        let speed = self.speed();
        if self.distance() < SETTLE_DISTANCE && speed < SETTLE_SPEED {
            self.x = self.tx;
            self.y = self.ty;
            self.vx = 0.0;
            self.vy = 0.0;
        } else if speed > TURN_SPEED {
            self.angle = self.vy.atan2(self.vx);
        }
    }
}

pub fn parse_hex_color(text: &str) -> (u8, u8, u8) {
    let hex = text.trim().trim_start_matches('#');
    if hex.len() == 6 {
        if let (Ok(r), Ok(g), Ok(b)) = (
            u8::from_str_radix(&hex[0..2], 16),
            u8::from_str_radix(&hex[2..4], 16),
            u8::from_str_radix(&hex[4..6], 16),
        ) {
            return (r, g, b);
        }
    }
    (46, 230, 214)
}

fn normalize_key_token(token: &str) -> String {
    let mut norm: String = token
        .trim()
        .to_lowercase()
        .chars()
        .filter(|ch| !matches!(ch, ' ' | '-' | '_'))
        .collect();
    if let Some(rest) = norm.strip_prefix("vk") {
        norm = rest.to_string();
    }
    match norm.as_str() {
        "control" => "ctrl".into(),
        "menu" => "alt".into(),
        "lwin" | "rwin" | "cmd" => "win".into(),
        "return" => "enter".into(),
        "escape" => "esc".into(),
        "back" => "backspace".into(),
        "prior" => "pageup".into(),
        "next" => "pagedown".into(),
        "snapshot" => "printscreen".into(),
        "del" => "delete".into(),
        "ins" => "insert".into(),
        "spacebar" => "space".into(),
        other => other,
    }
    .to_string()
}

fn named_vk(name: &str) -> Option<u32> {
    Some(match name {
        "enter" => 0x0D,
        "tab" => 0x09,
        "esc" => 0x1B,
        "space" => 0x20,
        "backspace" => 0x08,
        "delete" => 0x2E,
        "insert" => 0x2D,
        "home" => 0x24,
        "end" => 0x23,
        "pageup" => 0x21,
        "pagedown" => 0x22,
        "up" => 0x26,
        "down" => 0x28,
        "left" => 0x25,
        "right" => 0x27,
        "capslock" => 0x14,
        "printscreen" => 0x2C,
        "pause" => 0x13,
        "apps" | "menu" => 0x5D,
        "f1" => 0x70,
        "f2" => 0x71,
        "f3" => 0x72,
        "f4" => 0x73,
        "f5" => 0x74,
        "f6" => 0x75,
        "f7" => 0x76,
        "f8" => 0x77,
        "f9" => 0x78,
        "f10" => 0x79,
        "f11" => 0x7A,
        "f12" => 0x7B,
        "plus" => 0xBB,
        "minus" => 0xBD,
        "comma" => 0xBC,
        "period" => 0xBE,
        "slash" => 0xBF,
        "semicolon" => 0xBA,
        "quote" => 0xDE,
        "backtick" => 0xC0,
        "lbracket" => 0xDB,
        "rbracket" => 0xDD,
        "backslash" => 0xDC,
        _ => return None,
    })
}

/// Split "ctrl+shift+s" into (modifier vks, key vk).
pub fn parse_keys(combo: &str) -> (Vec<u32>, Option<u32>) {
    let mut modifiers: Vec<u32> = Vec::new();
    let mut key: Option<u32> = None;
    for token in combo.split('+').map(str::trim).filter(|t| !t.is_empty()) {
        let norm = normalize_key_token(token);
        match norm.as_str() {
            "ctrl" => modifiers.push(0x11),
            "shift" => modifiers.push(0x10),
            "alt" => modifiers.push(0x12),
            "win" => modifiers.push(0x5B),
            _ => {
                if let Some(vk) = named_vk(&norm) {
                    key = Some(vk);
                    continue;
                }
                let chars: Vec<char> = norm.chars().collect();
                if chars.len() == 1 {
                    let ch = chars[0];
                    if ch.is_ascii_alphanumeric() {
                        key = Some(ch.to_ascii_uppercase() as u32);
                    } else {
                        key = Some(match ch {
                            '+' => 0xBB,
                            '-' => 0xBD,
                            ',' => 0xBC,
                            '.' => 0xBE,
                            '/' => 0xBF,
                            ';' => 0xBA,
                            '\'' => 0xDE,
                            '`' => 0xC0,
                            '[' => 0xDB,
                            ']' => 0xDD,
                            '\\' => 0xDC,
                            '=' => 0xBB,
                            _ => 0,
                        });
                    }
                }
            }
        }
    }
    (modifiers, key.filter(|vk| *vk != 0))
}

fn is_extended_vk(vk: u32) -> bool {
    matches!(vk, 0x24 | 0x23 | 0x21 | 0x22 | 0x26 | 0x28 | 0x25 | 0x27 | 0x2D | 0x2E | 0x2C | 0x5D)
}

// ---------------------------------------------------------------------------
// Sprite rasteriser (BGRA premultiplied, 64x64, tip at 32,32)
// ---------------------------------------------------------------------------

const SPRITE: usize = 64;
const HOTSPOT: f64 = 32.0;

fn point_in_poly(x: f64, y: f64, poly: &[(f64, f64)]) -> bool {
    let mut inside = false;
    let n = poly.len();
    let mut j = n - 1;
    for i in 0..n {
        let (xi, yi) = poly[i];
        let (xj, yj) = poly[j];
        if ((yi > y) != (yj > y)) && (x < (xj - xi) * (y - yi) / (yj - yi) + xi) {
            inside = !inside;
        }
        j = i;
    }
    inside
}

fn edge_distance(x: f64, y: f64, poly: &[(f64, f64)]) -> f64 {
    let mut best = f64::MAX;
    let n = poly.len();
    for i in 0..n {
        let (ax, ay) = poly[i];
        let (bx, by) = poly[(i + 1) % n];
        let (dx, dy) = (bx - ax, by - ay);
        let len2 = dx * dx + dy * dy;
        let t = if len2 <= f64::EPSILON {
            0.0
        } else {
            (((x - ax) * dx + (y - ay) * dy) / len2).clamp(0.0, 1.0)
        };
        let px = ax + t * dx;
        let py = ay + t * dy;
        let dist = ((x - px).powi(2) + (y - py).powi(2)).sqrt();
        if dist < best {
            best = dist;
        }
    }
    best
}

/// Render the chevron pointer into `buf` (64*64*4 BGRA premultiplied, top-down).
fn render_sprite(buf: &mut [u8], angle: f64, pressed: bool, color: (u8, u8, u8)) {
    let scale = if pressed { 0.86 } else { 1.0 };
    let base = [(0.0f64, 0.0f64), (-14.0, -8.0), (-9.0, 0.0), (-14.0, 8.0)];
    let poly: Vec<(f64, f64)> = base.iter().map(|(x, y)| (x * scale, y * scale)).collect();
    let (sin_a, cos_a) = (angle.sin(), angle.cos());
    let (tr, tg, tb) = (color.0 as f64, color.1 as f64, color.2 as f64);
    let (vr, vg, vb) = (139.0, 92.0, 246.0);
    for py in 0..SPRITE {
        for px in 0..SPRITE {
            let mut cov_fill = 0.0;
            let mut cov_line = 0.0;
            let mut cov_shadow = 0.0;
            for sy in 0..2 {
                for sx in 0..2 {
                    let gx = px as f64 + 0.25 + sx as f64 * 0.5 - HOTSPOT;
                    let gy = py as f64 + 0.25 + sy as f64 * 0.5 - HOTSPOT;
                    let sdx = gx - 2.0;
                    let sdy = gy - 3.0;
                    let slx = sdx * cos_a + sdy * sin_a;
                    let sly = -sdx * sin_a + sdy * cos_a;
                    if point_in_poly(slx, sly, &poly) {
                        cov_shadow += 1.0;
                    }
                    let lx = gx * cos_a + gy * sin_a;
                    let ly = -gx * sin_a + gy * cos_a;
                    if point_in_poly(lx, ly, &poly) {
                        cov_fill += 1.0;
                        if edge_distance(lx, ly, &poly) < 1.25 * scale {
                            cov_line += 1.0;
                        }
                    }
                }
            }
            let fill_a: f64 = cov_fill / 4.0;
            let shadow_a: f64 = (cov_shadow / 4.0) * 0.32;
            let gx = px as f64 + 0.5 - HOTSPOT;
            let gy = py as f64 + 0.5 - HOTSPOT;
            let lx = gx * cos_a + gy * sin_a;
            let t = (-lx / (14.0 * scale)).clamp(0.0, 1.0);
            let mut r = tr + (vr - tr) * t;
            let mut g = tg + (vg - tg) * t;
            let mut b = tb + (vb - tb) * t;
            if fill_a > 0.0 {
                let line_share = (cov_line / 4.0) / fill_a.max(1e-6);
                let mix = (line_share * 0.92).clamp(0.0, 1.0);
                r = r + (255.0 - r) * mix;
                g = g + (255.0 - g) * mix;
                b = b + (255.0 - b) * mix;
            }
            let alpha = fill_a + shadow_a * (1.0 - fill_a);
            if alpha <= 0.0 {
                buf[(py * SPRITE + px) * 4] = 0;
                buf[(py * SPRITE + px) * 4 + 1] = 0;
                buf[(py * SPRITE + px) * 4 + 2] = 0;
                buf[(py * SPRITE + px) * 4 + 3] = 0;
                continue;
            }
            let idx = (py * SPRITE + px) * 4;
            buf[idx] = (b * fill_a).round().clamp(0.0, 255.0) as u8;
            buf[idx + 1] = (g * fill_a).round().clamp(0.0, 255.0) as u8;
            buf[idx + 2] = (r * fill_a).round().clamp(0.0, 255.0) as u8;
            buf[idx + 3] = (alpha * 255.0).round().clamp(0.0, 255.0) as u8;
        }
    }
}

// ---------------------------------------------------------------------------
// Public controller
// ---------------------------------------------------------------------------

pub struct CursorController {
    enabled: AtomicBool,
    stop: AtomicBool,
    spring: Mutex<Spring>,
    color: Mutex<String>,
    wiggle_until: Mutex<f64>,
    press_until: Mutex<f64>,
    thread: Mutex<Option<std::thread::JoinHandle<()>>>,
    error: Mutex<String>,
}

static CONTROLLER: OnceLock<CursorController> = OnceLock::new();

pub fn controller() -> &'static CursorController {
    CONTROLLER.get_or_init(|| CursorController {
        enabled: AtomicBool::new(false),
        stop: AtomicBool::new(false),
        spring: Mutex::new(Spring::new(0.0, 0.0)),
        color: Mutex::new(String::new()),
        wiggle_until: Mutex::new(0.0),
        press_until: Mutex::new(0.0),
        thread: Mutex::new(None),
        error: Mutex::new(String::new()),
    })
}

impl CursorController {
    pub fn is_enabled(&self) -> bool {
        self.enabled.load(Ordering::SeqCst)
    }

    fn accent(&self) -> (u8, u8, u8) {
        let raw = self.color.lock().map(|c| c.clone()).unwrap_or_default();
        parse_hex_color(&raw)
    }

    pub fn status(&self) -> Value {
        let (x, y, moving) = match self.spring.lock() {
            Ok(spring) => (spring.x.round() as i64, spring.y.round() as i64, !spring.settled()),
            Err(_) => (0, 0, false),
        };
        let error = self.error.lock().map(|e| e.clone()).unwrap_or_default();
        let color = self.color.lock().map(|c| c.clone()).unwrap_or_default();
        json!({
            "enabled": self.is_enabled(),
            "available": available(),
            "color": color,
            "position": { "x": x, "y": y },
            "moving": moving,
            "error": error,
        })
    }

    pub fn set_enabled(&self, enabled: bool, color: Option<&str>) -> Value {
        if let Some(color) = color {
            if !color.trim().is_empty() {
                if let Ok(mut slot) = self.color.lock() {
                    *slot = color.trim().to_string();
                }
            }
        }
        if enabled && !self.is_enabled() {
            if !available() {
                if let Ok(mut slot) = self.error.lock() {
                    *slot = "the virtual pointer needs Windows".into();
                }
                return self.status();
            }
            self.enabled.store(true, Ordering::SeqCst);
            self.stop.store(false, Ordering::SeqCst);
            if let Ok(mut slot) = self.error.lock() {
                slot.clear();
            }
            let handle = std::thread::Builder::new()
                .name("arc-cursor".into())
                .spawn(|| cursor_thread());
            match handle {
                Ok(handle) => {
                    if let Ok(mut slot) = self.thread.lock() {
                        *slot = Some(handle);
                    }
                }
                Err(error) => {
                    self.enabled.store(false, Ordering::SeqCst);
                    if let Ok(mut slot) = self.error.lock() {
                        *slot = format!("could not start the pointer thread: {error}");
                    }
                }
            }
        } else if !enabled && self.is_enabled() {
            self.enabled.store(false, Ordering::SeqCst);
            self.stop.store(true, Ordering::SeqCst);
            if let Ok(mut slot) = self.thread.lock() {
                if let Some(handle) = slot.take() {
                    let _ = handle.join();
                }
            }
            self.stop.store(false, Ordering::SeqCst);
        }
        self.status()
    }

    pub fn aim(&self, x: f64, y: f64) {
        if let Ok(mut spring) = self.spring.lock() {
            spring.tx = x;
            spring.ty = y;
        }
    }

    pub fn move_to(&self, x: f64, y: f64, wait: bool) -> bool {
        if !self.is_enabled() {
            if let Ok(mut spring) = self.spring.lock() {
                spring.x = x;
                spring.y = y;
                spring.tx = x;
                spring.ty = y;
            }
            return true;
        }
        self.aim(x, y);
        if !wait {
            return false;
        }
        let deadline = std::time::Instant::now() + Duration::from_millis(1200);
        loop {
            let settled = self.spring.lock().map(|s| s.settled()).unwrap_or(true);
            if settled {
                return true;
            }
            if std::time::Instant::now() >= deadline {
                return false;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
    }

    pub fn wiggle(&self, seconds: f64) {
        let until = now_s() + seconds.clamp(0.1, 5.0);
        if let Ok(mut slot) = self.wiggle_until.lock() {
            *slot = (*slot).max(until);
        }
    }

    pub fn press(&self) {
        if let Ok(mut slot) = self.press_until.lock() {
            *slot = now_s() + 0.14;
        }
    }

    pub fn demo(&self) -> Value {
        if !self.is_enabled() {
            return json!({ "ok": false, "error": "the virtual pointer is off", "status": self.status() });
        }
        let (x, y) = self
            .spring
            .lock()
            .map(|s| (s.x.round() as f64, s.y.round() as f64))
            .unwrap_or((200.0, 200.0));
        let points = [(x + 150.0, y - 50.0), (x + 190.0, y + 70.0), (x + 30.0, y + 100.0), (x, y)];
        for (px, py) in points {
            self.move_to(px, py, true);
            self.press();
            std::thread::sleep(Duration::from_millis(60));
        }
        json!({ "ok": true, "status": self.status() })
    }
}

/// The visible pointer position while it is on (used to stamp screenshots).
pub fn cursor_overlay_position() -> Option<(i32, i32, String)> {
    let controller = controller();
    if !controller.is_enabled() {
        return None;
    }
    let spring = controller.spring.lock().ok()?;
    let color = controller.color.lock().map(|c| c.clone()).unwrap_or_default();
    Some((spring.x.round() as i32, spring.y.round() as i32, color))
}

#[cfg(windows)]
fn cursor_thread() {
    use windows_sys::Win32::Foundation::{HWND, POINT, SIZE};
    use windows_sys::Win32::Graphics::Gdi::{
        CreateCompatibleDC, CreateDIBSection, DeleteDC, DeleteObject, SelectObject, AC_SRC_ALPHA, AC_SRC_OVER,
        BITMAPINFO, BITMAPINFOHEADER, BLENDFUNCTION, DIB_RGB_COLORS, HDC, HGDIOBJ,
    };
    use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, GetCursorPos, PeekMessageW,
        RegisterClassExW, ShowWindow, TranslateMessage, UpdateLayeredWindow, MSG, PM_REMOVE, SW_SHOWNOACTIVATE,
        ULW_ALPHA, WNDCLASSEXW, WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST,
        WS_EX_TRANSPARENT, WS_POPUP,
    };
    use windows_sys::core::PCWSTR;

    ensure_dpi();
    let controller = controller();
    let class_name: Vec<u16> = "ArcVirtualCursor\0".encode_utf16().collect();
    let title: Vec<u16> = "A.R.C pointer\0".encode_utf16().collect();
    unsafe {
        let hinstance = GetModuleHandleW(std::ptr::null());
        let wc = WNDCLASSEXW {
            cbSize: std::mem::size_of::<WNDCLASSEXW>() as u32,
            style: 0,
            lpfnWndProc: Some(cursor_wndproc),
            cbClsExtra: 0,
            cbWndExtra: 0,
            hInstance: hinstance,
            hIcon: std::ptr::null_mut(),
            hCursor: std::ptr::null_mut(),
            hbrBackground: std::ptr::null_mut(),
            lpszMenuName: std::ptr::null(),
            lpszClassName: class_name.as_ptr() as PCWSTR,
            hIconSm: std::ptr::null_mut(),
        };
        RegisterClassExW(&wc);
        let mut seed = POINT { x: 400, y: 300 };
        GetCursorPos(&mut seed);
        if let Ok(mut spring) = controller.spring.lock() {
            spring.x = seed.x as f64;
            spring.y = seed.y as f64;
            spring.tx = seed.x as f64;
            spring.ty = seed.y as f64;
        }
        let hwnd: HWND = CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            class_name.as_ptr() as PCWSTR,
            title.as_ptr() as PCWSTR,
            WS_POPUP,
            seed.x - HOTSPOT as i32,
            seed.y - HOTSPOT as i32,
            SPRITE as i32,
            SPRITE as i32,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            hinstance,
            std::ptr::null(),
        );
        if hwnd.is_null() {
            if let Ok(mut slot) = controller.error.lock() {
                *slot = "could not create the pointer window".into();
            }
            controller.enabled.store(false, Ordering::SeqCst);
            return;
        }
        ShowWindow(hwnd, SW_SHOWNOACTIVATE);
        let screen_dc: HDC = windows_sys::Win32::Graphics::Gdi::GetDC(std::ptr::null_mut());
        let mem_dc = CreateCompatibleDC(screen_dc);
        let bmi = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: SPRITE as i32,
                biHeight: -(SPRITE as i32),
                biPlanes: 1,
                biBitCount: 32,
                biCompression: 0,
                biSizeImage: 0,
                biXPelsPerMeter: 0,
                biYPelsPerMeter: 0,
                biClrUsed: 0,
                biClrImportant: 0,
            },
            bmiColors: [windows_sys::Win32::Graphics::Gdi::RGBQUAD { rgbBlue: 0, rgbGreen: 0, rgbRed: 0, rgbReserved: 0 }],
        };
        let mut bits: *mut core::ffi::c_void = std::ptr::null_mut();
        let bitmap = CreateDIBSection(mem_dc, &bmi, DIB_RGB_COLORS, &mut bits, std::ptr::null_mut(), 0);
        if bitmap.is_null() || bits.is_null() {
            if let Ok(mut slot) = controller.error.lock() {
                *slot = "could not create the pointer surface".into();
            }
            DestroyWindow(hwnd);
            DeleteDC(mem_dc);
            controller.enabled.store(false, Ordering::SeqCst);
            return;
        }
        let old: HGDIOBJ = SelectObject(mem_dc, bitmap);
        let mut buffer = vec![0u8; SPRITE * SPRITE * 4];
        let mut last = std::time::Instant::now();
        while !controller.stop.load(Ordering::SeqCst) {
            let mut msg: MSG = std::mem::zeroed();
            while PeekMessageW(&mut msg, std::ptr::null_mut(), 0, 0, PM_REMOVE) != 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            let now = std::time::Instant::now();
            let dt = (now - last).as_secs_f64().clamp(0.004, 0.05);
            last = now;
            let wiggle = controller
                .wiggle_until
                .lock()
                .map(|until| *until > now_s())
                .unwrap_or(false);
            let pressed = controller
                .press_until
                .lock()
                .map(|until| *until > now_s())
                .unwrap_or(false);
            let (x, y, angle) = if let Ok(mut spring) = controller.spring.lock() {
                if wiggle {
                    let base_x = spring.tx;
                    let base_y = spring.ty;
                    let t = now_s();
                    spring.tx = base_x + (t * 23.0).sin() * 18.0;
                    spring.ty = base_y + (t * 19.0).cos() * 12.0;
                    spring.step(dt);
                    spring.tx = base_x;
                    spring.ty = base_y;
                } else {
                    spring.step(dt);
                }
                (spring.x, spring.y, spring.angle)
            } else {
                (0.0, 0.0, 0.0)
            };
            render_sprite(&mut buffer, angle, pressed, controller.accent());
            std::ptr::copy_nonoverlapping(buffer.as_ptr(), bits as *mut u8, buffer.len());
            let dst = POINT { x: x.round() as i32 - HOTSPOT as i32, y: y.round() as i32 - HOTSPOT as i32 };
            let src = POINT { x: 0, y: 0 };
            let size = SIZE { cx: SPRITE as i32, cy: SPRITE as i32 };
            let blend = BLENDFUNCTION {
                BlendOp: AC_SRC_OVER as u8,
                BlendFlags: 0,
                SourceConstantAlpha: 255,
                AlphaFormat: AC_SRC_ALPHA as u8,
            };
            UpdateLayeredWindow(hwnd, std::ptr::null_mut(), &dst, &size, mem_dc, &src, 0, &blend, ULW_ALPHA);
            std::thread::sleep(Duration::from_millis(8));
        }
        SelectObject(mem_dc, old);
        DeleteObject(bitmap);
        DeleteDC(mem_dc);
        if !screen_dc.is_null() {
            windows_sys::Win32::Graphics::Gdi::ReleaseDC(std::ptr::null_mut(), screen_dc);
        }
        DestroyWindow(hwnd);
    }
}

#[cfg(windows)]
unsafe extern "system" fn cursor_wndproc(
    hwnd: windows_sys::Win32::Foundation::HWND,
    msg: u32,
    wparam: windows_sys::Win32::Foundation::WPARAM,
    lparam: windows_sys::Win32::Foundation::LPARAM,
) -> windows_sys::Win32::Foundation::LRESULT {
    windows_sys::Win32::UI::WindowsAndMessaging::DefWindowProcW(hwnd, msg, wparam, lparam)
}

#[cfg(not(windows))]
fn cursor_thread() {}

// ---------------------------------------------------------------------------
// Win32 input synthesis
// ---------------------------------------------------------------------------

#[cfg(windows)]
pub fn ensure_dpi() {
    use std::sync::atomic::AtomicU8;
    static ONCE: AtomicU8 = AtomicU8::new(0);
    if ONCE.swap(1, Ordering::SeqCst) == 0 {
        unsafe {
            let context: *mut core::ffi::c_void = -4isize as *mut core::ffi::c_void;
            windows_sys::Win32::UI::HiDpi::SetProcessDpiAwarenessContext(context);
        }
    }
}

#[cfg(not(windows))]
pub fn ensure_dpi() {}

#[cfg(windows)]
mod win_input {
    use super::*;
    use windows_sys::Win32::Foundation::{HWND, LPARAM, POINT, RECT};
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
        SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE, KEYBDINPUT, KEYEVENTF_EXTENDEDKEY,
        KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, KEYBD_EVENT_FLAGS, MOUSEINPUT, MOUSEEVENTF_HWHEEL,
        MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP,
        MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_WHEEL, MOUSE_EVENT_FLAGS,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GetCursorPos, GetForegroundWindow, GetWindowRect, GetWindowTextLengthW,
        GetWindowTextW, IsWindowVisible, SetCursorPos, SetForegroundWindow, ShowWindow, SW_RESTORE,
    };

    fn mouse_input(flags: MOUSE_EVENT_FLAGS, data: i32) -> INPUT {
        INPUT {
            r#type: INPUT_MOUSE,
            Anonymous: INPUT_0 {
                mi: MOUSEINPUT {
                    dx: 0,
                    dy: 0,
                    mouseData: data as u32,
                    dwFlags: flags,
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        }
    }

    fn key_input(vk: u32, keyup: bool, extended: bool) -> INPUT {
        let mut flags: KEYBD_EVENT_FLAGS = 0;
        if keyup {
            flags |= KEYEVENTF_KEYUP;
        }
        if extended {
            flags |= KEYEVENTF_EXTENDEDKEY;
        }
        INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT { wVk: vk as u16, wScan: 0, dwFlags: flags, time: 0, dwExtraInfo: 0 },
            },
        }
    }

    fn unicode_input(unit: u16, keyup: bool) -> INPUT {
        let flags: KEYBD_EVENT_FLAGS = KEYEVENTF_UNICODE | if keyup { KEYEVENTF_KEYUP } else { 0 };
        INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT { wVk: 0, wScan: unit, dwFlags: flags, time: 0, dwExtraInfo: 0 },
            },
        }
    }

    fn send(inputs: &[INPUT]) -> Result<(), String> {
        if inputs.is_empty() {
            return Ok(());
        }
        let sent = unsafe { SendInput(inputs.len() as u32, inputs.as_ptr(), std::mem::size_of::<INPUT>() as i32) };
        if sent == 0 {
            return Err("SendInput was refused — the target window may be elevated or on a secured desktop".into());
        }
        Ok(())
    }

    pub fn cursor_position() -> (i32, i32) {
        ensure_dpi();
        let mut point = POINT { x: 0, y: 0 };
        unsafe {
            GetCursorPos(&mut point);
        }
        (point.x, point.y)
    }

    pub fn move_to(x: i32, y: i32) {
        ensure_dpi();
        unsafe {
            SetCursorPos(x, y);
        }
    }

    fn buttons(button: &str) -> (MOUSE_EVENT_FLAGS, MOUSE_EVENT_FLAGS) {
        match button.to_lowercase().as_str() {
            "right" => (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
            "middle" => (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
            _ => (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        }
    }

    pub fn click(x: i32, y: i32, button: &str, clicks: u32, restore: bool) -> Result<Value, String> {
        ensure_dpi();
        let (down, up) = buttons(button);
        let origin = cursor_position();
        move_to(x, y);
        std::thread::sleep(Duration::from_millis(30));
        let mut events = Vec::new();
        for _ in 0..clicks.max(1) {
            events.push(mouse_input(down, 0));
            events.push(mouse_input(up, 0));
        }
        send(&events)?;
        if restore {
            move_to(origin.0, origin.1);
        }
        Ok(json!({ "x": x, "y": y, "button": button, "clicks": clicks.max(1), "restored": restore }))
    }

    pub fn scroll(x: i32, y: i32, amount: i32, horizontal: bool) -> Result<Value, String> {
        ensure_dpi();
        move_to(x, y);
        std::thread::sleep(Duration::from_millis(30));
        let flag = if horizontal { MOUSEEVENTF_HWHEEL } else { MOUSEEVENTF_WHEEL };
        send(&[mouse_input(flag, amount * 120)])?;
        Ok(json!({ "x": x, "y": y, "amount": amount, "horizontal": horizontal }))
    }

    pub fn drag(from_x: i32, from_y: i32, to_x: i32, to_y: i32, button: &str, restore: bool) -> Result<Value, String> {
        ensure_dpi();
        let (down, up) = buttons(button);
        let origin = cursor_position();
        let steps = 20;
        move_to(from_x, from_y);
        std::thread::sleep(Duration::from_millis(50));
        send(&[mouse_input(down, 0)])?;
        for step in 1..=steps {
            let t = step as f64 / steps as f64;
            let x = (from_x as f64 + (to_x - from_x) as f64 * t).round() as i32;
            let y = (from_y as f64 + (to_y - from_y) as f64 * t).round() as i32;
            move_to(x, y);
            std::thread::sleep(Duration::from_millis(16));
        }
        std::thread::sleep(Duration::from_millis(30));
        send(&[mouse_input(up, 0)])?;
        if restore {
            move_to(origin.0, origin.1);
        }
        Ok(json!({
            "from": [from_x, from_y], "to": [to_x, to_y], "button": button, "restored": restore
        }))
    }

    pub fn type_text(text: &str) -> Result<usize, String> {
        ensure_dpi();
        let mut sent = 0usize;
        let mut batch: Vec<INPUT> = Vec::new();
        for unit in text.encode_utf16() {
            batch.push(unicode_input(unit, false));
            batch.push(unicode_input(unit, true));
            sent += 1;
            if batch.len() >= 64 {
                send(&batch)?;
                batch.clear();
                std::thread::sleep(Duration::from_millis(4));
            }
        }
        if !batch.is_empty() {
            send(&batch)?;
        }
        Ok(sent)
    }

    pub fn press_keys(combo: &str) -> Result<String, String> {
        ensure_dpi();
        let (modifiers, key) = parse_keys(combo);
        if key.is_none() && modifiers.is_empty() {
            return Err(format!(
                "could not understand the key chord '{combo}'; use names like 'enter', 'ctrl+s', 'alt+f4' or 'ctrl+shift+f10'"
            ));
        }
        let mut events: Vec<INPUT> = Vec::new();
        for vk in &modifiers {
            events.push(key_input(*vk, false, is_extended_vk(*vk)));
        }
        if let Some(vk) = key {
            let extended = is_extended_vk(vk);
            events.push(key_input(vk, false, extended));
            events.push(key_input(vk, true, extended));
        }
        for vk in modifiers.iter().rev() {
            events.push(key_input(*vk, true, is_extended_vk(*vk)));
        }
        send(&events)?;
        Ok(combo.to_string())
    }

    pub fn foreground(hwnd: isize) -> bool {
        if hwnd == 0 {
            return false;
        }
        let target = hwnd as HWND;
        unsafe {
            ShowWindow(target, SW_RESTORE);
        }
        let _ = send(&[key_input(0x12, false, false), key_input(0x12, true, false)]);
        unsafe { SetForegroundWindow(target) != 0 }
    }

    fn window_info(hwnd: HWND) -> Option<Value> {
        unsafe {
            if IsWindowVisible(hwnd) == 0 {
                return None;
            }
            let len = GetWindowTextLengthW(hwnd);
            if len <= 0 {
                return None;
            }
            let mut buffer: Vec<u16> = vec![0; (len + 1) as usize];
            let copied = GetWindowTextW(hwnd, buffer.as_mut_ptr(), len + 1);
            if copied <= 0 {
                return None;
            }
            let title = String::from_utf16_lossy(&buffer[..copied as usize]);
            if title.trim().is_empty() || title == "A.R.C pointer" {
                return None;
            }
            let mut rect = RECT { left: 0, top: 0, right: 0, bottom: 0 };
            GetWindowRect(hwnd, &mut rect);
            if rect.right - rect.left < 20 || rect.bottom - rect.top < 20 {
                return None;
            }
            if rect.left <= -30000 || rect.top <= -30000 {
                return None;
            }
            Some(json!({
                "hwnd": hwnd as isize as i64,
                "title": title,
                "rect": [rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top],
            }))
        }
    }

    unsafe extern "system" fn enum_proc(hwnd: HWND, lparam: LPARAM) -> i32 {
        let list = &mut *(lparam as *mut Vec<Value>);
        if let Some(info) = window_info(hwnd) {
            list.push(info);
        }
        1
    }

    pub fn list_windows() -> Vec<Value> {
        let mut list: Vec<Value> = Vec::new();
        unsafe {
            EnumWindows(Some(enum_proc), &mut list as *mut Vec<Value> as LPARAM);
        }
        list
    }

    pub fn foreground_window() -> Option<Value> {
        let hwnd = unsafe { GetForegroundWindow() };
        window_info(hwnd)
    }
}

#[cfg(windows)]
pub use win_input::{
    click, cursor_position, drag, foreground, foreground_window, list_windows, move_to, press_keys, scroll,
    type_text,
};

#[cfg(not(windows))]
pub fn cursor_position() -> (i32, i32) {
    (0, 0)
}
#[cfg(not(windows))]
pub fn move_to(_x: i32, _y: i32) {}
#[cfg(not(windows))]
pub fn click(_x: i32, _y: i32, _button: &str, _clicks: u32, _restore: bool) -> Result<Value, String> {
    Err("mouse and keyboard control is Windows-only".into())
}
#[cfg(not(windows))]
pub fn scroll(_x: i32, _y: i32, _amount: i32, _horizontal: bool) -> Result<Value, String> {
    Err("mouse and keyboard control is Windows-only".into())
}
#[cfg(not(windows))]
pub fn drag(_x1: i32, _y1: i32, _x2: i32, _y2: i32, _button: &str, _restore: bool) -> Result<Value, String> {
    Err("mouse and keyboard control is Windows-only".into())
}
#[cfg(not(windows))]
pub fn type_text(_text: &str) -> Result<usize, String> {
    Err("mouse and keyboard control is Windows-only".into())
}
#[cfg(not(windows))]
pub fn press_keys(_combo: &str) -> Result<String, String> {
    Err("mouse and keyboard control is Windows-only".into())
}
#[cfg(not(windows))]
pub fn foreground(_hwnd: isize) -> bool {
    false
}
#[cfg(not(windows))]
pub fn list_windows() -> Vec<Value> {
    Vec::new()
}
#[cfg(not(windows))]
pub fn foreground_window() -> Option<Value> {
    None
}

/// Find a visible top-level window whose title contains `query`.
pub fn find_window(query: &str) -> Option<Value> {
    let needle = query.trim().to_lowercase();
    if needle.is_empty() {
        return None;
    }
    let windows = list_windows();
    let mut best: Option<(usize, Value)> = None;
    for window in windows {
        let title = window.get("title").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let lower = title.to_lowercase();
        if lower.contains(&needle) {
            let score = if lower == needle { 0 } else { title.len() };
            if best.as_ref().map(|(s, _)| score < *s).unwrap_or(true) {
                best = Some((score, window));
            }
        }
    }
    best.map(|(_, window)| window)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn spring_settles_on_target() {
        let mut spring = Spring::new(0.0, 0.0);
        spring.tx = 200.0;
        spring.ty = 100.0;
        for _ in 0..400 {
            spring.step(0.008);
        }
        assert!(spring.settled());
        assert!((spring.x - 200.0).abs() < 1.0);
        assert!((spring.y - 100.0).abs() < 1.0);
    }

    #[test]
    fn key_chords_parse_modifiers_and_keys() {
        assert_eq!(parse_keys("ctrl+s"), (vec![0x11], Some(0x53)));
        assert_eq!(parse_keys("alt+f4"), (vec![0x12], Some(0x73)));
        assert_eq!(parse_keys("ctrl+shift+f10"), (vec![0x11, 0x10], Some(0x79)));
        assert_eq!(parse_keys("enter"), (vec![], Some(0x0D)));
        assert_eq!(parse_keys("VK_CONTROL"), (vec![0x11], None));
        assert_eq!(parse_keys("not-a-real-key"), (vec![], None));
    }

    #[test]
    fn sprite_has_visible_pixels() {
        let mut buf = vec![0u8; SPRITE * SPRITE * 4];
        render_sprite(&mut buf, 0.0, false, (46, 230, 214));
        let lit = buf.chunks(4).filter(|px| px[3] > 0).count();
        assert!(lit > 40, "sprite should paint visible pixels, got {lit}");
    }

    #[test]
    fn colour_parsing_falls_back_to_teal() {
        assert_eq!(parse_hex_color("#2EE6D6"), (46, 230, 214));
        assert_eq!(parse_hex_color("bad"), (46, 230, 214));
    }
}
