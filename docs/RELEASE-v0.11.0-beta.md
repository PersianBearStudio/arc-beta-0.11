<p align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/branding/banner.png" alt="A.R.C" width="100%" />
</p>

<h1 align="center">A.R.C <code>beta 0.11</code></h1>
<p align="center"><b>Autonomous Reasoning Core</b> — a local-first agent with a native Rust core, 42 real tools, live thinking and a bilingual Persian / English cockpit. Now on <b>Windows</b>, <b>Linux</b> and <b>macOS</b>.</p>

---

## ✨ Highlights

- ⚡ **Native Rust core is the default engine** — `arc-rs/` (axum + tokio + reqwest + rusqlite, ~8,200 lines) speaks the same HTTP / WebSocket API and the same SQLite file as the Python kernel, so the UI and every saved session just work. 42 tools, native tool-calling loop, SSE streaming with `reasoning_content`, tool-call previews, automatic model fallback and a full mission trace.
- 🐧 **Linux is a first-class citizen** — `shell_run` runs `bash` (falling back to `sh`), processes come from `ps` / `kill`, `app_launch` uses `xdg-open`, clipboard uses `wl-copy` / `xclip` / `xsel`, screenshots use `gnome-screenshot` / `scrot` / `grim` / ImageMagick `import`, browser discovery finds Chrome / Chromium / Edge / Brave on every OS, the system prompt reports the real OS and shell, and TLS is rustls (no OpenSSL headers needed to build). Built and exercised on **Ubuntu 24.04**.
- 🧠 **Live thinking, everywhere** — the Thinking panel streams the reasoning token by token, a tool call appears the moment it is being formed, narration folds into the same thought flow, and the answer streams right below it.
- 🎨 **UI v3 — "Liquid Obsidian"** — Vazirmatn bundled (no CDN), RTL-first Persian + English mirror, breathing Thinking panel, double-arc orb, sheen sweep, glowing live thought, phase pills, streaming caret, `prefers-reduced-motion` support.
- 🛠 **42 real tools** — files, bash / PowerShell, processes, clipboard, web, a real Chrome / Edge / Chromium driven over CDP, screenshots, vision questions, git, tests, long-term memory.
- 🔐 **Least privilege** — high-risk tools (shell, delete, kill, clipboard read, JS eval…) pause for an explicit human approval the agent can never grant itself.
- 🔐 **Share your key safely (relay)** — `relay/` keeps `NVIDIA_API_KEY` server-side (Cloudflare Worker or Docker) and gives the app only a public, revocable client token; No Cloudflare account needed either: `scripts/install-relay.sh` installs the relay as a service on any Linux server in one command. `scripts/configure_relay.py` wires `config/arc.toml` so downloaders work out of the box while the key never leaves the relay.
- ⬇️ **Installers that feel like a product** — gradient banner, step-by-step progress, native core build (or prebuilt binary download when `cargo` is missing), Linux desktop-helper checks with per-distro hints, optional `--systemd` user service, and `build-core.sh` / `start-server.sh` / `stop-server.sh` mirroring the PowerShell scripts.
- 🧩 **Two cores, one contract** — the Python kernel (`arc/`) stays as a full fallback (56 tools, voice, durable scheduler, Windows UI Automation, virtual cursor): `-Engine python` / `--engine python`.

## ⬇️ Download

