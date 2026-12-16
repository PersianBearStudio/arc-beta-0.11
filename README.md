<div align="center">
  <img src="docs/branding/banner.png" alt="A.R.C — Autonomous Reasoning Core" width="100%" />
</div>

<h1 align="center">A.R.C <sup><code>beta 0.11</code></sup></h1>

<p align="center">
  <b>Autonomous Reasoning Core</b> — a local-first AI agent that doesn't just chat.<br/>
  It sees your screen, drives real apps with a second cursor, and gets work done on your machine.
</p>

<p align="center">
  <a href="#-english">🇬🇧 English</a> ·
  <a href="#-فارسی">🇮🇷 فارسی</a> ·
  <a href="https://github.com/PersianBearStudio/arc-beta-0.11/releases/tag/v0.11.0-beta">⬇ Release</a> ·
  <a href="PROJECT_STATUS.md">Status</a> ·
  <a href="ARCHITECTURE.md">Architecture</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-0.11.0--beta-2ee6d6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/license-proprietary-8b5cf6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-2ee6d6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/tests-261%20passing-7ee787?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/lint-ruff%20clean-8b5cf6?style=flat-square&labelColor=0b1220" />
</p>

<div align="center">
  <img src="docs/screenshots/home.jpeg" alt="A.R.C home" width="880" />
</div>

---

## 🇬🇧 English

### Why A.R.C

Most "AI agents" stop at the chat box. A.R.C is built to **operate the computer**:

| | |
| --- | --- |
| 🖱 **A second cursor** | A separate, click-through pointer glides across your desktop and *acts* — while your own mouse keeps working. Inspired by Codex's computer use. |
| 🧠 **A real kernel** | observe → understand → plan → execute → verify → learn, with durable missions, budgets and an audit trail. |
| 👁 **It can see** | DPI-aware screen capture, Windows UI Automation trees, OCR and a vision model for "what's on screen?". |
| 🛠 **56 tools** | files, shell, persistent PowerShell, web, browser, UI automation, real mouse/keyboard input, coding, memory, scheduling. |
| 🗣 **Voice** | Whisper speech-in, neural Persian/English speech-out, wake word. |
| ⏰ **Proactive** | A durable scheduler (interval / daily / once / folder-watch) that fires missions and notifies you. |
| 🔒 **Local-first** | Your machine, your keys. Keys live in OS secure storage (Windows DPAPI), never in the repo. |
| 🌍 **Bilingual** | The agent answers in your language — Persian and English are first-class. |

### ⬇️ Download

<p align="center">
  <a href="https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.ps1">
    <img src="https://img.shields.io/badge/Windows-install.ps1-2ee6d6?style=for-the-badge&logo=windows&logoColor=0b1220" height="34" />
  </a>
  <a href="https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.sh">
    <img src="https://img.shields.io/badge/Linux%20%7C%20macOS-install.sh-8b5cf6?style=for-the-badge&logo=linux&logoColor=white" height="34" />
  </a>
  <a href="https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl">
    <img src="https://img.shields.io/badge/python-.whl-3776AB?style=for-the-badge&logo=python&logoColor=white" height="34" />
  </a>
  <a href="https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip">
    <img src="https://img.shields.io/badge/source-.zip-6b7280?style=for-the-badge&logo=github&logoColor=white" height="34" />
  </a>
</p>

