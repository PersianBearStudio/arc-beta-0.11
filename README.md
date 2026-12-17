<div align="center">
  <img src="docs/branding/banner.png" alt="A.R.C â€” Autonomous Reasoning Core" width="100%" />
</div>

<h1 align="center">A.R.C <sup><code>beta 0.11</code></sup></h1>

<p align="center">
  <b>Autonomous Reasoning Core</b> â€” a local-first AI agent that doesn't just chat.<br/>
  It sees your screen, drives real apps with a second cursor, and gets work done on your machine.
</p>

<p align="center">
  <a href="#-english">ðŸ‡¬ðŸ‡§ English</a> Â·
  <a href="#-ÙØ§Ø±Ø³ÛŒ">ðŸ‡®ðŸ‡· ÙØ§Ø±Ø³ÛŒ</a> Â·
  <a href="https://github.com/PersianBearStudio/arc-beta-0.11/releases/tag/v0.11.0-beta">â¬‡ Release</a> Â·
  <a href="PROJECT_STATUS.md">Status</a> Â·
  <a href="ARCHITECTURE.md">Architecture</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-0.11.0--beta-2ee6d6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/license-proprietary-8b5cf6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-2ee6d6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/tests-271%20passing-7ee787?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/lint-ruff%20clean-8b5cf6?style=flat-square&labelColor=0b1220" />
</p>

<div align="center">
  <img src="docs/screenshots/home.jpeg" alt="A.R.C home" width="880" />
</div>

---

## ðŸ‡¬ðŸ‡§ English

### Why A.R.C

Most "AI agents" stop at the chat box. A.R.C is built to **operate the computer**:

| | |
| --- | --- |
| ðŸ–± **A second cursor** | A separate, click-through pointer glides across your desktop and *acts* â€” while your own mouse keeps working. Inspired by Codex's computer use. |
| ðŸ§  **A real kernel** | observe â†’ understand â†’ plan â†’ execute â†’ verify â†’ learn, with durable missions, budgets and an audit trail. |
| ðŸ‘ **It can see** | DPI-aware screen capture, Windows UI Automation trees, OCR and a vision model for "what's on screen?". |
| ðŸ›  **56 tools** | files, shell, persistent PowerShell, web, browser, UI automation, real mouse/keyboard input, coding, memory, scheduling. |
| ðŸ—£ **Voice** | Whisper speech-in, neural Persian/English speech-out, wake word. |
| â° **Proactive** | A durable scheduler (interval / daily / once / folder-watch) that fires missions and notifies you. |
| ðŸ”’ **Local-first** | Your machine, your keys. Keys live in OS secure storage (Windows DPAPI), never in the repo. |
| ðŸŒ **Bilingual** | The agent answers in your language â€” Persian and English are first-class. |