| Package | Size | SHA-256 |
| --- | --- | --- |
| [`arc-core-windows-x64.exe`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-core-windows-x64.exe) — prebuilt native core for Windows | 8.6 MB | `ec656f33…4da10817` |
| [`arc-core-linux-x64`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-core-linux-x64) — prebuilt native core for Linux x86-64 (glibc ≥ 2.31) | 7.6 MB | `d2d4737f…020a4cbe` |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.ps1) — Windows one-command installer | 5 KB | `34d9ffa3…ccd81655` |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.sh) — Linux / macOS one-command installer | 13 KB | `cdd2ee7f…91874f3d` |
| [`arc-beta-0.11-source.tar.gz`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.tar.gz) — full source + prebuilt UI | 2.3 MB | `d39ac27e…7f271af9` |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip) — full source + prebuilt UI | 2.4 MB | `0d146d47…d12db75a` |
| [`arc_kernel-0.11.0b1-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl) — Python kernel wheel | 343 KB | `1def6055…f2c915a7` |

<details>
<summary>Full checksums</summary>

```text
d39ac27ed474fc3027f0d36720287cfe1144d2ad4a24ad73fb0b33367f271af9  arc-beta-0.11-source.tar.gz
0d146d4725a5409b934b5167e063bbb2fd8ee9c6b44b2fca4e3a8feed12db75a  arc-beta-0.11-source.zip
d2d4737fd22dd87f9466f97dbfd22c8d3fe07f0e349cc849d080e8bd020a4cbe  arc-core-linux-x64
ec656f33819513af9a44e6017277ad30c4d1df9627570435c2b00be64da10817  arc-core-windows-x64.exe
1def60559e6449160479bcc7c0e514087c325814e1ae3b83d88282abf2c915a7  arc_kernel-0.11.0b1-py3-none-any.whl
34d9ffa3b9c1d3e8f13ecd293f1eea1fa760b3c59cd218088551d5cfccd81655  install.ps1
cdd2ee7f7d9e6d7f6c1ad5c67fddb8e7d83359b6277a5c591a579f4e91874f3d  install.sh
```
</details>

## 🚀 Install

**Linux — one command** (clones to `~/arc`, builds the Rust core or downloads the prebuilt one, sets up `.venv`, checks desktop helpers, builds the UI)

```bash
curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.sh | bash
cd ~/arc && ./scripts/start-server.sh
# open http://127.0.0.1:8760/ui/
```

Prerequisites (Debian / Ubuntu): `sudo apt install git curl python3 python3-venv build-essential`
Optional helpers: `chromium`, `scrot` or `grim` or `gnome-screenshot`, `wl-clipboard` or `xclip`, `xdg-utils`.
Run as a service: `bash scripts/install.sh --systemd` → `systemctl --user status arc-server`.

**Linux — from the release archive**

```bash
curl -fsSL -o arc.tar.gz https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.tar.gz
tar -xzf arc.tar.gz && cd arc-beta-0.11
bash scripts/install.sh
```

**Windows — one command**

```powershell
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
cd $HOME\arc; .\scripts\start-server.ps1
```

**macOS** — `xcode-select --install`, then the same `install.sh` one-liner (builds the core from source with Rust; `brew install portaudio` for audio).

Then open **http://127.0.0.1:8760/ui/** and add your model key (`NVIDIA_API_KEY` in `.env`, or `arc secrets set nvidia` on Windows).

## 📌 Notes

- Windows 11 and Ubuntu 24.04 are exercised end-to-end: live chat, file missions, bash / PowerShell shell approval flow, `system_info`, `process_list`, UI served by the Rust core. macOS compiles against the same POSIX branches but was not run in this release.
- Windows-only features (UI Automation tree, virtual cursor, SAPI voices) report themselves as unavailable on Linux / macOS instead of failing.
- No keys are bundled. 272 offline Python tests pass; the Rust core builds clean for Windows and Linux (`cargo check --target x86_64-unknown-linux-gnu`).

---

<div dir="rtl" align="right">

## 🇮🇷 نسخه‌ی بتا ۰.۱۱

**A.R.C (هسته‌ی استدلال خودمختار)** یک ایجنت محلی است که فقط چت نمی‌کند؛ **واقعاً روی کامپیوتر شما کار می‌کند** — حالا با هسته‌ی بومی Rust روی **ویندوز، لینوکس و مک**.

### ✨ تازه‌ها

- ⚡ **هسته‌ی بومی Rust موتور پیش‌فرض است** — `arc-rs/` (axum + tokio + reqwest + rusqlite، حدود ۸٬۲۰۰ خط) همان API وب‌سوکت و همان فایل SQLite هسته‌ی پایتون را دارد، پس UI و همه‌ی گفتگوهای ذخیره‌شده بدون تغییر کار می‌کنند. ۴۲ ابزار، حلقه‌ی native tool-calling، استریم SSE با `reasoning_content`، پیش‌نمایش تصمیم ابزار، جایگزینی خودکار مدل و trace کامل ماموریت.
- 🐧 **لینوکس شهروند درجه‌یک** — `shell_run` با `bash` (و در نبودش `sh`)، پردازه‌ها با `ps` / `kill`، باز کردن با `xdg-open`، کلیپ‌بورد با `wl-copy` / `xclip` / `xsel`، اسکرین‌شات با `gnome-screenshot` / `scrot` / `grim` / `import`، پیدا کردن Chrome / Chromium / Edge / Brave روی هر سیستم‌عامل، گزارش سیستم‌عامل و شل واقعی در پرامپت، و TLS با rustls (بدون نیاز به هدرهای OpenSSL). روی **Ubuntu 24.04** ساخته و تست شد.
- 🧠 **فکر کردن زنده** — پنل Thinking استدلال را توکن‌به‌توکن استریم می‌کند، تصمیم ابزار همان لحظه‌ی شکل‌گیری ظاهر می‌شود و جواب زیرش استریم می‌شود.
- 🎨 **رابط کاربری v3** — فونت وزیرمتن bundle شده، فارسی RTL + انگلیسی، پنل Thinking نفس‌کش، orb دوکمانه، نوار نور، فکر زنده‌ی درخشان، کرسر استریم و پشتیبانی از `prefers-reduced-motion`.
- 🛠 **۴۲ ابزار واقعی** — فایل، bash / PowerShell، پردازه‌ها، کلیپ‌بورد، وب، مرورگر واقعی Chrome / Edge / Chromium روی CDP، اسکرین‌شات، بینایی، گیت، تست و حافظه‌ی بلندمدت.
- 🔐 **کمترین دسترسی** — ابزارهای پرخطر کارت تأیید انسانی می‌دهند.
- 🔐 **اشتراک امن کلید (رله)** — `relay/` کلید `NVIDIA_API_KEY` را سمت سرور نگه می‌دارد (Cloudflare Worker یا Docker) و به اپ فقط یک توکن عمومی قابل‌ابطال می‌دهد؛ به حساب Cloudflare هم نیازی نیست: `scripts/install-relay.sh` رله را با یک دستور روی هر سرور لینوکسی به‌صورت سرویس نصب می‌کند. `scripts/configure_relay.py` فایل `config/arc.toml` را طوری تنظیم می‌کند که دانلودکننده‌ها بدون تنظیمات کار کنند و کلید هیچ‌وقت از رله بیرون نرود.
- ⬇️ **نصب‌کننده‌ی حرفه‌ای** — بنر گرادیانی، پیشرفت قدم‌به‌قدم، ساخت هسته‌ی بومی (یا دانلود نسخه‌ی آماده وقتی `cargo` نباشد)، بررسی ابزارهای میزبان لینوکس با راهنمای هر توزیع، سرویس اختیاری systemd با `--systemd` و اسکریپت‌های `build-core.sh` / `start-server.sh` / `stop-server.sh`.
- 🧩 **دو هسته، یک قرارداد** — هسته‌ی پایتون به‌عنوان جایگزین کامل باقی می‌ماند (`-Engine python` / `--engine python`).

### ⬇️ دانلود

| بسته | حجم | SHA-256 |
| --- | --- | --- |
| [`arc-core-windows-x64.exe`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-core-windows-x64.exe) | 8.6 MB | `ec656f33…4da10817` |
| [`arc-core-linux-x64`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-core-linux-x64) | 7.6 MB | `d2d4737f…020a4cbe` |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.ps1) | 5 KB | `34d9ffa3…ccd81655` |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.sh) | 13 KB | `cdd2ee7f…91874f3d` |
| [`arc-beta-0.11-source.tar.gz`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.tar.gz) | 2.3 MB | `d39ac27e…7f271af9` |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip) | 2.4 MB | `0d146d47…d12db75a` |
| [`arc_kernel-0.11.0b1-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl) | 343 KB | `1def6055…f2c915a7` |

