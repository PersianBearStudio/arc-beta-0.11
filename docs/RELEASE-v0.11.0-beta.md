<p align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/branding/banner.png" alt="A.R.C" width="100%" />
</p>

<h1 align="center">A.R.C <code>beta 0.11</code></h1>
<p align="center"><b>Autonomous Reasoning Core</b> — a local-first agent with a native Rust core, 54 real tools, live thinking and a bilingual Persian / English cockpit. Now on <b>Windows</b>, <b>Linux</b> and <b>macOS</b>.</p>

---

## ✨ Highlights

- ⚡ **Native Rust core is the default engine** — `arc-rs/` (axum + tokio + reqwest + rusqlite, ~10,200 lines) speaks the same HTTP / WebSocket API and the same SQLite file as the Python kernel, so the UI and every saved session just work. 54 tools, native tool-calling loop, SSE streaming with `reasoning_content`, tool-call previews, automatic model fallback and a full mission trace.
- 🐧 **Linux is a first-class citizen** — `shell_run` runs `bash` (falling back to `sh`), processes come from `ps` / `kill`, `app_launch` uses `xdg-open`, clipboard uses `wl-copy` / `xclip` / `xsel`, screenshots use `gnome-screenshot` / `scrot` / `grim` / ImageMagick `import`, browser discovery finds Chrome / Chromium / Edge / Brave on every OS, the system prompt reports the real OS and shell, and TLS is rustls (no OpenSSL headers needed to build). Built and exercised on **Ubuntu 24.04**.
- 🧠 **Live thinking, everywhere** — the core streams `agent.status` events the moment anything changes, so from the first second of every new chat the Thinking panel shows what the agent is really doing: connecting to the model, sending the 54 tools, waiting for the first token (live wave, model chip, elapsed timer, progress pills), thinking as the reasoning streams, preparing a tool call, running a tool, writing the answer, or falling back to the next model. Reasoning streams token by token, a tool call appears the moment it is being formed, narration folds into the same thought flow, and the answer streams right below it.
- 🚀 **Ultra 550B leads, Super VL sees** — after benchmarking all 33 models on the NVIDIA account, `nvidia/nemotron-3-ultra-550b-a55b` is the lead brain for reasoning, coding and fast steps (1.1 s Persian chat, 1.2 s correct Python, 2.2 s after a tool result, reasoning streamed live with `reasoning_effort: "high"`, 1.9 s end-to-end on the real 42-tool payload) and `nvidia/nemotron-3.5-super-vl-120b-a12b` stays first for vision and deep thinking. `shell_run` can no longer freeze a turn when a command leaves a background child holding the pipes: a detached `cmd /c start …` froze a turn for 19 minutes before; now it returns in 1.4 s and the turn finishes.
- 🎨 **UI v3 — "Liquid Obsidian"** — Vazirmatn bundled (no CDN), RTL-first Persian + English mirror, breathing Thinking panel, double-arc orb, sheen sweep, glowing live thought, phase pills, streaming caret, `prefers-reduced-motion` support.
- 🛠 **54 real tools** — files, bash / PowerShell, processes, clipboard, web, a real Chrome / Edge / Chromium driven over CDP, screenshots, vision questions, git, tests, long-term memory — plus the full OpenCode toolset: `edit`, `glob`, `grep`, `todowrite`, `question`, `skill`, `subagent`, `batch`, git worktrees and `session_rename`.
- 🧰 **OpenCode toolset parity** — exact-string `edit`, `glob`, `grep` (regex, case-insensitive, include filters), `todowrite` synced live to the UI, `question` with a real answer card (options + free text), `skill` discovery from `.arc/skills` and `.opencode/skills`, `subagent` child sessions, parallel `batch` calls, git `worktree_create` / `worktree_list` / `worktree_remove`, and `session_rename`.
- 🔐 **Least privilege** — high-risk tools (shell, delete, kill, clipboard read, JS eval…) pause for an explicit human approval the agent can never grant itself.
- 🔑 **Works out of the box, key stays out of sight** — the official prebuilt native core and kernel wheel carry a built-in NVIDIA NIM endpoint encrypted at build time (never in the public source, `config/arc.toml`, `.env`, the UI or logs) and only ever sent to `integrate.api.nvidia.com`; install and chat, no key to enter. Source builds read `NVIDIA_API_KEY` from env / DPAPI / `.env`, and the optional `relay/` (Cloudflare Worker, Docker, or one-command `scripts/install-relay.sh` on any Linux server) keeps the real key server-side with a revocable client token if you prefer.
- ⬇️ **Installers that feel like a product** — gradient banner, step-by-step progress, official prebuilt core downloaded first (falling back to a local Rust build), Linux desktop-helper checks with per-distro hints, optional `--systemd` user service, and `build-core.sh` / `start-server.sh` / `stop-server.sh` mirroring the PowerShell scripts.
- 🧩 **Two cores, one contract** — the Python kernel (`arc/`) stays as a full fallback (56 tools, voice, durable scheduler, Windows UI Automation, virtual cursor): `-Engine python` / `--engine python`.

