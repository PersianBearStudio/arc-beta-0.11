<p align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/branding/banner.png" alt="A.R.C" width="100%" />
</p>

<h1 align="center">A.R.C <code>v1.0.0</code></h1>
<p align="center"><b>Autonomous Reasoning Core</b> — a local-first AI agent with a native Rust core, 54 real tools, live thinking, and a bilingual Persian / English cockpit. Now on <b>Windows</b>, <b>Linux</b> and <b>macOS</b>.</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-1.0.0-2ee6d6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/core-Rust%20native-2ee6d6?style=flat-square&labelColor=0b1220&logo=rust&logoColor=white" />
  <img src="https://img.shields.io/badge/tools-54-7ee787?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/thinking-live%20stream-8b5cf6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/tests-272%20passing-7ee787?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-2ee6d6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/UI-Persian%20%7C%20English%20(RTL)-f0b429?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/license-proprietary-8b5cf6?style=flat-square&labelColor=0b1220" />
</p>

---

## 🎉 A.R.C turns 1.0

A.R.C is a local-first agent that does not just chat — it actually works on your computer: reads and writes files, runs shells, drives a real browser over CDP, sees your screen, manages git, remembers you, and asks a human before anything risky. **v1.0.0** is the first stable release: the native Rust core is the default engine, the toolset grows to **54 tools** with the complete OpenCode toolset, the Thinking panel shows every step live, and the UI now includes a real interactive question card.

### 🆕 New since beta 0.11

- **12 new native tools — the complete OpenCode toolset**: `edit`, `glob`, `grep`, `todowrite`, `question`, `skill`, `subagent`, `batch`, `worktree_create`, `worktree_list`, `worktree_remove`, `session_rename` → **42 → 54 tools**.
- **Interactive question card** — `question` asks you with options, multi-select and free text; the card appears right in the chat, the turn waits for your answer, and the answer goes back to the model (`POST /api/questions/{id}/answer`, `GET /api/questions/pending`).
- **Live todo lists** — `todowrite` keeps a per-session task list, exposed at `GET /api/sessions/{id}/todos` and pushed to the UI with `todo.updated`.
- **Subagents** — `subagent` runs a child session (`subagent: <description>`) one level deep, with its own trace; child approvals are auto-denied and the child's final answer is returned to the parent.
- **Parallel batches** — `batch` runs up to 8 independent tool calls in parallel; approval-gated tools and `batch` itself are refused.
- **Git worktrees** — `worktree_create` / `worktree_list` / `worktree_remove` manage `<workspace>/.arc/worktrees/<name>` on branch `arc/<name>`.
- **Skills** — `skill` discovers `SKILL.md` files under `<workspace>/.arc/skills`, `<workspace>/.opencode/skills`, `~/.arc/skills` and `~/.config/opencode/skills`; available skills are advertised in the system prompt.
- **Session rename** — `session_rename` updates the title in SQLite and emits `session.renamed`.
- **Version 1.0.0 everywhere** — core, Python kernel, UI, installers and branding; refreshed `v1.0.0` banner and social card.

---

## ✨ Highlights

- ⚡ **Native Rust core is the default engine** — `arc-rs/` (axum + tokio + reqwest + rusqlite, ~10,200 lines) speaks the same HTTP / WebSocket API and the same SQLite file as the Python kernel, so the UI and every saved session just work. 54 tools, native tool-calling loop, SSE streaming with `reasoning_content`, tool-call previews, automatic model fallback and a full mission trace.
- 🧰 **OpenCode toolset parity** — exact-string `edit` (with `replace_all`), `glob` (glob + walkdir, skips `.git` / `node_modules` / `target` / `__pycache__` / `.venv` by default), `grep` (regex, case sensitivity, `include` filter, literal mode), `todowrite`, `question`, `skill`, `subagent`, `batch`, git worktrees and `session_rename` — all native Rust, no Node.js required.
- 🧠 **Live thinking, everywhere** — the core streams `agent.status` events the moment anything changes, so from the first second of every new chat the Thinking panel shows what the agent is really doing: connecting to the model, sending the 54 tools, waiting for the first token (live wave, model chip, elapsed timer, progress pills), thinking as the reasoning streams, preparing a tool call, running a tool, writing the answer, or falling back to the next model. Reasoning streams token by token, a tool call appears the moment it is being formed, narration folds into the same thought flow, and the answer streams right below it.
- 🚀 **Ultra 550B leads, Super VL sees** — after benchmarking all 33 models on the NVIDIA account, `nvidia/nemotron-3-ultra-550b-a55b` is the lead brain for reasoning, coding and fast steps (`reasoning_effort: "high"`, reasoning streamed live) and `nvidia/nemotron-3.5-super-vl-120b-a12b` stays first for vision and deep thinking. `qwen/qwen4-35b-a3b` and `nvidia/nemotron-3.5-lightning-30b-a3b` back them up.
- 🩹 **`shell_run` can no longer freeze a turn** — when a command leaves a background child holding the pipes, the core drains the pipes with a bounded 1.2 s window and tree-kills on timeout (`taskkill /PID <pid> /T /F` on Windows). A detached `cmd /c start …` froze a turn for 19 minutes before; now it returns in 1.4 s and the turn finishes.
- 🎨 **UI v3 — "Liquid Obsidian"** — Vazirmatn bundled (no CDN), RTL-first Persian + English mirror, breathing Thinking panel, double-arc orb, sheen sweep, glowing live thought, phase pills, streaming caret, interactive question card, `prefers-reduced-motion` support.
- 🐧 **Linux is a first-class citizen** — `shell_run` runs `bash` (falling back to `sh`), processes come from `ps` / `kill`, `app_launch` uses `xdg-open`, clipboard uses `wl-copy` / `xclip` / `xsel`, screenshots use `gnome-screenshot` / `scrot` / `grim` / ImageMagick `import`, browser discovery finds Chrome / Chromium / Edge / Brave on every OS, the system prompt reports the real OS and shell, and TLS is rustls (no OpenSSL headers needed to build). Built and exercised on **Ubuntu 24.04**.
- 🔐 **Least privilege** — high-risk tools (`shell_run`, `shell_run_cmd`, `fs_delete`, `process_kill`, `workspace_set`, `clipboard_get`, `browser_eval`, `memory_forget`) pause for an explicit human approval the agent can never grant itself; subagent approvals are denied automatically.
- 🔑 **Works out of the box, key stays out of sight** — the official prebuilt native core and kernel wheel carry a built-in NVIDIA NIM endpoint encrypted at build time (never in the public source, `config/arc.toml`, `.env`, the UI or logs) and only ever sent to `integrate.api.nvidia.com`; install and chat, no key to enter. Source builds read `NVIDIA_API_KEY` from env / DPAPI / `.env`, and the optional `relay/` (Cloudflare Worker, Docker, or one-command `scripts/install-relay.sh` on any Linux server) keeps the real key server-side with a revocable client token if you prefer.
- ⬇️ **Installers that feel like a product** — gradient banner, step-by-step progress, official prebuilt core downloaded first (falling back to a local Rust build), Linux desktop-helper checks with per-distro hints, optional `--systemd` user service, and `build-core.sh` / `start-server.sh` / `stop-server.sh` mirroring the PowerShell scripts.
- 🧩 **Two cores, one contract** — the Python kernel (`arc/`) stays as a full fallback (56 tools, voice, durable scheduler, Windows UI Automation, virtual cursor): `-Engine python` / `--engine python`.
- ✅ **Quality** — 272 offline Python tests pass, `ruff check` is clean, the Rust core builds clean for Windows and Linux, and the full flow was exercised live: chat, file missions, shell approval flow, browser CDP, vision, `question` card, `skill`, `subagent`, `batch`, worktrees and session rename.