<details>
<summary>چک‌سام کامل</summary>

```text
d39ac27ed474fc3027f0d36720287cfe1144d2ad4a24ad73fb0b33367f271af9  arc-beta-0.11-source.tar.gz
0d146d4725a5409b934b5167e063bbb2fd8ee9c6b44b2fca4e3a8feed12db75a  arc-beta-0.11-source.zip
d2d4737fd22dd87f9466f97dbfd22c8d3fe07f0e349cc849d080e8bd020a4cbe  arc-core-linux-x64
ec656f33819513af9a44e6017277ad30c4d1df9627570435c2b00be64da10817  arc-core-windows-x64.exe
1def60559e6449160479bcc7c0e514087c325814e1ae3b83d88282abf2c915a7  arc_kernel-0.11.0b1-py3-none-any.whl
34d9ffa3b9c1d3e8f13ecd293f1eea1fa760b3c59cd218088551d5cfccd81655  install.ps1
cdd2ee7f7d9e6d7f6c1ad5c67fddb8e7d83359b6277a5c591a579f4e91874f3d  install.sh
```
</details>

### 🚀 نصب

**لینوکس — با یک دستور** (کلون در `~/arc`، ساخت هسته‌ی Rust یا دانلود نسخه‌ی آماده، ساخت `.venv`، بررسی ابزارهای میزبان و build رابط کاربری)