## ⬇️ Download

| Package | Size | SHA-256 |
| --- | --- | --- |
| [`arc-core-windows-x64.exe`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-core-windows-x64.exe) — prebuilt native core for Windows | 10.3 MB | `f83184c5…b8c43a42` |
| [`arc-core-linux-x64`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-core-linux-x64) — prebuilt native core for Linux x86-64 (glibc ≥ 2.31) | 9.3 MB | `39f37cc9…aa38e159` |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.ps1) — Windows one-command installer | 6 KB | `573835d3…3ccce04c` |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.sh) — Linux / macOS one-command installer | 13 KB | `e987ebac…9f6cbc92` |
| [`arc-beta-0.11-source.tar.gz`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.tar.gz) — full source + prebuilt UI | 2.4 MB | `57d6b581…9fa03619` |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip) — full source + prebuilt UI | 2.5 MB | `564782a0…c1ab6b52` |
| [`arc_kernel-0.11.0b1-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl) — Python kernel wheel | 349 KB | `12668446…d39e10b3` |
| [`arc-builtin-key.py`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-builtin-key.py) — encrypted built-in endpoint for the Python fallback (fetched automatically by the installers) | 1 KB | `40417fd2…b4b07612` |

<details>
<summary>Full checksums</summary>

```text
57d6b581175faba1e3b8840573a64561dba3eb1365250b1f1c515c439fa03619  arc-beta-0.11-source.tar.gz
564782a09a1415522073cb4376fb573fed02a48528075e89ad269208c1ab6b52  arc-beta-0.11-source.zip
40417fd20e10a03378e1c01d968dc2a26b5bac28f59b32093a9aa72ab4b07612  arc-builtin-key.py
39f37cc978db4fd7d5778a0cc8315bb7e7c4d09ce7f77c8fffa2c7abaa38e159  arc-core-linux-x64
f83184c5ad310128cefb96e9f2eb90992302a440b33b3d4eaab8b7afb8c43a42  arc-core-windows-x64.exe
12668446e873a431b1e886fb4fb41cc22c06bb5904142bab692d5e92d39e10b3  arc_kernel-0.11.0b1-py3-none-any.whl
573835d3f405b0b5f0c95b50bc2a2be490605728bd16bfafbe75db983ccce04c  install.ps1
e987ebac162cbf7cf88251b616e80359a01cdec1a0661cddf34dd5bf9f6cbc92  install.sh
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

**macOS** — `xcode-select --install`, then the same `install.sh` one-liner (builds the core from source with Rust and fetches the encrypted built-in endpoint module, so it works out of the box; `brew install portaudio` for audio).

Then open **http://127.0.0.1:8760/ui/** — the official build is ready to chat with the built-in NVIDIA NIM endpoint. Your own key is optional (`NVIDIA_API_KEY` in `.env`, or `arc secrets set nvidia` on Windows).

## 📌 Notes

- Windows 11 and Ubuntu 24.04 are exercised end-to-end: live chat, file missions, bash / PowerShell shell approval flow, `system_info`, `process_list`, UI served by the Rust core. macOS compiles against the same POSIX branches but was not run in this release.
- Windows-only features (UI Automation tree, virtual cursor, SAPI voices) report themselves as unavailable on Linux / macOS instead of failing.
- No keys in the public source or config: the official prebuilt cores and the kernel wheel embed an encrypted NVIDIA endpoint blob (generated at release build time, never committed) that is only sent to `https://integrate.api.nvidia.com`. Source builds read `NVIDIA_API_KEY` from env / DPAPI / `.env` or an optional relay. 272 offline Python tests pass; the Rust core builds clean for Windows and Linux (`cargo check --target x86_64-unknown-linux-gnu`).

---

<div dir="rtl" align="right">

## 🇮🇷 نسخه‌ی بتا ۰.۱۱

**A.R.C (هسته‌ی استدلال خودمختار)** یک ایجنت محلی است که فقط چت نمی‌کند؛ **واقعاً روی کامپیوتر شما کار می‌کند** — حالا با هسته‌ی بومی Rust روی **ویندوز، لینوکس و مک**.

### ✨ تازه‌ها

- ⚡ **هسته‌ی بومی Rust موتور پیش‌فرض است** — `arc-rs/` (axum + tokio + reqwest + rusqlite، حدود ۱۰٬۲۰۰ خط) همان API وب‌سوکت و همان فایل SQLite هسته‌ی پایتون را دارد، پس UI و همه‌ی گفتگوهای ذخیره‌شده بدون تغییر کار می‌کنند. ۵۴ ابزار، حلقه‌ی native tool-calling، استریم SSE با `reasoning_content`، پیش‌نمایش تصمیم ابزار، جایگزینی خودکار مدل و trace کامل ماموریت.
- 🐧 **لینوکس شهروند درجه‌یک** — `shell_run` با `bash` (و در نبودش `sh`)، پردازه‌ها با `ps` / `kill`، باز کردن با `xdg-open`، کلیپ‌بورد با `wl-copy` / `xclip` / `xsel`، اسکرین‌شات با `gnome-screenshot` / `scrot` / `grim` / `import`، پیدا کردن Chrome / Chromium / Edge / Brave روی هر سیستم‌عامل، گزارش سیستم‌عامل و شل واقعی در پرامپت، و TLS با rustls (بدون نیاز به هدرهای OpenSSL). روی **Ubuntu 24.04** ساخته و تست شد.
- 🧠 **فکر کردن زنده** — هسته از همان لحظه‌ی ارسال رویدادهای `agent.status` را می‌فرستد، پس از اولین ثانیه‌ی هر چت جدید پنل Thinking نشان می‌دهد عامل واقعاً چه کار می‌کند: اتصال به مدل، ارسال ۵۴ ابزار، انتظار اولین توکن (موج زنده، چیپ مدل، شمارنده‌ی زمان و مراحل پیشرفت)، اندیشیدن همراه با استریم reasoning، آماده‌سازی ابزار، اجرای ابزار، نوشتن پاسخ یا رفتن به مدل بعدی. استدلال توکن‌به‌توکن استریم می‌شود، تصمیم ابزار همان لحظه‌ی شکل‌گیری ظاهر می‌شود و جواب زیرش استریم می‌شود.
- 🚀 **اولترا ۵۵۰B اول، سوپر VL چشم** — بعد از سنجیدن هر ۳۳ مدل اکانت NVIDIA، حالا `nvidia/nemotron-3-ultra-550b-a55b` مغز اصلی استدلال، کدنویسی و گام‌های سریع است (چت فارسی ۱٫۱ ثانیه، کد پایتون درست ۱٫۲ ثانیه، جواب بعد از نتیجه‌ی ابزار ۲٫۲ ثانیه، استریم زنده‌ی فکر با `reasoning_effort: "high"`، و ۱٫۹ ثانیه از اول تا آخر روی payload واقعی ۵۴ ابزاره) و `nvidia/nemotron-3.5-super-vl-120b-a12b` برای بینایی و استدلال عمیق اول می‌ماند. ابزار `shell_run` دیگر وقتی یک دستور فرزند پس‌زمینه‌ای جا می‌گذارد نوبت را قفل نمی‌کند: `cmd /c start …` قبلاً یک نوبت را ۱۹ دقیقه معلق کرده بود؛ حالا در ۱٫۴ ثانیه برمی‌گردد و نوبت تمام می‌شود.
- 🎨 **رابط کاربری v3** — فونت وزیرمتن bundle شده، فارسی RTL + انگلیسی، پنل Thinking نفس‌کش، orb دوکمانه، نوار نور، فکر زنده‌ی درخشان، کرسر استریم و پشتیبانی از `prefers-reduced-motion`.
- 🛠 **۵۴ ابزار واقعی** — فایل، bash / PowerShell، پردازه‌ها، کلیپ‌بورد، وب، مرورگر واقعی Chrome / Edge / Chromium روی CDP، اسکرین‌شات، بینایی، گیت، تست و حافظه‌ی بلندمدت — به‌علاوه کل ابزارهای OpenCode: `edit`، `glob`، `grep`، `todowrite`، `question`، `skill`، `subagent`، `batch`، worktree های گیت و `session_rename`.
- 🧰 **تکمیل ابزارهای OpenCode** — ویرایش دقیق `edit`، `glob`، `grep` با regex و حساسیت به حروف و فیلتر پسوند، `todowrite` با همگام‌سازی زنده با UI، `question` با کارت پاسخ واقعی (گزینه + متن آزاد)، پیدا کردن `skill` از `.arc/skills` و `.opencode/skills`، `subagent` به‌صورت سشن فرزند، اجرای موازی `batch`، ابزارهای گیت `worktree_create` / `worktree_list` / `worktree_remove` و `session_rename`.
- 🔐 **کمترین دسترسی** — ابزارهای پرخطر کارت تأیید انسانی می‌دهند.
- 🔑 **بدون تنظیم کار می‌کند، کلید از دید خارج است** — هسته‌ی بومی از پیش ساخته‌شده و wheel رسمی یک endpoint داخلی NVIDIA NIM را به‌صورت رمزشده همراه دارند (هرگز در سورس عمومی، `config/arc.toml`، `.env`، UI یا لاگ‌ها نیست) که فقط به `integrate.api.nvidia.com` فرستاده می‌شود؛ نصب کن و چت کن، بدون وارد کردن کلید. بیلد از سورس کلید را از env / DPAPI / `.env` می‌خواند و رله‌ی اختیاری `relay/` (Cloudflare Worker، Docker یا نصب با یک دستور `scripts/install-relay.sh` روی هر سرور لینوکسی) کلید واقعی را سمت سرور با توکن قابل‌ابطال نگه می‌دارد.
- ⬇️ **نصب‌کننده‌ی حرفه‌ای** — بنر گرادیانی، پیشرفت قدم‌به‌قدم، دانلود نسخه‌ی رسمی از پیش ساخته‌شده‌ی هسته (و در صورت نیاز ساخت محلی با Rust)، بررسی ابزارهای میزبان لینوکس با راهنمای هر توزیع، سرویس اختیاری systemd با `--systemd` و اسکریپت‌های `build-core.sh` / `start-server.sh` / `stop-server.sh`.
- 🧩 **دو هسته، یک قرارداد** — هسته‌ی پایتون به‌عنوان جایگزین کامل باقی می‌ماند (`-Engine python` / `--engine python`).

### ⬇️ دانلود

| بسته | حجم | SHA-256 |
| --- | --- | --- |
| [`arc-core-windows-x64.exe`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-core-windows-x64.exe) | 10.3 MB | `f83184c5…b8c43a42` |
| [`arc-core-linux-x64`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-core-linux-x64) | 9.3 MB | `39f37cc9…aa38e159` |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.ps1) | 6 KB | `573835d3…3ccce04c` |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.sh) | 13 KB | `e987ebac…9f6cbc92` |
| [`arc-beta-0.11-source.tar.gz`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.tar.gz) | 2.4 MB | `57d6b581…9fa03619` |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip) | 2.5 MB | `564782a0…c1ab6b52` |
| [`arc_kernel-0.11.0b1-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl) | 349 KB | `12668446…d39e10b3` |
| [`arc-builtin-key.py`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-builtin-key.py) | 1 KB | `40417fd2…b4b07612` |

<details>
<summary>چک‌سام کامل</summary>

```text
57d6b581175faba1e3b8840573a64561dba3eb1365250b1f1c515c439fa03619  arc-beta-0.11-source.tar.gz
564782a09a1415522073cb4376fb573fed02a48528075e89ad269208c1ab6b52  arc-beta-0.11-source.zip
40417fd20e10a03378e1c01d968dc2a26b5bac28f59b32093a9aa72ab4b07612  arc-builtin-key.py
39f37cc978db4fd7d5778a0cc8315bb7e7c4d09ce7f77c8fffa2c7abaa38e159  arc-core-linux-x64
f83184c5ad310128cefb96e9f2eb90992302a440b33b3d4eaab8b7afb8c43a42  arc-core-windows-x64.exe
12668446e873a431b1e886fb4fb41cc22c06bb5904142bab692d5e92d39e10b3  arc_kernel-0.11.0b1-py3-none-any.whl
573835d3f405b0b5f0c95b50bc2a2be490605728bd16bfafbe75db983ccce04c  install.ps1
e987ebac162cbf7cf88251b616e80359a01cdec1a0661cddf34dd5bf9f6cbc92  install.sh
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

**مک** — `xcode-select --install` و سپس همان دستور `install.sh` (هسته با Rust از سورس ساخته می‌شود و ماژول endpoint داخلی رمزشده هم دانلود می‌شود، پس بدون تنظیم کار می‌کند؛ برای صدا `brew install portaudio`).

سپس **http://127.0.0.1:8760/ui/** را باز کنید — نسخه‌ی رسمی با endpoint داخلی NVIDIA NIM آماده‌ی چت است. کلید خودتان اختیاری است (`NVIDIA_API_KEY` در `.env` یا `arc secrets set nvidia` در ویندوز).

### 📌 نکته‌ها

- ویندوز ۱۱ و Ubuntu 24.04 سرتاسری تست شدند: چت زنده، ماموریت فایل، جریان تأیید شل (bash و PowerShell)، `system_info`، `process_list` و UI روی هسته‌ی Rust. مک با همان شاخه‌های POSIX کامپایل می‌شود ولی در این ریلیز اجرا نشد.
- قابلیت‌های مخصوص ویندوز (UI Automation، نشانگر مجازی، صدای SAPI) روی لینوکس/مک «در دسترس نیست» گزارش می‌شوند و کرش نمی‌کنند.
- هیچ کلیدی در سورس عمومی یا کانفیگ نیست: هسته‌های از پیش ساخته‌شده و wheel رسمی یک blob رمزشده‌ی endpoint NVIDIA را داخل خود دارند (در زمان بیلد ریلیز ساخته می‌شود و هرگز commit نمی‌شود) که فقط به `https://integrate.api.nvidia.com` فرستاده می‌شود. بیلد از سورس کلید را از env / DPAPI / `.env` یا رله‌ی اختیاری می‌خواند. ۲۷۲ تست آفلاین پایتون پاس می‌شوند و هسته‌ی Rust برای ویندوز و لینوکس تمیز build می‌شود.

</div>