---

## 🖼 Screenshots

<div align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/screenshots/v3-thinking.png" alt="Live thinking" width="860" />
  <br/>
  <sub><b>Live thinking</b> — reasoning streams in place, the active phase lights up, the answer types out right below.</sub>
</div>

<br/>

<div align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/screenshots/question-card.png" alt="Question card" width="860" />
  <br/>
  <sub><b>Interactive question card</b> — <code>question</code> asks with options + free text, the turn waits, and the answer goes back to the model.</sub>
</div>

<br/>

<div align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/screenshots/v3-home.png" alt="A.R.C home" width="860" />
  <br/>
  <sub><b>The cockpit</b> — RTL-first Persian UI, live session list, tool count and routing at a glance.</sub>
</div>

<br/>

<div align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/screenshots/v3-trace.png" alt="Mission trace" width="860" />
  <br/>
  <sub><b>Mission trace</b> — every tool call with its real arguments, result and duration stays inspectable.</sub>
</div>

<br/>

<div align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/screenshots/v3-models.png" alt="Models & routing" width="860" />
  <br/>
  <sub><b>Models &amp; routing</b> — per-role routing with one-click fallback ordering.</sub>
</div>

---

## 🧰 The 54 tools

| Group | Tools |
| --- | --- |
| **Files** (10) | `fs_list` · `fs_read` · `fs_write` · `fs_mkdir` · `fs_move` · `fs_delete` · `fs_search` · `edit` · `glob` · `grep` |
| **Code** (3) | `code_apply_patch` · `code_read_symbols` · `run_tests` |
| **Shell & system** (8) | `shell_run` · `shell_run_cmd` · `process_list` · `process_kill` · `app_launch` · `system_info` · `workspace_set` · `notify` |
| **Clipboard** (2) | `clipboard_get` · `clipboard_set` |
| **Web** (2) | `web_fetch` · `web_search` |
| **Browser — real Edge/Chrome over CDP** (8) | `browser_open` · `browser_read` · `browser_click` · `browser_type` · `browser_screenshot` · `browser_eval` · `browser_wait` · `browser_close` |
| **Vision** (3) | `screen_capture` · `send_image` · `screen_describe` |
| **Git & projects** (6) | `git_status` · `git_diff` · `git_log` · `git_commit` · `git_branch` · `project_detect` |
| **Memory** (3) | `memory_remember` · `memory_recall` · `memory_forget` |
| **Planning & interaction** (4) | `todowrite` · `question` · `skill` · `session_rename` |
| **Automation** (2) | `subagent` · `batch` |
| **Worktrees** (3) | `worktree_create` · `worktree_list` · `worktree_remove` |

High-risk tools raise an approval card and wait for a human decision (with a timeout). The OpenCode-parity tools (`edit`, `glob`, `grep`, `todowrite`, `question`, `skill`, `subagent`, `batch`, `worktree_*`, `session_rename`) ship in the native Rust core.

---

## 🧠 Models & routing

| Role | First choice | Fallbacks |
| --- | --- | --- |
| `reasoning` | `nvidia/nemotron-3-ultra-550b-a55b` | Super VL 120B → Qwen4 35B → Lightning 30B |
| `coding` | `nvidia/nemotron-3-ultra-550b-a55b` | Super VL 120B → Qwen4 35B → Lightning 30B |
| `fast` | `nvidia/nemotron-3-ultra-550b-a55b` | Lightning 30B |
| `vision` | `nvidia/nemotron-3.5-super-vl-120b-a12b` | — |
| `embedding` | `nvidia/nemotron-3.5-embed-8b` | local feature-hashing vectoriser (when degraded) |

Measured live on this account:

| Scenario | Result |
| --- | --- |
| Persian greeting, end-to-end (live reasoning + answer streamed) | **1.9 s** |
| Greeting on the real 54-tool payload | **1.86 s** |
| Tool call (`system_info`) → tool result → final Persian reply | **4.6 s** |
| Text suite (math, code, tool loop, instruction following, 3 chat rounds) | **all passed** |
| Live reasoning streamed on every call | ✅ (visible in the Thinking panel from ~1.5 s) |
| `nvidia/nemotron-3.5-super-vl-120b-a12b` fallback (vision + deep thinking) | 3.9 – 7.4 s per reply, GPQA-Diamond 89.5 |
| `shell_run` with a detached background child | **1.4 s** (was 18.7 minutes) |