```bash
curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.sh | bash
cd ~/arc && ./scripts/start-server.sh
# سپس http://127.0.0.1:8760/ui/ را باز کنید
```

پیش‌نیازها (Debian / Ubuntu): `sudo apt install git curl python3 python3-venv build-essential`
ابزارهای اختیاری: `chromium`، `scrot` یا `grim` یا `gnome-screenshot`، `wl-clipboard` یا `xclip`، `xdg-utils`.
اجرا به‌عنوان سرویس: `bash scripts/install.sh --systemd` → `systemctl --user status arc-server`.

**لینوکس — از آرشیو ریلیز**

```bash
curl -fsSL -o arc.tar.gz https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.tar.gz
tar -xzf arc.tar.gz && cd arc-beta-0.11
bash scripts/install.sh
```

**ویندوز — با یک دستور**

```powershell
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
cd $HOME\arc; .\scripts\start-server.ps1
```

**مک** — `xcode-select --install` و سپس همان دستور `install.sh` (هسته با Rust از سورس ساخته می‌شود؛ برای صدا `brew install portaudio`).

سپس **http://127.0.0.1:8760/ui/** را باز کنید و کلید مدل را اضافه کنید (`NVIDIA_API_KEY` در `.env` یا `arc secrets set nvidia` در ویندوز).

### 📌 نکته‌ها

- ویندوز ۱۱ و Ubuntu 24.04 سرتاسری تست شدند: چت زنده، ماموریت فایل، جریان تأیید شل (bash و PowerShell)، `system_info`، `process_list` و UI روی هسته‌ی Rust. مک با همان شاخه‌های POSIX کامپایل می‌شود ولی در این ریلیز اجرا نشد.
- قابلیت‌های مخصوص ویندوز (UI Automation، نشانگر مجازی، صدای SAPI) روی لینوکس/مک «در دسترس نیست» گزارش می‌شوند و کرش نمی‌کنند.
- هیچ کلیدی داخل بسته نیست. ۲۷۱ تست آفلاین پایتون پاس می‌شوند و هسته‌ی Rust برای ویندوز و لینوکس تمیز build می‌شود.

</div>