### â¬‡ï¸ Download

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
| [`arc_kernel-0.11.0b1-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl) | Python wheel â€” the kernel + `arc` CLI |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip) | Full source snapshot (also `.tar.gz`) |
| [**All releases â†’**](https://github.com/PersianBearStudio/arc-beta-0.11/releases/tag/v0.11.0-beta) | Everything in one place |

> The installer is **friendly**: it prints a gradient banner, checks your Python, creates an isolated `.venv`, installs dependencies, seeds `.env` and (when Node is present) builds the UI â€” all without touching your global Python.

### ðŸªŸ Install on Windows

```powershell
# One command (PowerShell). Clones to $HOME\arc, then sets everything up.
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
```

```powershell
# â€¦or from a clone
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc
cd arc
.\scripts\install.ps1
```

Start it:

```powershell
.\scripts\start-server.ps1        # detached; prints the URL when healthy
# open http://127.0.0.1:8760/ui/
```

### ðŸ§ðŸŽ Install on Linux & macOS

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

### ðŸ”‘ Configure your model

A.R.C talks to any OpenAI-compatible endpoint. The default config targets NVIDIA NIM with Qwen4.

```bash
# Windows
.\.venv\Scripts\python.exe -m arc secrets set nvidia
# Linux / macOS
./.venv/bin/python -m arc secrets set nvidia
```

Or copy `.env.example` â†’ `.env` and fill in `ARC_PROVIDER__BASE_URL`, `ARC_PROVIDER__MODEL`
and your key. A fully local setup works too (Ollama on `http://127.0.0.1:11434/v1`).

### ðŸš€ First run

1. Open **http://127.0.0.1:8760/ui/**
2. Type or press the mic. Ask in Persian or English.
3. Flip the **pointer** toggle to enter cursor mode, then ask: *"open Calculator and work out 5 + 7 by clicking."*
4. Watch the second cursor glide to each button and do it.

### ðŸ§© Platform support

| Capability | Windows 11 | Linux | macOS |
| --- | :---: | :---: | :---: |
| Kernel, missions, memory, scheduler | âœ… | âœ… | âœ… |
| Files, shell, web, browser automation | âœ… | âœ… | âœ… |
| UI Automation (accessibility tree) | âœ… | â€” | â€” |
| Virtual cursor + real input injection | âœ… | â€” | â€” |
| Screen capture / vision | âœ… | âœ…* | âœ…* |
| Voice (STT/TTS) | âœ… | âœ…* | âœ…* |

\* needs the optional audio/vision packs installed by the installer.

### ðŸ›  CLI at a glance

| Command | What it does |
| --- | --- |
| `arc serve` | Start the API + UI server |
| `arc chat "â€¦"` | One-shot turn in the terminal |
| `arc chat` | Interactive REPL |
| `arc doctor --probe` | Honest report of what works on this machine |
| `arc tools` | List tools |
| `arc memory` | Inspect and edit long-term memory |
| `arc secrets set <name>` | Store a key in OS secure storage |
| `arc mission` | Inspect / resume / cancel missions |

### ðŸ”’ Security

- The agent can never widen its own privileges. Risky actions are gated by policy.
- Keys resolve from environment â†’ OS secure storage (DPAPI on Windows) â†’ `.env`. They never
  appear in source, logs or the UI.
- The local beta profile (`config/arc.local.toml`, git-ignored) runs autonomously for LOW/MEDIUM/HIGH
  work; **CRITICAL actions always require a human**, and OS-damaging paths/commands stay blocked.

### ðŸ§ª Development

```bash
python -m pytest -q          # 271 offline tests
ruff check arc tests         # lint
python -m arc doctor --probe # capability report
```

### ðŸ“„ License

Proprietary â€” this beta is distributed for evaluation. The owner may relicense. See the project owner.

---

<div dir="rtl" align="right">

## ðŸ‡®ðŸ‡· ÙØ§Ø±Ø³ÛŒ

### A.R.C Ú†ÛŒØ³ØªØŸ

**A.R.C (Ù‡Ø³ØªÙ‡â€ŒÛŒ Ø§Ø³ØªØ¯Ù„Ø§Ù„ Ø®ÙˆØ¯Ù…Ø®ØªØ§Ø±)** ÛŒÚ© Ø§ÛŒØ¬Ù†Øª Ù‡ÙˆØ´ Ù…ØµÙ†ÙˆØ¹ÛŒÙ Ù…Ø­Ù„ÛŒ Ø§Ø³Øª Ú©Ù‡ ÙÙ‚Ø· Ú†Øª Ù†Ù…ÛŒâ€ŒÚ©Ù†Ø¯Ø›
ÙˆØ§Ù‚Ø¹Ø§Ù‹ Ø±ÙˆÛŒ Ú©Ø§Ù…Ù¾ÛŒÙˆØªØ± Ø´Ù…Ø§ Ú©Ø§Ø± Ù…ÛŒâ€ŒÚ©Ù†Ø¯: ØµÙØ­Ù‡ Ø±Ø§ Ù…ÛŒâ€ŒØ¨ÛŒÙ†Ø¯ØŒ Ø¨Ø§ ÛŒÚ© **Ù…ÙˆØ³Ù Ø¯ÙˆÙ…** Ø¨Ø±Ù†Ø§Ù…Ù‡â€ŒÙ‡Ø§ Ø±Ø§
Ø§Ø¯Ø§Ø±Ù‡ Ù…ÛŒâ€ŒÚ©Ù†Ø¯ØŒ Ùˆ Ú©Ø§Ø±Ù‡Ø§ Ø±Ø§ ØªÙ…Ø§Ù… Ù…ÛŒâ€ŒÚ©Ù†Ø¯.

> Ø§Ù„Ù‡Ø§Ù…â€ŒÚ¯Ø±ÙØªÙ‡ Ø§Ø² Â«computer useÂ» Ú©Ø¯Ú©Ø³: ÛŒÚ© Ù†Ø´Ø§Ù†Ú¯Ø± Ù…Ø¬Ø§Ø²ÛŒ Ùˆ Ú©Ù„ÛŒÚ©â€ŒØ´Ùˆ Ú©Ù‡ Ú©Ù†Ø§Ø± Ù…ÙˆØ³Ù Ø®ÙˆØ¯Ù Ø´Ù…Ø§
> Ú©Ø§Ø± Ù…ÛŒâ€ŒÚ©Ù†Ø¯ â€” Ø¨Ø¯ÙˆÙ† Ø§ÛŒÙ†Ú©Ù‡ Ù…ÙˆØ³ ÙˆØ§Ù‚Ø¹ÛŒâ€ŒØªØ§Ù† Ø±Ø§ Ø¬Ø§Ø¨Ù‡â€ŒØ¬Ø§ Ú©Ù†Ø¯.

### Ú†Ø±Ø§ A.R.CØŸ

| | |
| --- | --- |
| ðŸ–± **Ù…ÙˆØ³ Ø¯ÙˆÙ…** | Ù†Ø´Ø§Ù†Ú¯Ø±ÛŒ Ø¬Ø¯Ø§ Ú©Ù‡ Ø±ÙˆÛŒ Ø¯Ø³Ú©ØªØ§Ù¾ Ù…ÛŒâ€ŒÙ„ØºØ²Ø¯ Ùˆ *Ø¹Ù…Ù„* Ù…ÛŒâ€ŒÚ©Ù†Ø¯Ø› Ù…ÙˆØ³ Ø®ÙˆØ¯ØªØ§Ù† Ø¢Ø²Ø§Ø¯ Ù…ÛŒâ€ŒÙ…Ø§Ù†Ø¯. |
| ðŸ§  **Ù‡Ø³ØªÙ‡â€ŒÛŒ ÙˆØ§Ù‚Ø¹ÛŒ** | Ú†Ø±Ø®Ù‡â€ŒÛŒ observe â†’ understand â†’ plan â†’ execute â†’ verify â†’ learn Ø¨Ø§ Ù…Ø£Ù…ÙˆØ±ÛŒØªâ€ŒÙ‡Ø§ÛŒ Ù…Ø§Ù†Ø¯Ú¯Ø§Ø±ØŒ Ø¨ÙˆØ¯Ø¬Ù‡ Ùˆ Ù…Ù…ÛŒØ²ÛŒ. |
| ðŸ‘ **Ù…ÛŒâ€ŒØ¨ÛŒÙ†Ø¯** | Ø§Ø³Ú©Ø±ÛŒÙ†â€ŒØ´Ø§Øª DPI-awareØŒ Ø¯Ø±Ø®Øª Ø¯Ø³ØªØ±Ø³â€ŒÙ¾Ø°ÛŒØ±ÛŒ ÙˆÛŒÙ†Ø¯ÙˆØ²ØŒ OCR Ùˆ Ù…Ø¯Ù„ Ø¨ÛŒÙ†Ø§ÛŒÛŒ. |
| ðŸ›  **ÛµÛ¶ Ø§Ø¨Ø²Ø§Ø±** | ÙØ§ÛŒÙ„ØŒ Ø´Ù„ØŒ PowerShell Ù¾Ø§ÛŒØ¯Ø§Ø±ØŒ ÙˆØ¨ØŒ Ù…Ø±ÙˆØ±Ú¯Ø±ØŒ UI AutomationØŒ ÙˆØ±ÙˆØ¯ÛŒ ÙˆØ§Ù‚Ø¹ÛŒÙ Ù…ÙˆØ³/Ú©ÛŒØ¨ÙˆØ±Ø¯ØŒ Ú©Ø¯Ù†ÙˆÛŒØ³ÛŒØŒ Ø­Ø§ÙØ¸Ù‡ØŒ Ø²Ù…Ø§Ù†â€ŒØ¨Ù†Ø¯. |
| ðŸ—£ **ØµØ¯Ø§** | Ø´Ù†ÛŒØ¯Ù† Ø¨Ø§ WhisperØŒ Ú¯ÙØªÙ† Ø¨Ø§ ØµØ¯Ø§ÛŒ ÙØ§Ø±Ø³ÛŒ/Ø§Ù†Ú¯Ù„ÛŒØ³ÛŒØŒ Ú©Ù„Ù…Ù‡â€ŒÛŒ Ø¨ÛŒØ¯Ø§Ø±Ø¨Ø§Ø´. |
| â° **Ø®ÙˆØ¯Ú¯Ø±Ø¯Ø§Ù†** | Ø²Ù…Ø§Ù†â€ŒØ¨Ù†Ø¯ Ù…Ø§Ù†Ø¯Ú¯Ø§Ø± (ÙØ§ØµÙ„Ù‡â€ŒØ§ÛŒ/Ø±ÙˆØ²Ø§Ù†Ù‡/ÛŒÚ©â€ŒØ¨Ø§Ø±/Ø±ØµØ¯Ù Ù¾ÙˆØ´Ù‡) Ø¨Ø§ Ø§Ø¹Ù„Ø§Ù†. |
| ðŸ”’ **Ù…Ø­Ù„ÛŒâ€ŒÙ…Ø­ÙˆØ±** | Ø¯Ø³ØªÚ¯Ø§Ù‡ Ùˆ Ú©Ù„ÛŒØ¯Ù‡Ø§ÛŒ Ø®ÙˆØ¯ØªØ§Ù†Ø› Ú©Ù„ÛŒØ¯Ù‡Ø§ Ø¯Ø± Ø­Ø§ÙØ¸Ù‡â€ŒÛŒ Ø§Ù…Ù† Ø³ÛŒØ³ØªÙ… (DPAPI)ØŒ Ù‡Ø±Ú¯Ø² Ø¯Ø± Ø±ÛŒÙ¾Ùˆ. |
| ðŸŒ **Ø¯ÙˆØ²Ø¨Ø§Ù†Ù‡** | ÙØ§Ø±Ø³ÛŒ Ùˆ Ø§Ù†Ú¯Ù„ÛŒØ³ÛŒ Ø²Ø¨Ø§Ù†Ù Ø§ÙˆÙ„ Ù‡Ø³ØªÙ†Ø¯. |

### â¬‡ï¸ Ø¯Ø§Ù†Ù„ÙˆØ¯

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

| Ø¨Ø³ØªÙ‡ | ØªÙˆØ¶ÛŒØ­ |
| --- | --- |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.ps1) | Ù†ØµØ¨â€ŒÚ©Ù†Ù†Ø¯Ù‡â€ŒÛŒ ÛŒÚ©â€ŒØ¯Ø³ØªÙˆØ±ÛŒÙ ÙˆÛŒÙ†Ø¯ÙˆØ² |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.sh) | Ù†ØµØ¨â€ŒÚ©Ù†Ù†Ø¯Ù‡â€ŒÛŒ ÛŒÚ©â€ŒØ¯Ø³ØªÙˆØ±ÛŒÙ Ù„ÛŒÙ†ÙˆÚ©Ø³/Ù…Ú© |
| [`arc_kernel-0.11.0b1-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl) | Ú†Ø±Ø®Ù Ù¾Ø§ÛŒØªÙˆÙ† (Ù‡Ø³ØªÙ‡ + CLI) |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip) | Ø³ÙˆØ±Ø³ Ú©Ø§Ù…Ù„ (Ø¨Ù‡â€ŒÙ‡Ù…Ø±Ø§Ù‡ `.tar.gz`) |
| [**Ù‡Ù…Ù‡â€ŒÛŒ Ù†Ø³Ø®Ù‡â€ŒÙ‡Ø§ â†’**](https://github.com/PersianBearStudio/arc-beta-0.11/releases/tag/v0.11.0-beta) | Ù‡Ù…Ù‡â€ŒÚ†ÛŒØ² ÛŒÚ©â€ŒØ¬Ø§ |

### ðŸªŸ Ù†ØµØ¨ Ø±ÙˆÛŒ ÙˆÛŒÙ†Ø¯ÙˆØ²

```powershell
# ÛŒÚ© Ø¯Ø³ØªÙˆØ± Ø¯Ø± PowerShell
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
```

ÛŒØ§ Ø§Ø² ÛŒÚ© Ú©Ù„ÙˆÙ†:

```powershell
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc
cd arc
.\scripts\install.ps1
.\scripts\start-server.ps1
# Ø³Ù¾Ø³ http://127.0.0.1:8760/ui/ Ø±Ø§ Ø¨Ø§Ø² Ú©Ù†ÛŒØ¯
```

### ðŸ§ðŸŽ Ù†ØµØ¨ Ø±ÙˆÛŒ Ù„ÛŒÙ†ÙˆÚ©Ø³ Ùˆ Ù…Ú©

```bash
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc
cd arc
bash scripts/install.sh
./.venv/bin/python -m arc serve
# Ø³Ù¾Ø³ http://127.0.0.1:8760/ui/ Ø±Ø§ Ø¨Ø§Ø² Ú©Ù†ÛŒØ¯
```

> **Ù¾Ø´ØªÛŒØ¨Ø§Ù†ÛŒ Ù„ÛŒÙ†ÙˆÚ©Ø³/Ù…Ú©:** Ù‡Ø³ØªÙ‡ØŒ Ù‡Ù…Ù‡â€ŒÛŒ Ø§Ø¨Ø²Ø§Ø±Ù‡Ø§ÛŒ ØºÛŒØ±ÙˆÛŒÙ†Ø¯ÙˆØ²ÛŒØŒ API Ùˆ CLI Ú©Ø§Ø± Ù…ÛŒâ€ŒÚ©Ù†Ù†Ø¯.
> Ù‚Ø§Ø¨Ù„ÛŒØªâ€ŒÙ‡Ø§ÛŒ Ù…Ø®ØµÙˆØµ ÙˆÛŒÙ†Ø¯ÙˆØ² (UI AutomationØŒ Ù†Ø´Ø§Ù†Ú¯Ø± Ù…Ø¬Ø§Ø²ÛŒØŒ ØµØ¯Ø§ÛŒ SAPI) Ø®ÙˆØ¯Ø´Ø§Ù† Ø±Ø§
> Â«Ø¯Ø± Ø¯Ø³ØªØ±Ø³ Ù†ÛŒØ³ØªÂ» Ú¯Ø²Ø§Ø±Ø´ Ù…ÛŒâ€ŒÚ©Ù†Ù†Ø¯ Ùˆ Ú©Ø±Ø´ Ù†Ù…ÛŒâ€ŒÚ©Ù†Ù†Ø¯. ØµØ¯Ø§ Ø¨Ù‡ PortAudio Ù†ÛŒØ§Ø² Ø¯Ø§Ø±Ø¯.

### ðŸ”‘ Ù¾ÛŒÚ©Ø±Ø¨Ù†Ø¯ÛŒ Ù…Ø¯Ù„

```bash
# ÙˆÛŒÙ†Ø¯ÙˆØ²
.\.venv\Scripts\python.exe -m arc secrets set nvidia
# Ù„ÛŒÙ†ÙˆÚ©Ø³/Ù…Ú©
./.venv/bin/python -m arc secrets set nvidia
```

ÛŒØ§ `.env.example` Ø±Ø§ Ø¨Ù‡ `.env` Ú©Ù¾ÛŒ Ú©Ù†ÛŒØ¯ Ùˆ `ARC_PROVIDER__BASE_URL` Ùˆ Ù…Ø¯Ù„/Ú©Ù„ÛŒØ¯ Ø±Ø§ Ù¾Ø± Ú©Ù†ÛŒØ¯.
Ø­Ø§Ù„Øª Ú©Ø§Ù…Ù„Ø§Ù‹ Ù…Ø­Ù„ÛŒ Ù‡Ù… Ù¾Ø´ØªÛŒØ¨Ø§Ù†ÛŒ Ù…ÛŒâ€ŒØ´ÙˆØ¯ (Ollama Ø±ÙˆÛŒ `http://127.0.0.1:11434/v1`).

### ðŸš€ Ø§ÙˆÙ„ÛŒÙ† Ø§Ø¬Ø±Ø§

1. **http://127.0.0.1:8760/ui/** Ø±Ø§ Ø¨Ø§Ø² Ú©Ù†ÛŒØ¯.
2. ØªØ§ÛŒÙ¾ Ú©Ù†ÛŒØ¯ ÛŒØ§ Ù…ÛŒÚ©Ø±ÙˆÙÙˆÙ† Ø±Ø§ Ø¨Ø²Ù†ÛŒØ¯Ø› ÙØ§Ø±Ø³ÛŒ ÛŒØ§ Ø§Ù†Ú¯Ù„ÛŒØ³ÛŒ.
3. Ø¯Ú©Ù…Ù‡â€ŒÛŒ **Ù†Ø´Ø§Ù†Ú¯Ø±** Ø±Ø§ Ø±ÙˆØ´Ù† Ú©Ù†ÛŒØ¯ Ùˆ Ø¨Ú¯ÙˆÛŒÛŒØ¯:
   *Â«Ù…Ø§Ø´ÛŒÙ†â€ŒØ­Ø³Ø§Ø¨ Ø±Ø§ Ø¨Ø§Ø² Ú©Ù† Ùˆ Ûµ + Û· Ø±Ø§ Ø¨Ø§ Ú©Ù„ÛŒÚ© Ø­Ø³Ø§Ø¨ Ú©Ù†.Â»*
4. Ø¨Ø¨ÛŒÙ†ÛŒØ¯ Ù†Ø´Ø§Ù†Ú¯Ø± Ø¯ÙˆÙ… Ø¨Ù‡ Ù‡Ø± Ø¯Ú©Ù…Ù‡ Ù¾Ø±ÙˆØ§Ø² Ù…ÛŒâ€ŒÚ©Ù†Ø¯ Ùˆ Ú©Ø§Ø± Ø±Ø§ Ø§Ù†Ø¬Ø§Ù… Ù…ÛŒâ€ŒØ¯Ù‡Ø¯.

### ðŸ§© Ù¾Ø´ØªÛŒØ¨Ø§Ù†ÛŒ Ù¾Ù„ØªÙØ±Ù…

| Ù‚Ø§Ø¨Ù„ÛŒØª | ÙˆÛŒÙ†Ø¯ÙˆØ² Û±Û± | Ù„ÛŒÙ†ÙˆÚ©Ø³ | Ù…Ú© |
| --- | :---: | :---: | :---: |
| Ù‡Ø³ØªÙ‡ØŒ Ù…Ø£Ù…ÙˆØ±ÛŒØªØŒ Ø­Ø§ÙØ¸Ù‡ØŒ Ø²Ù…Ø§Ù†â€ŒØ¨Ù†Ø¯ | âœ… | âœ… | âœ… |
| ÙØ§ÛŒÙ„ØŒ Ø´Ù„ØŒ ÙˆØ¨ØŒ Ù…Ø±ÙˆØ±Ú¯Ø± | âœ… | âœ… | âœ… |
| UI Automation | âœ… | â€” | â€” |
| Ù†Ø´Ø§Ù†Ú¯Ø± Ù…Ø¬Ø§Ø²ÛŒ + ÙˆØ±ÙˆØ¯ÛŒ ÙˆØ§Ù‚Ø¹ÛŒ | âœ… | â€” | â€” |
| Ø§Ø³Ú©Ø±ÛŒÙ†â€ŒØ´Ø§Øª / Ø¨ÛŒÙ†Ø§ÛŒÛŒ | âœ… | âœ…* | âœ…* |
| ØµØ¯Ø§ (STT/TTS) | âœ… | âœ…* | âœ…* |

\* Ø¨Ø§ Ù†ØµØ¨ Ø¨Ø³ØªÙ‡â€ŒÙ‡Ø§ÛŒ Ø§Ø®ØªÛŒØ§Ø±ÛŒÙ ØµØ¯Ø§/Ø¨ÛŒÙ†Ø§ÛŒÛŒ Ú©Ù‡ Ù†ØµØ¨â€ŒÚ©Ù†Ù†Ø¯Ù‡ Ø§Ø±Ø§Ø¦Ù‡ Ù…ÛŒâ€ŒØ¯Ù‡Ø¯.

### ðŸ”’ Ø§Ù…Ù†ÛŒØª

- Ø§ÛŒØ¬Ù†Øª Ù‡Ø±Ú¯Ø² Ù†Ù…ÛŒâ€ŒØªÙˆØ§Ù†Ø¯ Ø³Ø·Ø­ Ø¯Ø³ØªØ±Ø³ÛŒ Ø®ÙˆØ¯Ø´ Ø±Ø§ Ø¨Ø§Ù„Ø§ Ø¨Ø¨Ø±Ø¯.
- Ú©Ù„ÛŒØ¯Ù‡Ø§ Ø§Ø² Ù…Ø­ÛŒØ· â†’ Ø­Ø§ÙØ¸Ù‡â€ŒÛŒ Ø§Ù…Ù† Ø³ÛŒØ³ØªÙ… (DPAPI) â†’ `.env` Ø®ÙˆØ§Ù†Ø¯Ù‡ Ù…ÛŒâ€ŒØ´ÙˆÙ†Ø¯ Ùˆ Ø¯Ø± Ø³ÙˆØ±Ø³/Ù„Ø§Ú¯/UI Ù†ÛŒØ³ØªÙ†Ø¯.
- Ù¾Ø±ÙˆÙØ§ÛŒÙ„ Ø¨ØªØ§ (`config/arc.local.toml`ØŒ Ø®Ø§Ø±Ø¬ Ø§Ø² Ú¯ÛŒØª) Ú©Ø§Ø±Ù‡Ø§ÛŒ LOW/MEDIUM/HIGH Ø±Ø§ Ø®ÙˆØ¯Ú©Ø§Ø± Ø§Ù†Ø¬Ø§Ù… Ù…ÛŒâ€ŒØ¯Ù‡Ø¯Ø›
  Ø§Ù…Ø§ Ú©Ø§Ø±Ù‡Ø§ÛŒ **CRITICAL Ù‡Ù…ÛŒØ´Ù‡ Ù†ÛŒØ§Ø² Ø¨Ù‡ ØªØ£ÛŒÛŒØ¯ Ø§Ù†Ø³Ø§Ù†** Ø¯Ø§Ø±Ù†Ø¯ Ùˆ Ù…Ø³ÛŒØ±/ÙØ±Ù…Ø§Ù†â€ŒÙ‡Ø§ÛŒ Ø®Ø·Ø±Ù†Ø§Ú© Ù…Ø³Ø¯ÙˆØ¯ Ù…ÛŒâ€ŒÙ…Ø§Ù†Ù†Ø¯.

### ðŸ§ª ØªÙˆØ³Ø¹Ù‡

```bash
python -m pytest -q          # Û²Û¶Û± ØªØ³Øª Ø¢ÙÙ„Ø§ÛŒÙ†
ruff check arc tests         # Ù„ÛŒÙ†Øª
python -m arc doctor --probe # Ú¯Ø²Ø§Ø±Ø´ ÙˆØ§Ù‚Ø¹ÛŒ Ù‚Ø§Ø¨Ù„ÛŒØªâ€ŒÙ‡Ø§
```

### ðŸ“„ Ù…Ø¬ÙˆØ²

Ø§Ø®ØªØµØ§ØµÛŒ (Proprietary) â€” Ø§ÛŒÙ† Ø¨ØªØ§ Ø¨Ø±Ø§ÛŒ Ø§Ø±Ø²ÛŒØ§Ø¨ÛŒ Ù…Ù†ØªØ´Ø± Ø´Ø¯Ù‡ Ø§Ø³Øª. Ù…Ø§Ù„Ú© Ù…ÛŒâ€ŒØªÙˆØ§Ù†Ø¯ Ù…Ø¬ÙˆØ² Ø±Ø§ ØªØºÛŒÛŒØ± Ø¯Ù‡Ø¯.

---

<p align="center">
  <img src="docs/branding/logo.png" alt="A.R.C" width="72" /><br/>
  <sub>Built for people who want an agent that actually <b>does</b> the work.</sub>
</p>

</div>