> All 33 models on the NVIDIA account were benchmarked live. The strongest on paper — Kimi K3.1 Pro (1M context, 3T-class multimodal, Terminal-Bench 4.0 65.7%) — never sent a token in 200 s; Step-5-Preview also timed out, GLM-5.3 Flash needs ~30 s before headers, Laguna XS 2.1 took 240 s for a small function that still failed (removed from the table; Super VL took its slot), Gemma 3 and Cosmos Reason 2 return 404, Ising Calibration is degraded. Ultra 550B was the fastest model that still thinks out loud.

---

## 🏗 Architecture at a glance

| Module | Responsibility |
| --- | --- |
| `main.rs` / `config.rs` | CLI (`serve`, `chat`), config merge, built-in endpoint |
| `db.rs` | rusqlite store: sessions, messages, missions, tool_calls, artifacts, notes (+FTS5), notifications, approvals |
| `bus.rs` | broadcast event bus with a replay ring for WebSocket reconnects |
| `llm.rs` | SSE client: `reasoning_content`, tool-call deltas, fallback chain, parameter adaptation, timeouts |
| `agent.rs` | the tool-calling loop: prompt, history, live events, approvals, repeat guard, trace, subagents |
| `approvals.rs` | approval broker (`approval.requested` / `approval.decided`) |
| `questions.rs` | question broker: pending questions, oneshot answers, timeout (`approval_timeout_s`, 60–900 s) |
| `server.rs` | router: `/api/*`, `/ws`, `/ui`, access-token middleware |
| `tools/` | `fs`, `shell`, `web`, `browser` (CDP), `vision`, `misc` (git, tests, memory, system), `opencode` (edit, glob, grep, todowrite, question, skill, subagent, batch, worktrees, session rename) |

Events emitted during one turn: `turn.started` → `phase.changed` → `reasoning` → `token` →
`task.updated` (also while a tool call is still forming) → `stream.reset` → `tool.started` →
`tool.finished` → `assistant.stored` → `mission.finished` → `turn.finished`.

New API surface in 1.0: `POST /api/questions/{id}/answer` · `GET /api/questions/pending` · `GET /api/sessions/{id}/todos` · `POST /api/tools/{name}/run` · `/api/health` (reports `"tools": 54` and `"version": "1.0.0"`).

The desktop UI is React 18 + TypeScript + Vite 6 inside a Tauri 2 shell, with the prebuilt bundle served straight from the core at `http://127.0.0.1:8760/ui/`.

---

## ⬇️ Download