| Package | What it is |
| --- | --- |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.ps1) | Windows one-command installer (venv, deps, `.env`, UI build) |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.sh) | Linux / macOS one-command installer |
| [`arc_kernel-0.11.0b1-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl) | Python wheel — the kernel + `arc` CLI |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip) | Full source snapshot (also `.tar.gz`) |
| [**All releases →**](https://github.com/PersianBearStudio/arc-beta-0.11/releases/tag/v0.11.0-beta) | Everything in one place |

> The installer is **friendly**: it prints a gradient banner, checks your Python, creates an isolated `.venv`, installs dependencies, seeds `.env` and (when Node is present) builds the UI — all without touching your global Python.

### 🪟 Install on Windows

```powershell
# One command (PowerShell). Clones to $HOME\arc, then sets everything up.
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
```

```powershell
# …or from a clone
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc
cd arc
.\scripts\install.ps1
```

Start it:

```powershell
.\scripts\start-server.ps1        # detached; prints the URL when healthy
# open http://127.0.0.1:8760/ui/
```

### 🐧🍎 Install on Linux & macOS

```bash
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc
cd arc
bash scripts/install.sh

# start the server + UI
./.venv/bin/python -m arc serve
# open http://127.0.0.1:8760/ui/
```

Prefer the CLI?

```bash
./.venv/bin/python -m arc chat "summarise what this folder does"
./.venv/bin/python -m arc doctor --probe
```

> **Linux/macOS support:** the kernel, every tool that doesn't need Windows, the HTTP/WebSocket
> API and the CLI run normally. Windows-only features (UI Automation, the virtual cursor overlay,
> SAPI voices) report themselves as unavailable instead of crashing. Audio needs PortAudio
> (`sudo apt install libportaudio2` / `brew install portaudio`).

### 🔑 Configure your model

A.R.C talks to any OpenAI-compatible endpoint. The default config targets NVIDIA NIM with Qwen4.

```bash
# Windows
.\.venv\Scripts\python.exe -m arc secrets set nvidia
# Linux / macOS
./.venv/bin/python -m arc secrets set nvidia
```

Or copy `.env.example` → `.env` and fill in `ARC_PROVIDER__BASE_URL`, `ARC_PROVIDER__MODEL`
and your key. A fully local setup works too (Ollama on `http://127.0.0.1:11434/v1`).

### 🚀 First run

1. Open **http://127.0.0.1:8760/ui/**
2. Type or press the mic. Ask in Persian or English.
3. Flip the **pointer** toggle to enter cursor mode, then ask: *"open Calculator and work out 5 + 7 by clicking."*
4. Watch the second cursor glide to each button and do it.

### 🧩 Platform support

| Capability | Windows 11 | Linux | macOS |
| --- | :---: | :---: | :---: |
| Kernel, missions, memory, scheduler | ✅ | ✅ | ✅ |
| Files, shell, web, browser automation | ✅ | ✅ | ✅ |
| UI Automation (accessibility tree) | ✅ | — | — |
| Virtual cursor + real input injection | ✅ | — | — |
| Screen capture / vision | ✅ | ✅* | ✅* |
| Voice (STT/TTS) | ✅ | ✅* | ✅* |

\* needs the optional audio/vision packs installed by the installer.

### 🛠 CLI at a glance

| Command | What it does |
| --- | --- |
| `arc serve` | Start the API + UI server |
| `arc chat "…"` | One-shot turn in the terminal |
| `arc chat` | Interactive REPL |
| `arc doctor --probe` | Honest report of what works on this machine |
| `arc tools` | List tools |
| `arc memory` | Inspect and edit long-term memory |
| `arc secrets set <name>` | Store a key in OS secure storage |
| `arc mission` | Inspect / resume / cancel missions |

### 🔒 Security

- The agent can never widen its own privileges. Risky actions are gated by policy.
- Keys resolve from environment → OS secure storage (DPAPI on Windows) → `.env`. They never
  appear in source, logs or the UI.
- The local beta profile (`config/arc.local.toml`, git-ignored) runs autonomously for LOW/MEDIUM/HIGH
  work; **CRITICAL actions always require a human**, and OS-damaging paths/commands stay blocked.

### 🧪 Development

```bash
python -m pytest -q          # 261 offline tests
ruff check arc tests         # lint
python -m arc doctor --probe # capability report
```

### 📄 License

Proprietary — this beta is distributed for evaluation. The owner may relicense. See the project owner.

---

<div dir="rtl" align="right">

## 🇮🇷 فارسی

### A.R.C چیست؟

**A.R.C (هسته‌ی استدلال خودمختار)** یک ایجنت هوش مصنوعیِ محلی است که فقط چت نمی‌کند؛
واقعاً روی کامپیوتر شما کار می‌کند: صفحه را می‌بیند، با یک **موسِ دوم** برنامه‌ها را
اداره می‌کند، و کارها را تمام می‌کند.

> الهام‌گرفته از «computer use» کدکس: یک نشانگر مجازی و کلیک‌شو که کنار موسِ خودِ شما
> کار می‌کند — بدون اینکه موس واقعی‌تان را جابه‌جا کند.

### چرا A.R.C؟

| | |
| --- | --- |
| 🖱 **موس دوم** | نشانگری جدا که روی دسکتاپ می‌لغزد و *عمل* می‌کند؛ موس خودتان آزاد می‌ماند. |
| 🧠 **هسته‌ی واقعی** | چرخه‌ی observe → understand → plan → execute → verify → learn با مأموریت‌های ماندگار، بودجه و ممیزی. |
| 👁 **می‌بیند** | اسکرین‌شات DPI-aware، درخت دسترس‌پذیری ویندوز، OCR و مدل بینایی. |
| 🛠 **۵۶ ابزار** | فایل، شل، PowerShell پایدار، وب، مرورگر، UI Automation، ورودی واقعیِ موس/کیبورد، کدنویسی، حافظه، زمان‌بند. |
| 🗣 **صدا** | شنیدن با Whisper، گفتن با صدای فارسی/انگلیسی، کلمه‌ی بیدارباش. |
| ⏰ **خودگردان** | زمان‌بند ماندگار (فاصله‌ای/روزانه/یک‌بار/رصدِ پوشه) با اعلان. |
| 🔒 **محلی‌محور** | دستگاه و کلیدهای خودتان؛ کلیدها در حافظه‌ی امن سیستم (DPAPI)، هرگز در ریپو. |
| 🌍 **دوزبانه** | فارسی و انگلیسی زبانِ اول هستند. |

### ⬇️ دانلود

<p align="center">
  <a href="https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.ps1">
    <img src="https://img.shields.io/badge/Windows-install.ps1-2ee6d6?style=for-the-badge&logo=windows&logoColor=0b1220" height="34" />
  </a>
  <a href="https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.sh">
    <img src="https://img.shields.io/badge/Linux%20%7C%20macOS-install.sh-8b5cf6?style=for-the-badge&logo=linux&logoColor=white" height="34" />
  </a>
  <a href="https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl">
    <img src="https://img.shields.io/badge/python-.whl-3776AB?style=for-the-badge&logo=python&logoColor=white" height="34" />
  </a>
  <a href="https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip">
    <img src="https://img.shields.io/badge/source-.zip-6b7280?style=for-the-badge&logo=github&logoColor=white" height="34" />
  </a>
</p>

| بسته | توضیح |
| --- | --- |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.ps1) | نصب‌کننده‌ی یک‌دستوریِ ویندوز |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.sh) | نصب‌کننده‌ی یک‌دستوریِ لینوکس/مک |
| [`arc_kernel-0.11.0b1-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl) | چرخِ پایتون (هسته + CLI) |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip) | سورس کامل (به‌همراه `.tar.gz`) |
| [**همه‌ی نسخه‌ها →**](https://github.com/PersianBearStudio/arc-beta-0.11/releases/tag/v0.11.0-beta) | همه‌چیز یک‌جا |

### 🪟 نصب روی ویندوز

```powershell
# یک دستور در PowerShell
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
```

یا از یک کلون:

```powershell
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc
cd arc
.\scripts\install.ps1
.\scripts\start-server.ps1
# سپس http://127.0.0.1:8760/ui/ را باز کنید
```

### 🐧🍎 نصب روی لینوکس و مک

```bash
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc
cd arc
bash scripts/install.sh
./.venv/bin/python -m arc serve
# سپس http://127.0.0.1:8760/ui/ را باز کنید
```

> **پشتیبانی لینوکس/مک:** هسته، همه‌ی ابزارهای غیرویندوزی، API و CLI کار می‌کنند.
> قابلیت‌های مخصوص ویندوز (UI Automation، نشانگر مجازی، صدای SAPI) خودشان را
> «در دسترس نیست» گزارش می‌کنند و کرش نمی‌کنند. صدا به PortAudio نیاز دارد.

### 🔑 پیکربندی مدل

```bash
# ویندوز
.\.venv\Scripts\python.exe -m arc secrets set nvidia
# لینوکس/مک
./.venv/bin/python -m arc secrets set nvidia
```

یا `.env.example` را به `.env` کپی کنید و `ARC_PROVIDER__BASE_URL` و مدل/کلید را پر کنید.
حالت کاملاً محلی هم پشتیبانی می‌شود (Ollama روی `http://127.0.0.1:11434/v1`).

### 🚀 اولین اجرا

1. **http://127.0.0.1:8760/ui/** را باز کنید.
2. تایپ کنید یا میکروفون را بزنید؛ فارسی یا انگلیسی.
3. دکمه‌ی **نشانگر** را روشن کنید و بگویید:
   *«ماشین‌حساب را باز کن و ۵ + ۷ را با کلیک حساب کن.»*
4. ببینید نشانگر دوم به هر دکمه پرواز می‌کند و کار را انجام می‌دهد.

### 🧩 پشتیبانی پلتفرم

| قابلیت | ویندوز ۱۱ | لینوکس | مک |
| --- | :---: | :---: | :---: |
| هسته، مأموریت، حافظه، زمان‌بند | ✅ | ✅ | ✅ |
| فایل، شل، وب، مرورگر | ✅ | ✅ | ✅ |
| UI Automation | ✅ | — | — |
| نشانگر مجازی + ورودی واقعی | ✅ | — | — |
| اسکرین‌شات / بینایی | ✅ | ✅* | ✅* |
| صدا (STT/TTS) | ✅ | ✅* | ✅* |

\* با نصب بسته‌های اختیاریِ صدا/بینایی که نصب‌کننده ارائه می‌دهد.

### 🔒 امنیت

- ایجنت هرگز نمی‌تواند سطح دسترسی خودش را بالا ببرد.
- کلیدها از محیط → حافظه‌ی امن سیستم (DPAPI) → `.env` خوانده می‌شوند و در سورس/لاگ/UI نیستند.
- پروفایل بتا (`config/arc.local.toml`، خارج از گیت) کارهای LOW/MEDIUM/HIGH را خودکار انجام می‌دهد؛
  اما کارهای **CRITICAL همیشه نیاز به تأیید انسان** دارند و مسیر/فرمان‌های خطرناک مسدود می‌مانند.

### 🧪 توسعه

```bash
python -m pytest -q          # ۲۶۱ تست آفلاین
ruff check arc tests         # لینت
python -m arc doctor --probe # گزارش واقعی قابلیت‌ها
```

### 📄 مجوز

اختصاصی (Proprietary) — این بتا برای ارزیابی منتشر شده است. مالک می‌تواند مجوز را تغییر دهد.

---

<p align="center">
  <img src="docs/branding/logo.png" alt="A.R.C" width="72" /><br/>
  <sub>Built for people who want an agent that actually <b>does</b> the work.</sub>
</p>

</div>