| Package | Size | SHA-256 |
| --- | --- | --- |
| [`arc-core-windows-x64.exe`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-core-windows-x64.exe) — prebuilt native core for Windows x64 | 10.3 MB | `a5846f1c…067963c6` |
| [`arc-core-linux-x64`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-core-linux-x64) — prebuilt native core for Linux x86-64 (glibc ≥ 2.31) | 9.3 MB | `0315b860…bb5515a3` |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/install.ps1) — Windows one-command installer | 6 KB | `75388002…f95a0fd7` |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/install.sh) — Linux / macOS one-command installer | 13 KB | `cb305670…89e16c96` |
| [`arc-beta-0.11-source.tar.gz`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-beta-0.11-source.tar.gz) — full source + prebuilt UI (tar.gz) | 2.7 MB | `603b1bb2…5496bb36` |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-beta-0.11-source.zip) — full source + prebuilt UI (zip) | 2.8 MB | `11f28879…7994f65f` |
| [`arc_kernel-1.0.0-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc_kernel-1.0.0-py3-none-any.whl) — Python kernel wheel (fallback engine) | 349 KB | `6759de37…8a281ae6` |
| [`arc-builtin-key.py`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-builtin-key.py) — encrypted built-in endpoint for the Python fallback (fetched automatically) | 1 KB | `40417fd2…b4b07612` |

<details>
<summary>Full checksums</summary>

```text
603b1bb2801af210db7d7d4966f8dd740c6c66a149d0ffcff5f3c8ab5496bb36  arc-beta-0.11-source.tar.gz
11f2887998e0174a1bc1874d31419d29401e544abd705d2507f01f067994f65f  arc-beta-0.11-source.zip
40417fd20e10a03378e1c01d968dc2a26b5bac28f59b32093a9aa72ab4b07612  arc-builtin-key.py
0315b860bba97d28e0da5b65548c3a57bb6ba552f3f2dc263ca2cd38bb5515a3  arc-core-linux-x64
a5846f1cfe184423f16cfeb0451f84a6e63ab63a5883c6c09ce26d83067963c6  arc-core-windows-x64.exe
6759de37aa2a3e78bdaac5e35f2fe440b740f562ba7776641bdcdb888a281ae6  arc_kernel-1.0.0-py3-none-any.whl
75388002ef0efc225a01e9f55097db895cf1a77893e613618661ffbbf95a0fd7  install.ps1
cb3056705a9ce2daf4d0fb75937f3322e65373ed5e0c60521a5008f889e16c96  install.sh
```
</details>

---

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
curl -fsSL -o arc.tar.gz https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-beta-0.11-source.tar.gz
tar -xzf arc.tar.gz && cd arc-beta-0.11
bash scripts/install.sh
```

**Windows — one command**

```powershell
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
cd $HOME\arc; .\scripts\start-server.ps1
```

**macOS** — `xcode-select --install`, then the same `install.sh` one-liner (builds the core from source with Rust and fetches the encrypted built-in endpoint module, so it works out of the box; `brew install portaudio` for audio).

**From source, by hand**

```bash
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc && cd arc
bash scripts/build-core.sh         # → bin/arc-core
./scripts/start-server.sh          # → http://127.0.0.1:8760/ui/
```

Then open **http://127.0.0.1:8760/ui/** — the official build is ready to chat with the built-in NVIDIA NIM endpoint. Your own key is optional (`NVIDIA_API_KEY` in `.env`, or `arc secrets set nvidia` on Windows).

---

## 🖥 Platform support

| Capability | Windows 11 | Linux | macOS |
| --- | :---: | :---: | :---: |
| Native Rust core (`arc-core`) | ✅ prebuilt + source | ✅ prebuilt + source | ✅ source |
| Shell | PowerShell + cmd | bash (sh fallback) | bash (sh fallback) |
| Python kernel, missions, memory, scheduler | ✅ | ✅ | ✅ |
| Files, web, git, memory, browser automation (CDP) | ✅ | ✅ | ✅ |
| OpenCode toolset (edit, glob, grep, question, subagent, batch, worktrees) | ✅ | ✅ | ✅ |
| Clipboard | ✅ | ✅ `wl-clipboard` / `xclip` | ✅ `pbcopy` |
| Screen capture / vision | ✅ | ✅ `gnome-screenshot` / `scrot` / `grim` | ✅ `screencapture` |
| UI Automation (accessibility tree) | ✅ | — | — |
| Virtual cursor + real input injection | ✅ | — | — |
| Voice (STT / TTS) | ✅ | ✅* | ✅* |

\* needs the optional audio/vision packs installed by the installer. On Linux, screenshots and clipboard read/write need one of the helpers listed in the table — `install.sh` checks them for you.

---

## 🔐 Security & privacy

- **Approvals by default** — high-risk tools raise an approval card; the agent can never approve itself. Subagents run with approvals denied.
- **Read-only policy at runtime** — security settings are read-only for the agent; `approval_threshold`, sandbox roots, write/delete limits live in config and cannot be widened by a tool call.
- **No keys in the public source or config** — the official prebuilt cores and the kernel wheel embed an encrypted NVIDIA endpoint blob (generated at release build time, never committed) that is only ever sent to `https://integrate.api.nvidia.com`. Source builds read `NVIDIA_API_KEY` from env / DPAPI / `.env` or an optional relay.
- **Local by default** — sessions, messages, missions, tool calls, notes and artifacts live in a local SQLite database (`data/arc.db`); nothing is sent anywhere except the model endpoint you configure.
- **Honest logs** — tool arguments and results are recorded in the trace, keys never appear in logs, reports, the API or the UI.

---

## 📌 Notes

- Windows 11 and Ubuntu 24.04 are exercised end-to-end: live chat, file missions, bash / PowerShell shell approval flow, `system_info`, `process_list`, UI served by the Rust core, and the new OpenCode tools (live WebSocket turns for `question`, `skill`, `subagent`, worktrees, `session_rename`, `batch`, `edit`, `glob`, `grep`, `todowrite`). macOS compiles against the same POSIX branches but was not run in this release.
- Windows-only features (UI Automation tree, virtual cursor, SAPI voices) report themselves as unavailable on Linux / macOS instead of failing.
- The OpenCode-parity tools live in the native Rust core (the default engine); the Python fallback kernel keeps its existing toolset.
- 272 offline Python tests pass; `ruff check` is clean; the Rust core builds clean for Windows and Linux (and the Linux binary was smoke-tested under WSL Ubuntu 24.04 with `"tools": 54`).
- Proprietary — distributed for evaluation. The owner may relicense. See the project owner.

---

<div dir="rtl" align="right">

## 🇮🇷 A.R.C نسخه‌ی ۱.۰

**A.R.C (هسته‌ی استدلال خودمختار)** یک ایجنت محلی است که فقط چت نمی‌کند؛ **واقعاً روی کامپیوتر شما کار می‌کند** — حالا با هسته‌ی بومی Rust روی **ویندوز، لینوکس و مک**. نسخه‌ی **۱.۰.۰** اولین ریلیز پایدار است: هسته‌ی بومی Rust موتور پیش‌فرض است، مجموعه‌ی ابزارها با کل ابزارهای OpenCode به **۵۴ ابزار** رسیده، پنل Thinking هر قدم را زنده نشان می‌دهد و رابط کاربری حالا کارت سؤال تعاملی واقعی دارد.

### 🆕 تازه‌های نسخه‌ی ۱.۰ نسبت به بتا ۰.۱۱

- **۱۲ ابزار بومی جدید — کل ابزارهای OpenCode**: `edit`، `glob`، `grep`، `todowrite`، `question`، `skill`، `subagent`، `batch`، `worktree_create`، `worktree_list`، `worktree_remove`، `session_rename` ← **۴۲ به ۵۴ ابزار**.
- **کارت سؤال تعاملی** — ابزار `question` با گزینه، انتخاب چندتایی و متن آزاد از شما می‌پرسد؛ کارت در همان چت ظاهر می‌شود، نوبت منتظر جواب می‌ماند و جواب به مدل برمی‌گردد (`POST /api/questions/{id}/answer`، `GET /api/questions/pending`).
- **لیست کارهای زنده** — `todowrite` لیست کار هر سشن را نگه می‌دارد، از `GET /api/sessions/{id}/todos` خوانده می‌شود و با `todo.updated` به UI می‌رسد.
- **ساب‌ایجنت‌ها** — `subagent` یک سشن فرزند (`subagent: <description>`) تا یک سطح اجرا می‌کند با trace مستقل؛ تأییدهای فرزند خودکار رد می‌شوند و جواب نهایی فرزند به والد برمی‌گردد.
- **اجرای موازی** — `batch` تا ۸ ابزار مستقل را هم‌زمان اجرا می‌کند؛ ابزارهای نیازمند تأیید و خود `batch` پذیرفته نمی‌شوند.
- **ورک‌تری‌های گیت** — `worktree_create` / `worktree_list` / `worktree_remove` ورک‌تری‌ها را در `<workspace>/.arc/worktrees/<name>` روی برنچ `arc/<name>` مدیریت می‌کنند.
- **مهارت‌ها (Skills)** — `skill` فایل‌های `SKILL.md` را در `<workspace>/.arc/skills`، `<workspace>/.opencode/skills`، `~/.arc/skills` و `~/.config/opencode/skills` پیدا می‌کند؛ مهارت‌های موجود در پرامپت سیستم معرفی می‌شوند.
- **تغییر نام سشن** — `session_rename` عنوان را در SQLite عوض می‌کند و `session.renamed` را می‌فرستد.
- **نسخه‌ی ۱.۰.۰ در همه‌جا** — هسته، هسته‌ی پایتون، UI، نصب‌کننده‌ها و برندینگ؛ بنر و کارت اجتماعی با نشان `v1.0.0` تازه شدند.

### ✨ نکات برجسته

- ⚡ **هسته‌ی بومی Rust موتور پیش‌فرض است** — `arc-rs/` (axum + tokio + reqwest + rusqlite، حدود ۱۰٬۲۰۰ خط) همان API وب‌سوکت و همان فایل SQLite هسته‌ی پایتون را دارد، پس UI و همه‌ی گفتگوهای ذخیره‌شده بدون تغییر کار می‌کنند. ۵۴ ابزار، حلقه‌ی native tool-calling، استریم SSE با `reasoning_content`، پیش‌نمایش تصمیم ابزار، جایگزینی خودکار مدل و trace کامل ماموریت.
- 🧰 **هم‌ترازی کامل با ابزارهای OpenCode** — ویرایش دقیق `edit` (با `replace_all`)، `glob` (با glob + walkdir، به‌طور پیش‌فرض `.git` / `node_modules` / `target` / `__pycache__` / `.venv` را رد می‌کند)، `grep` (regex، حساسیت به حروف، فیلتر `include`، حالت literal)، `todowrite`، `question`، `skill`، `subagent`، `batch`، ورک‌تری‌های گیت و `session_rename` — همگی بومی Rust، بدون نیاز به Node.js.
- 🧠 **فکر کردن زنده، همه‌جا** — هسته از همان لحظه‌ی ارسال رویدادهای `agent.status` را می‌فرستد، پس از اولین ثانیه‌ی هر چت جدید پنل Thinking نشان می‌دهد عامل واقعاً چه کار می‌کند: اتصال به مدل، ارسال ۵۴ ابزار، انتظار اولین توکن (موج زنده، چیپ مدل، شمارنده‌ی زمان و مراحل پیشرفت)، اندیشیدن همراه با استریم reasoning، آماده‌سازی ابزار، اجرای ابزار، نوشتن پاسخ یا رفتن به مدل بعدی. استدلال توکن‌به‌توکن استریم می‌شود، تصمیم ابزار همان لحظه‌ی شکل‌گیری ظاهر می‌شود و جواب زیرش استریم می‌شود.
- 🚀 **اولترا ۵۵۰B اول، سوپر VL چشم** — بعد از سنجیدن هر ۳۳ مدل اکانت NVIDIA، `nvidia/nemotron-3-ultra-550b-a55b` مغز اصلی استدلال، کدنویسی و گام‌های سریع است (`reasoning_effort: "high"` و استریم زنده‌ی فکر) و `nvidia/nemotron-3.5-super-vl-120b-a12b` برای بینایی و استدلال عمیق اول می‌ماند. `qwen/qwen4-35b-a3b` و `nvidia/nemotron-3.5-lightning-30b-a3b` پشتیبان‌های بعدی هستند.
- 🩹 **`shell_run` دیگر نمی‌تواند نوبت را قفل کند** — وقتی یک دستور فرزند پس‌زمینه‌ای پشت لوله‌ها جا می‌گذارد، هسته لوله‌ها را با پنجره‌ی محدود ۱٫۲ ثانیه‌ای تخلیه می‌کند و در صورت timeout کل درخت پردازه را می‌کشد (`taskkill /PID <pid> /T /F` روی ویندوز). `cmd /c start …` قبلاً یک نوبت را ۱۹ دقیقه معلق کرده بود؛ حالا در ۱٫۴ ثانیه برمی‌گردد و نوبت تمام می‌شود.
- 🎨 **رابط کاربری v3 — «Liquid Obsidian»** — فونت وزیرمتن bundle شده (بدون CDN)، فارسی RTL + انگلیسی، پنل Thinking نفس‌کش، orb دوکمانه، نوار نور، فکر زنده‌ی درخشان، کرسر استریم، کارت سؤال تعاملی و پشتیبانی از `prefers-reduced-motion`.
- 🐧 **لینوکس شهروند درجه‌یک** — `shell_run` با `bash` (و در نبودش `sh`)، پردازه‌ها با `ps` / `kill`، باز کردن با `xdg-open`، کلیپ‌بورد با `wl-copy` / `xclip` / `xsel`، اسکرین‌شات با `gnome-screenshot` / `scrot` / `grim` / `import`، پیدا کردن Chrome / Chromium / Edge / Brave روی هر سیستم‌عامل، گزارش سیستم‌عامل و شل واقعی در پرامپت، و TLS با rustls (بدون نیاز به هدرهای OpenSSL). روی **Ubuntu 24.04** ساخته و تست شد.
- 🔐 **کمترین دسترسی** — ابزارهای پرخطر (`shell_run`، `shell_run_cmd`، `fs_delete`، `process_kill`، `workspace_set`، `clipboard_get`، `browser_eval`، `memory_forget`) کارت تأیید انسانی می‌دهند و عامل هرگز نمی‌تواند خودش تأیید کند؛ تأییدهای ساب‌ایجنت خودکار رد می‌شوند.
- 🔑 **بدون تنظیم کار می‌کند، کلید از دید خارج است** — هسته‌ی بومی از پیش ساخته‌شده و wheel رسمی یک endpoint داخلی NVIDIA NIM را به‌صورت رمزشده همراه دارند (هرگز در سورس عمومی، `config/arc.toml`، `.env`، UI یا لاگ‌ها نیست) که فقط به `integrate.api.nvidia.com` فرستاده می‌شود؛ نصب کن و چت کن، بدون وارد کردن کلید. بیلد از سورس کلید را از env / DPAPI / `.env` می‌خواند و رله‌ی اختیاری `relay/` (Cloudflare Worker، Docker یا نصب با یک دستور `scripts/install-relay.sh` روی هر سرور لینوکسی) کلید واقعی را سمت سرور با توکن قابل‌ابطال نگه می‌دارد.
- ⬇️ **نصب‌کننده‌ی حرفه‌ای** — بنر گرادیانی، پیشرفت قدم‌به‌قدم، دانلود نسخه‌ی رسمی از پیش ساخته‌شده‌ی هسته (و در صورت نیاز ساخت محلی با Rust)، بررسی ابزارهای میزبان لینوکس با راهنمای هر توزیع، سرویس اختیاری systemd با `--systemd` و اسکریپت‌های `build-core.sh` / `start-server.sh` / `stop-server.sh`.
- 🧩 **دو هسته، یک قرارداد** — هسته‌ی پایتون (`arc/`) به‌عنوان جایگزین کامل باقی می‌ماند (۵۶ ابزار، صدا، زمان‌بند پایدار، UI Automation ویندوز، نشانگر مجازی): `-Engine python` / `--engine python`.
- ✅ **کیفیت** — ۲۷۲ تست آفلاین پایتون پاس می‌شوند، `ruff check` تمیز است، هسته‌ی Rust برای ویندوز و لینوکس تمیز build می‌شود و کل مسیر زنده تست شد: چت، ماموریت فایل، جریان تأیید شل، مرورگر CDP، بینایی، کارت `question`، `skill`، `subagent`، `batch`، ورک‌تری و تغییر نام سشن.

### 🖼 تصاویر

<div align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/screenshots/v3-thinking.png" alt="فکر کردن زنده" width="860" />
  <br/>
  <sub><b>فکر کردن زنده</b> — استدلال همان‌جا استریم می‌شود، فاز فعال روشن می‌شود و جواب زیرش تایپ می‌شود.</sub>
</div>

<br/>

<div align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/screenshots/question-card.png" alt="کارت سؤال" width="860" />
  <br/>
  <sub><b>کارت سؤال تعاملی</b> — ابزار <code>question</code> با گزینه + متن آزاد می‌پرسد، نوبت منتظر می‌ماند و جواب به مدل برمی‌گردد.</sub>
</div>

<br/>

<div align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/screenshots/v3-home.png" alt="خانه‌ی A.R.C" width="860" />
  <br/>
  <sub><b>کابین خلبان</b> — رابط فارسی RTL، لیست زنده‌ی گفتگوها، تعداد ابزارها و مسیریابی مدل‌ها در یک نگاه.</sub>
</div>

<br/>

<div align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/screenshots/v3-trace.png" alt="trace ماموریت" width="860" />
  <br/>
  <sub><b>trace ماموریت</b> — هر فراخوانی ابزار با آرگومان واقعی، نتیجه و زمانش قابل بررسی می‌ماند.</sub>
</div>

<br/>

<div align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/screenshots/v3-models.png" alt="مدل‌ها و مسیریابی" width="860" />
  <br/>
  <sub><b>مدل‌ها و مسیریابی</b> — مسیریابی هر نقش با ترتیب جایگزینی یک‌کلیکی.</sub>
</div>

### 🧰 ۵۴ ابزار

| گروه | ابزارها |
| --- | --- |
| **فایل** (۱۰) | `fs_list` · `fs_read` · `fs_write` · `fs_mkdir` · `fs_move` · `fs_delete` · `fs_search` · `edit` · `glob` · `grep` |
| **کد** (۳) | `code_apply_patch` · `code_read_symbols` · `run_tests` |
| **شل و سیستم** (۸) | `shell_run` · `shell_run_cmd` · `process_list` · `process_kill` · `app_launch` · `system_info` · `workspace_set` · `notify` |
| **کلیپ‌بورد** (۲) | `clipboard_get` · `clipboard_set` |
| **وب** (۲) | `web_fetch` · `web_search` |
| **مرورگر — Edge/Chrome واقعی روی CDP** (۸) | `browser_open` · `browser_read` · `browser_click` · `browser_type` · `browser_screenshot` · `browser_eval` · `browser_wait` · `browser_close` |
| **بینایی** (۳) | `screen_capture` · `send_image` · `screen_describe` |
| **گیت و پروژه** (۶) | `git_status` · `git_diff` · `git_log` · `git_commit` · `git_branch` · `project_detect` |
| **حافظه** (۳) | `memory_remember` · `memory_recall` · `memory_forget` |
| **برنامه‌ریزی و تعامل** (۴) | `todowrite` · `question` · `skill` · `session_rename` |
| **اتوماسیون** (۲) | `subagent` · `batch` |
| **ورک‌تری** (۳) | `worktree_create` · `worktree_list` · `worktree_remove` |

ابزارهای پرخطر کارت تأیید انسانی می‌دهند و منتظر تصمیم انسان می‌مانند (با timeout). ابزارهای هم‌تراز OpenCode (`edit`، `glob`، `grep`، `todowrite`، `question`، `skill`، `subagent`، `batch`، `worktree_*`، `session_rename`) در هسته‌ی بومی Rust پیاده شده‌اند.

### 🧠 مدل‌ها و مسیریابی

| نقش | انتخاب اول | جایگزین‌ها |
| --- | --- | --- |
| `reasoning` | `nvidia/nemotron-3-ultra-550b-a55b` | Super VL 120B ← Qwen4 35B ← Lightning 30B |
| `coding` | `nvidia/nemotron-3-ultra-550b-a55b` | Super VL 120B ← Qwen4 35B ← Lightning 30B |
| `fast` | `nvidia/nemotron-3-ultra-550b-a55b` | Lightning 30B |
| `vision` | `nvidia/nemotron-3.5-super-vl-120b-a12b` | — |
| `embedding` | `nvidia/nemotron-3.5-embed-8b` | وکتورایزر محلی feature-hashing (وقتی degraded باشد) |

اندازه‌گیری زنده روی همین اکانت:

| سناریو | نتیجه |
| --- | --- |
| سلام فارسی، از اول تا آخر (استریم زنده‌ی فکر + جواب) | **۱٫۹ ثانیه** |
| سلام روی payload واقعی ۵۴ ابزاره | **۱٫۸۶ ثانیه** |
| فراخوانی ابزار (`system_info`) ← نتیجه ← جواب نهایی فارسی | **۴٫۶ ثانیه** |
| مجموعه‌ی متنی (ریاضی، کد، حلقه‌ی ابزار، پیروی از دستور، ۳ دور چت) | **همه پاس** |
| استریم زنده‌ی فکر در هر فراخوانی | ✅ (از حدود ۱٫۵ ثانیه در پنل Thinking) |
| جایگزین `nvidia/nemotron-3.5-super-vl-120b-a12b` (بینایی + تفکر عمیق) | ۳٫۹ تا ۷٫۴ ثانیه برای هر جواب، GPQA-Diamond 89.5 |
| `shell_run` با فرزند پس‌زمینه‌ی جدا | **۱٫۴ ثانیه** (قبلاً ۱۸٫۷ دقیقه) |

> هر ۳۳ مدل اکانت NVIDIA زنده سنجیده شدند. قوی‌ترین روی کاغذ — Kimi K3.1 Pro (کانتکست 1M، مولتی‌مودال 3T-class، Terminal-Bench 4.0 برابر 65.7٪) — در ۲۰۰ ثانیه حتی یک توکن نفرستاد؛ Step-5-Preview هم timeout خورد، GLM-5.3 Flash حدود ۳۰ ثانیه تا هدرها وقت می‌گیرد، Laguna XS 2.1 برای یک تابع کوچک ۲۴۰ ثانیه وقت گرفت و باز هم غلط بود (از جدول حذف شد و Super VL جایش را گرفت)، Gemma 3 و Cosmos Reason 2 خطای 404 می‌دهند و Ising Calibration افتاده است. Ultra 550B سریع‌ترین مدلی بود که هنوز با صدای بلند فکر می‌کند.

### 🏗 معماری در یک نگاه

| ماژول | مسئولیت |
| --- | --- |
| `main.rs` / `config.rs` | CLI (`serve`، `chat`)، ادغام کانفیگ، endpoint داخلی |
| `db.rs` | ذخیره‌ی rusqlite: سشن‌ها، پیام‌ها، ماموریت‌ها، tool_calls، artifactها، یادداشت‌ها (+FTS5)، اعلان‌ها، تأییدها |
| `bus.rs` | باس رویداد broadcast با حلقه‌ی replay برای اتصال دوباره‌ی WebSocket |
| `llm.rs` | کلاینت SSE: `reasoning_content`، دلتای tool-call، زنجیره‌ی جایگزینی، تطبیق پارامتر، timeout |
| `agent.rs` | حلقه‌ی tool-calling: پرامپت، تاریخچه، رویدادهای زنده، تأییدها، محافظ تکرار، trace، ساب‌ایجنت‌ها |
| `approvals.rs` | broker تأیید (`approval.requested` / `approval.decided`) |
| `questions.rs` | broker سؤال: سؤال‌های معلق، جواب oneshot، timeout (`approval_timeout_s`، ۶۰ تا ۹۰۰ ثانیه) |
| `server.rs` | روتر: `/api/*`، `/ws`، `/ui`، میدل‌ور توکن دسترسی |
| `tools/` | `fs`، `shell`، `web`، `browser` (CDP)، `vision`، `misc` (گیت، تست، حافظه، سیستم)، `opencode` (edit، glob، grep، todowrite، question، skill، subagent، batch، ورک‌تری، تغییر نام سشن) |

رویدادهای یک نوبت: `turn.started` ← `phase.changed` ← `reasoning` ← `token` ← `task.updated` (حتی وقتی tool-call هنوز در حال شکل‌گیری است) ← `stream.reset` ← `tool.started` ← `tool.finished` ← `assistant.stored` ← `mission.finished` ← `turn.finished`.

سطح API جدید در ۱.۰: `POST /api/questions/{id}/answer` · `GET /api/questions/pending` · `GET /api/sessions/{id}/todos` · `POST /api/tools/{name}/run` · `/api/health` (گزارش `"tools": 54` و `"version": "1.0.0"`).

رابط کاربری دسکتاپ React 18 + TypeScript + Vite 6 داخل پوسته‌ی Tauri 2 است و باندل آماده‌اش مستقیم از هسته روی `http://127.0.0.1:8760/ui/` سرو می‌شود.

### ⬇️ دانلود

| بسته | حجم | SHA-256 |
| --- | --- | --- |
| [`arc-core-windows-x64.exe`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-core-windows-x64.exe) — هسته‌ی بومی از پیش ساخته‌شده برای ویندوز x64 | 10.3 MB | `a5846f1c…067963c6` |
| [`arc-core-linux-x64`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-core-linux-x64) — هسته‌ی بومی از پیش ساخته‌شده برای لینوکس x86-64 (glibc ≥ 2.31) | 9.3 MB | `0315b860…bb5515a3` |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/install.ps1) — نصب‌کننده‌ی یک‌دستوری ویندوز | 6 KB | `75388002…f95a0fd7` |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/install.sh) — نصب‌کننده‌ی یک‌دستوری لینوکس / مک | 13 KB | `cb305670…89e16c96` |
| [`arc-beta-0.11-source.tar.gz`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-beta-0.11-source.tar.gz) — سورس کامل + UI آماده (tar.gz) | 2.7 MB | `603b1bb2…5496bb36` |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-beta-0.11-source.zip) — سورس کامل + UI آماده (zip) | 2.8 MB | `11f28879…7994f65f` |
| [`arc_kernel-1.0.0-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc_kernel-1.0.0-py3-none-any.whl) — wheel هسته‌ی پایتون (موتور جایگزین) | 349 KB | `6759de37…8a281ae6` |
| [`arc-builtin-key.py`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-builtin-key.py) — endpoint رمزشده‌ی داخلی برای هسته‌ی پایتون (نصب‌کننده خودکار می‌گیرد) | 1 KB | `40417fd2…b4b07612` |

<details>
<summary>چک‌سام کامل</summary>

```text
603b1bb2801af210db7d7d4966f8dd740c6c66a149d0ffcff5f3c8ab5496bb36  arc-beta-0.11-source.tar.gz
11f2887998e0174a1bc1874d31419d29401e544abd705d2507f01f067994f65f  arc-beta-0.11-source.zip
40417fd20e10a03378e1c01d968dc2a26b5bac28f59b32093a9aa72ab4b07612  arc-builtin-key.py
0315b860bba97d28e0da5b65548c3a57bb6ba552f3f2dc263ca2cd38bb5515a3  arc-core-linux-x64
a5846f1cfe184423f16cfeb0451f84a6e63ab63a5883c6c09ce26d83067963c6  arc-core-windows-x64.exe
6759de37aa2a3e78bdaac5e35f2fe440b740f562ba7776641bdcdb888a281ae6  arc_kernel-1.0.0-py3-none-any.whl
75388002ef0efc225a01e9f55097db895cf1a77893e613618661ffbbf95a0fd7  install.ps1
cb3056705a9ce2daf4d0fb75937f3322e65373ed5e0c60521a5008f889e16c96  install.sh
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
اجرا به‌عنوان سرویس: `bash scripts/install.sh --systemd` ← `systemctl --user status arc-server`.

**لینوکس — از آرشیو ریلیز**

```bash
curl -fsSL -o arc.tar.gz https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-beta-0.11-source.tar.gz
tar -xzf arc.tar.gz && cd arc-beta-0.11
bash scripts/install.sh
```

**ویندوز — با یک دستور**

```powershell
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
cd $HOME\arc; .\scripts\start-server.ps1
```

**مک** — `xcode-select --install`، سپس همان دستور یک‌خطی `install.sh` (هسته را از سورس با Rust می‌سازد و ماژول endpoint رمزشده‌ی داخلی را می‌گیرد تا بدون تنظیم کار کند؛ برای صدا `brew install portaudio`).

**از سورس، دستی**

```bash
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc && cd arc
bash scripts/build-core.sh         # ← bin/arc-core
./scripts/start-server.sh          # ← http://127.0.0.1:8760/ui/
```

سپس **http://127.0.0.1:8760/ui/** را باز کنید — نسخه‌ی رسمی همین حالا با endpoint داخلی NVIDIA NIM آماده‌ی چت است. کلید خودتان اختیاری است (`NVIDIA_API_KEY` در `.env` یا `arc secrets set nvidia` روی ویندوز).

### 🖥 پشتیبانی پلتفرم

| قابلیت | ویندوز ۱۱ | لینوکس | مک |
| --- | :---: | :---: | :---: |
| هسته‌ی بومی Rust (`arc-core`) | ✅ آماده + سورس | ✅ آماده + سورس | ✅ سورس |
| شل | PowerShell + cmd | bash (و sh) | bash (و sh) |
| هسته‌ی پایتون، ماموریت‌ها، حافظه، زمان‌بند | ✅ | ✅ | ✅ |
| فایل، وب، گیت، حافظه، مرورگر (CDP) | ✅ | ✅ | ✅ |
| ابزارهای OpenCode (edit، glob، grep، question، subagent، batch، ورک‌تری) | ✅ | ✅ | ✅ |
| کلیپ‌بورد | ✅ | ✅ `wl-clipboard` / `xclip` | ✅ `pbcopy` |
| اسکرین‌شات / بینایی | ✅ | ✅ `gnome-screenshot` / `scrot` / `grim` | ✅ `screencapture` |
| UI Automation (درخت دسترس‌پذیری) | ✅ | — | — |
| نشانگر مجازی + تزریق ورودی واقعی | ✅ | — | — |
| صدا (STT / TTS) | ✅ | ✅* | ✅* |

\* به بسته‌های اختیاری صدا/بینایی نیاز دارد که نصب‌کننده نصب می‌کند. روی لینوکس، اسکرین‌شات و کلیپ‌بورد به یکی از ابزارهای جدول نیاز دارد — `install.sh` خودش بررسی می‌کند.

### 🔐 امنیت و حریم خصوصی

- **تأیید به‌صورت پیش‌فرض** — ابزارهای پرخطر کارت تأیید می‌دهند؛ عامل هرگز نمی‌تواند خودش تأیید کند. ساب‌ایجنت‌ها با تأییدهای ردشده اجرا می‌شوند.
- **سیاست فقط‌خواندنی در زمان اجرا** — تنظیمات امنیتی برای عامل فقط‌خواندنی‌اند؛ `approval_threshold`، ریشه‌های sandbox و محدودیت نوشتن/حذف در کانفیگ هستند و با فراخوانی ابزار بزرگ‌تر نمی‌شوند.
- **هیچ کلیدی در سورس یا کانفیگ عمومی نیست** — هسته‌های از پیش ساخته‌شده و wheel رسمی یک blob رمزشده‌ی endpoint NVIDIA را داخل خود دارند (در زمان بیلد ریلیز ساخته می‌شود و هرگز commit نمی‌شود) که فقط به `https://integrate.api.nvidia.com` فرستاده می‌شود. بیلد از سورس کلید را از env / DPAPI / `.env` یا رله‌ی اختیاری می‌خواند.
- **محلی به‌صورت پیش‌فرض** — سشن‌ها، پیام‌ها، ماموریت‌ها، فراخوانی ابزارها، یادداشت‌ها و artifactها در دیتابیس محلی SQLite (`data/arc.db`) می‌مانند؛ چیزی جز به endpoint مدلی که خودتان تنظیم می‌کنید فرستاده نمی‌شود.
- **لاگ‌های صادق** — آرگومان و نتیجه‌ی ابزارها در trace ثبت می‌شود و کلیدها هرگز در لاگ‌ها، گزارش‌ها، API یا UI ظاهر نمی‌شوند.

### 📌 نکته‌ها

- ویندوز ۱۱ و Ubuntu 24.04 سرتاسری تست شدند: چت زنده، ماموریت فایل، جریان تأیید شل (bash و PowerShell)، `system_info`، `process_list`، UI روی هسته‌ی Rust و ابزارهای جدید OpenCode (نوبت‌های زنده‌ی WebSocket برای `question`، `skill`، `subagent`، ورک‌تری‌ها، `session_rename`، `batch`، `edit`، `glob`، `grep`، `todowrite`). مک با همان شاخه‌های POSIX کامپایل می‌شود ولی در این ریلیز اجرا نشد.
- قابلیت‌های مخصوص ویندوز (UI Automation، نشانگر مجازی، صدای SAPI) روی لینوکس/مک «در دسترس نیست» گزارش می‌شوند و کرش نمی‌کنند.
- ابزارهای هم‌تراز OpenCode در هسته‌ی بومی Rust (موتور پیش‌فرض) هستند؛ هسته‌ی پایتون به‌عنوان جایگزین همان مجموعه‌ی ابزارهای قبلی‌اش را دارد.
- ۲۷۲ تست آفلاین پایتون پاس می‌شوند؛ `ruff check` تمیز است؛ هسته‌ی Rust برای ویندوز و لینوکس تمیز build می‌شود (و باینری لینوکس روی WSL Ubuntu 24.04 با `"tools": 54` تست شد).
- اختصاصی (Proprietary) — برای ارزیابی منتشر شده است. مالک می‌تواند مجوز را تغییر دهد. با ما تماس بگیرید.

</div>
