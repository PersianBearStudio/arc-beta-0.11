<div align="center">
  <img src="docs/branding/banner.png" alt="A.R.C — Autonomous Reasoning Core" width="100%" />
</div>

<h1 align="center">A.R.C <sup><code>v1.0.0</code></sup></h1>

<p align="center">
  <b>Autonomous Reasoning Core</b> — a local-first AI agent that doesn't just chat.<br/>
  A native <b>Rust</b> core, <b>54</b> real tools, <b>live thinking</b>, and a bilingual Persian / English cockpit.
</p>

<p align="center">
  <a href="#english">🇬🇧 English</a> ·
  <a href="#farsi">🇮🇷 فارسی</a> ·
  <a href="https://github.com/PersianBearStudio/arc-beta-0.11/releases/tag/v1.0.0">⬇ Release</a> ·
  <a href="ARCHITECTURE.md">Architecture</a> ·
  <a href="PROJECT_STATUS.md">Status</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/core-Rust%20native-2ee6d6?style=flat-square&labelColor=0b1220&logo=rust&logoColor=white" />
  <img src="https://img.shields.io/badge/tools-55-7ee787?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/thinking-live%20stream-8b5cf6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/version-1.0.0-2ee6d6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/UI-Persian%20%7C%20English%20(RTL)-f0b429?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-2ee6d6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/tests-272%20passing-7ee787?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/license-proprietary-8b5cf6?style=flat-square&labelColor=0b1220" />
</p>

<div align="center">
  <img src="docs/screenshots/v3-home.png" alt="A.R.C — home" width="900" />
  <br/>
  <sub>The new cockpit: Vazirmatn typography, RTL-first, a native Rust engine chip, and a live thinking panel.</sub>
</div>

---

<a id="english"></a>

## 🇬🇧 English

### Why A.R.C

Most "AI agents" stop at the chat box. A.R.C is built to **operate the computer** — and to show you exactly how it thinks while it does.

| | |
| --- | --- |
| ⚡ **Native Rust core** | `arc-rs/` is the default runtime: axum + tokio + reqwest + rusqlite. Same HTTP/WebSocket API and the same SQLite file as the Python kernel, so the UI and every saved session just work. ~10,200 lines, 55 tools, native tool-calling loop. |
| 🧠 **Live work, not a wall of text** | Raw model reasoning is hidden by default; instead the Thinking panel shows what the agent is actually doing — each tool appears the moment it is called and the code or command it is writing streams live inside the step, character by character, with a line/char counter. The old reasoning stream is still one switch away (Settings → "Show reasoning"). |
| 🖱 **It operates the machine** | Files, bash (Linux/macOS) or PowerShell / cmd (Windows), processes, clipboard, web, a real Chrome/Edge/Chromium driven over CDP, screenshots, vision questions, git, tests, long-term memory. |
| 🎨 **A cockpit, not a text box** | React 18 + TypeScript + Vite 6 UI (Tauri 2 desktop shell): Persian-first RTL with Vazirmatn, English mirror, spotlight hero, living composer, interleaved thought/step timeline, verdict card, approval cards, model picker, workspace picker, command palette. |
| 🔐 **Least privilege** | Tools are risk-graded; high-risk actions (shell, delete, kill, clipboard read, JS eval…) pause for an explicit human approval that the agent can never grant itself. |
| 🌍 **Bilingual** | Persian and English are first-class — in the UI, in the agent's answers, and in this document. |
| 🧩 **Two cores, one contract** | The Python kernel (`arc/`) stays as a full fallback with 56 tools, voice (Whisper STT + neural TTS), durable scheduler, Windows UI Automation and the virtual cursor. `start-server.ps1 -Engine python` or `./scripts/start-server.sh --engine python` switches back. |

### What is new in this build

- **Smarter brain, natural Persian, and voices you choose** — `nvidia/nemotron-3-ultra-550b-a55b` now leads reasoning/coding/fast (it understands colloquial Persian and follows up in context: «چطوری» gets a real greeting, «به به آقا آرش چطوری شما؟» is taken in stride, and «خوبه ورگرنه؟» gets an actual verdict on the previous answer) while `nemotron-3.5-super-vl` stays on vision. The system prompt was rewritten for natural conversation and action bias: greetings/small talk/nicknames are answered like a human, vague-but-safe requests like «موس رو کنترل کن» or «یک چیزی بکش» get a sensible demo instead of an interrogation, and online requests (search, add to cart, open a video/song) are carried out as far as the computer allows. When NVIDIA's vision content-safety service answers 503, `screen_describe` and attached images fall back to Windows OCR text, so screenshots stay readable. Voice: 11 selectable voices — Persian Piper آرش/امیر/گیو/رضا/ادیب and tiny-ava پریسا/مانا, English Maya/Amy/Ryan/Lessac — each downloaded on demand into `data/models/piper/<id>/`, plus **bring your own Piper voice** (`.onnx` + `.onnx.json`) straight from the voice room (`POST /api/voice/import`, `DELETE /api/voice/voices/{id}`).
- **The agent loop now follows OpenCode — no more stalls on long or cut-off answers** — `arc-rs/src/agent.rs` and `llm.rs` were rebuilt around OpenCode's output-limit handling: a reply cut off by the output token limit is continued automatically (up to two continuations, then a clear `output-limit` error instead of an endless retry loop), truncated, incomplete or malformed tool calls are **rejected before execution** (the model gets its invalid input back with an excerpt and has to rewrite it), empty responses and `content_filter` refusals are handled explicitly, and the final step drops tool access so a turn always ends with an answer. Every call requests a model-fitted `max_tokens` (32 768 for Super VL / Qwen4 / Ultra, 16 384 for Lightning / Nano) instead of a fixed 4k, transient provider errors (408/409/425/429/5xx/529 and dropped streams) retry with exponential backoff and honour `Retry-After`, 400/422 responses halve `max_tokens` and retry, and the per-call timeout was raised to 900 s so one full 32k-token generation can finish. The repeat guard was fixed too — when a model keeps issuing the same call it stops the loop and makes one final tool-free pass so the turn ends with a real answer instead of a raw error. Live proof: a 73 KB Persian landing page was written in a single `fs_write` call (it used to truncate at 4k tokens and loop on `content is required`), and an impossible 15 000-line write ends in bounded time with `output-limit: the response was still truncated after two output token limit continuations`.
- **Voice chat — talk to A.R.C while it works** — on-device streaming speech recognition with [TinyASR](https://huggingface.co/TelegramMessenger/TinyASR) (Persian `fa` and English models download on demand into `data/models/tinyasr/`, nothing leaves the machine), automatic end-of-turn detection (the Persian model has no EOU head, so a 1 s silence plus commit closes the turn), fully local neural voices: **Arash** — a clean Persian male voice from [Piper](https://github.com/OHF-Voice/piper1-gpl) (`fa_IR-ganji-medium`, 63.5 MB, downloaded once into `data/models/piper/`), phonemized by the pure-Rust eSpeak NG port compiled into the core — and **Maya** in English from [tiny-ava](https://github.com/mallahyari/tiny-ava) v2 (8.2M parameters, 34.4 MB model — 46 MB together with the Persian ByT5 G2P and the English lexicon in `data/models/tiny-ava/`, Apache-2.0), synthesized on the CPU and cached under `data/cache/tts/`, live partial transcripts, sentence-by-sentence streaming TTS, barge-in (talk over A.R.C and it stops to listen), hands-free continuous conversation, push-to-talk on the composer mic, and a redesigned **voice room** drawer (animated orb stage with live 44-bar waveform and phase pill, live transcript, voice cards with one-tap previews and download progress, speed slider, speak test, live conversation bubbles, capability strip) plus a compact voice bar on the home screen. Long turns are never silent: a sparse narrator reads one short line every ~15 s — where A.R.C is and what it already finished — with a live work strip in the room and a switch to mute it. Chat replies stay quiet by default; every answer has a **read aloud** button, and the optional spoken-replies switch enables hands-free auto-read. Backed by `WS /ws/voice`, `POST /api/voice/transcribe`, `POST /api/voice/speak`, `POST /api/voice/prepare` and `GET /api/voice/status`.
- **You can watch it write code** — tool-call arguments are streamed to the UI as they arrive (`tool.delta`): while the model is still writing a file, the running step shows the actual code being typed live with a character/line counter, and the finished step keeps the written code in a collapsible block. Reasoning is shown again by default next to the live code with a cinematic glow, rotating border and scanline animation (with a switch to hide it), so "build me a website" shows both what the model is thinking and the HTML being typed.
- **Real mouse and keyboard control + the virtual pointer** — the native core now ships a `computer` tool: `windows` (list open windows with screen-pixel rects), `position`, `move`, `click`, `double_click`, `right_click`, `scroll`, `drag`, `type` and `key` (chords like `ctrl+s`, `alt+f4`), all through Win32 `SendInput` with DPI-aware physical pixels. `screen_capture` is DPI-aware too and stamps the virtual pointer into the screenshot. The **virtual pointer** (Settings → "Virtual pointer (computer use)") is an always-on-top, click-through layered window that glides to every target with a spring-damped teal chevron, follows `POST /api/cursor/point`, `/demo` and `/wiggle`, and leaves the user's real mouse untouched. The tool is Windows-only; other systems report a clear error.
- **Default brain is Ultra 550B, with Super VL for vision** — `nvidia/nemotron-3-ultra-550b-a55b` leads `reasoning`, `coding` and `fast` in `config/arc.toml` because it is markedly better at colloquial Persian, follow-ups and live reasoning, with `nvidia/nemotron-3.5-super-vl-120b-a12b` second everywhere and leading `vision` (plus `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` as the vision fallback). When the vision model is unavailable, screenshots are read through the local Windows OCR fallback.
- **Linux is a first-class citizen** — the native Rust core now builds and runs on Linux and macOS: `shell_run` uses `bash` (falling back to `sh`), process tools use `ps` / `kill`, `app_launch` uses `xdg-open` (or `open` on macOS), clipboard uses `wl-copy` / `xclip` / `xsel` (or `pbcopy`), screen capture uses `gnome-screenshot` / `scrot` / `grim` / ImageMagick (or `screencapture`), browser discovery finds Chrome / Chromium / Edge on every OS, the system prompt reports the real OS and shell, and TLS is now rustls — so building on Linux needs no OpenSSL headers. `cargo check --target x86_64-unknown-linux-gnu` is clean and the binary is exercised on Ubuntu 24.04.
- **Installers that feel like a product** — gradient banners, step-by-step progress, a prebuilt-core fallback when `cargo` is missing, Linux desktop-helper checks with per-distro hints, an optional `--systemd` user service, and POSIX scripts (`build-core.sh`, `start-server.sh`, `stop-server.sh`) that mirror the PowerShell ones.
- **Prebuilt cores in the release** — `arc-core-windows-x64.exe` and `arc-core-linux-x64` sit next to the source archives and the install scripts on the [release page](https://github.com/PersianBearStudio/arc-beta-0.11/releases/tag/v1.0.0).
- **The native Rust core** (`arc-rs/`, binary `arc-core.exe` on Windows, `arc-core` on Linux/macOS) — a complete replacement for the FastAPI runtime on the hot path:
  - OpenAI-compatible SSE streaming client with reasoning extraction, tool-call deltas, automatic model fallback, 400-parameter adaptation, OpenCode-style output-limit continuation and retry/backoff with `Retry-After`, and real timeouts (60 s headers · 50 s first token · 90 s idle · 900 s total).
  - Native tool-calling agent loop with system prompt, history, repeat guard, approval gate, artifacts and a full mission trace.
  - SQLite store that now **creates the complete schema on a fresh install** (22 tables + FTS5), so a brand-new clone works out of the box.
  - Turns run detached from the HTTP request: a client timeout no longer kills the turn, and stale missions are marked failed on restart.
  - Access-token auth for tunnelled traffic (`?token=` → `arc_token` cookie) so the UI works behind a public link.
- **Live thinking, everywhere** — the core sends `agent.status` events the moment anything changes, so the Thinking panel shows what the agent is doing *right now*: connecting to the model, sending the 55 tools, waiting for the first token (with a live wave, model chip, elapsed timer and progress pills), thinking as the reasoning streams, preparing a tool call, running a tool, writing the answer, or falling back to the next model — from the first moment of every new chat. Plus reasoning stream, tool-call previews (`task.updated` while the call is still being written), narration folding (`stream.reset`), live answer tokens, and the Thinking panel stays visible alongside the stream. After the turn the trace of the latest answer stays expanded in place.
- **UI v3 — "Liquid Obsidian"** — Vazirmatn variable font bundled (no CDN), breathing Thinking panel, double-arc orb, sheen sweep while waiting, glowing live thought, step progress sweep, phase pills, avatar halo, streaming caret, plus `prefers-reduced-motion` support for every animation.
- **Speed + accuracy routing** — `nvidia/nemotron-3-ultra-550b-a55b` (quality 98, live reasoning, fast replies) leads reasoning, coding and fast; `nvidia/nemotron-3.5-super-vl-120b-a12b` is second everywhere and leads vision; `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` is the vision fallback, followed by `qwen/qwen4-35b-a3b` and `nvidia/nemotron-3.5-lightning-30b-a3b`.
- **Shell can never freeze a turn** — `shell_run` drains stdout/stderr with a deadline and kills the whole process tree on timeout, so a detached background child (like `cmd /c start …`) cannot hold the pipes open forever. Measured: the same command froze a turn for **18.7 minutes** before; now it returns in **1.4 s** and the turn finishes.
- **Docs** — this bilingual README, a repaired `PROJECT_STATUS.md` / release notes (they had double-encoded Persian), and an architecture section for the Rust core.

### Measured on the real agent payload

55 tool schemas + system prompt, NVIDIA NIM, `reasoning_effort: "high"` (Ultra 550B rows are the text benchmark; the Super VL rows are the current default model):

| Scenario | Result |
| --- | --- |
| Persian greeting, end-to-end (live reasoning + answer streamed) | **1.9 s** |
| Tool call (`system_info`) → tool result → final Persian reply | **4.6 s** |
| Text suite (math, code, tool loop, instruction following, 3 chat rounds) | **all passed** |
| Live reasoning streamed on every call | ✅ (visible in the Thinking panel from ~1.5 s) |
| `nvidia/nemotron-3.5-super-vl-120b-a12b` fallback (vision + deep thinking) | 3.9 – 7.4 s per reply, GPQA-Diamond 89.5 |
| `shell_run` with a detached background child | **1.4 s** (was 18.7 minutes) |
| Default `nemotron-3.5-super-vl-120b-a12b` — Persian chat, end-to-end (live reasoning + answer streamed) | **3.4 s** |
| Default model — tool call (`system_info`) with valid arguments | **2.2 s** |
| One `fs_write` of a 73 KB Persian landing page (32 768-token budget) | **305.8 s**, file complete, turn finished |
| Impossible 15 000-line write | bounded: `output-limit` after 2 continuations, no loop |

> All 33 models on the NVIDIA account were benchmarked live. The strongest on paper — Kimi K3.1 Pro (1M context, 3T-class multimodal, Terminal-Bench 4.0 65.7%) — never sent a token in 200 s; Step-5-Preview also timed out, GLM-5.3 Flash needs ~30 s before headers, Laguna XS 2.1 took 240 s for a small function that still failed (removed from the table; Super VL took its slot), Gemma 3 and Cosmos Reason 2 return 404, Ising Calibration is degraded. Ultra 550B was the fastest model that still thinks out loud.

### Screenshots

<div align="center">
  <img src="docs/screenshots/v3-thinking.png" alt="Live thinking: reasoning streaming in place while the model decides" width="900" />
  <br/>
  <sub><b>Live thinking</b> — reasoning streams in place, the active phase lights up, the answer types out right below.</sub>
</div>

<br/>

<div align="center">
  <img src="docs/screenshots/v3-trace.png" alt="Completed mission with the expanded trace" width="900" />
  <br/>
  <sub><b>Trace</b> — every thought and every real tool call, interleaved in order, with the verdict and the answer.</sub>
</div>

<br/>

<div align="center">
  <img src="docs/screenshots/v3-models.png" alt="Model picker and routing" width="900" />
  <br/>
  <sub><b>Models</b> — routing per role (reasoning · coding · fast · vision) with one-click fallback ordering.</sub>
</div>

### Architecture

```mermaid
flowchart LR
    UI["React 18 UI / Tauri 2 shell<br/>Persian-first RTL + English"] -->|HTTP + WebSocket| SRV
    subgraph CORE["arc-core — native Rust (default)"]
        direction TB
        SRV["axum server<br/>/api · /ws · /ui"]
        AG["agent loop<br/>native tool calling"]
        LLM["LLM client<br/>SSE streaming + fallbacks"]
        TOOLS["55 tools<br/>fs · shell · web · browser · vision · git · memory · agents"]
        DB[("SQLite<br/>data/arc.db")]
        BUS["event bus<br/>reasoning · tokens · steps"]
    end
    AG --> LLM
    AG --> TOOLS
    AG --> BUS
    BUS --> SRV
    AG --> DB
    LLM -->|OpenAI-compatible| M["NVIDIA NIM · Ollama · any endpoint"]
    PY["Python kernel (fallback)<br/>voice · scheduler · UI Automation · virtual cursor"] -.->|same API · same DB| UI
```

| Rust module (`arc-rs/src/`) | Responsibility |
| --- | --- |
| `main.rs` | `serve --host --port`, `chat "…"`, `--version`; opens the store, marks stale missions failed, boots axum |
| `config.rs` | `config/arc.toml` + `config/arc.local.toml` + `.env`; routing, security policy, provider rows |
| `db.rs` | rusqlite store: sessions, messages, missions, tool_calls, artifacts, notes (+FTS5), notifications, approvals — full schema on open |
| `bus.rs` | broadcast event bus with a replay ring for WebSocket reconnects |
| `llm.rs` | SSE client: `reasoning_content`, tool-call deltas, fallback chain, parameter adaptation, output-limit continuation, retries with backoff, timeouts |
| `agent.rs` | the tool-calling loop: prompt, history, live events, approvals, repeat guard, trace |
| `approvals.rs` | approval broker (`approval.requested` / `approval.decided`) |
| `server.rs` | router: `/api/*`, `/ws`, `/ws/voice`, `/ui`, access-token middleware |
| `voice.rs` | TinyASR streaming speech recognition (`/ws/voice`, `/api/voice/transcribe`), tiny-ava neural TTS (`/api/voice/speak`, `/api/voice/prepare`) with cache, voice picker and download progress |
| `tiny_ava.rs` | pure-Rust port of the tiny-ava v2 pipeline: Persian ByT5 G2P, English lexicon/rule G2P, sentence splitting, ONNX synthesis (`ort`) at 24 kHz |
| `tools/` | `fs`, `shell`, `web`, `browser` (CDP), `vision`, `misc` (git, tests, memory, system) |

Events emitted during one turn: `turn.started` → `phase.changed` → `reasoning` → `token` →
`task.updated` (also while a tool call is still forming) → `stream.reset` → `tool.started` →
`tool.finished` → `assistant.stored` → `mission.finished` → `turn.finished`.

### Download & install

<p align="center">
  <a href="https://github.com/PersianBearStudio/arc-beta-0.11/releases/tag/v1.0.0"><b>⬇ Download A.R.C v1.0.0</b></a><br/>
  <sub><code>arc-beta-0.11-source.tar.gz</code> · <code>arc-beta-0.11-source.zip</code> · <code>arc-core-windows-x64.exe</code> · <code>arc-core-linux-x64</code> · <code>install.sh</code> · <code>install.ps1</code></sub>
</p>

#### 🐧 Linux — one command

```bash
curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.sh | bash
```

The installer prints a gradient banner and walks through every step: it clones A.R.C into `~/arc`, creates `.venv` and installs the Python dependencies, **builds the native Rust core** (`bin/arc-core`) — or downloads the prebuilt `arc-core-linux-x64` when `cargo` is missing — checks your desktop helpers, seeds `.env` and builds the UI when `npm` is present. Then it prints a ready card:

```bash
cd ~/arc
./scripts/start-server.sh          # native Rust core → http://127.0.0.1:8760/ui/
./scripts/start-server.sh --restart --port 8761 --engine python
./scripts/stop-server.sh           # stop the server on port 8760
```

**Linux prerequisites** — one line per distro:

| Distro | Packages |
| --- | --- |
| Debian / Ubuntu | `sudo apt install git curl python3 python3-venv build-essential` |
| Fedora | `sudo dnf install git curl python3 gcc` |
| Arch | `sudo pacman -S git curl python base-devel` |

Optional desktop helpers — the installer tells you exactly which ones are missing:

| Feature | Debian / Ubuntu | Fedora | Arch |
| --- | --- | --- | --- |
| Browser automation (Chrome/Chromium/Edge over CDP) | `sudo apt install chromium` | `sudo dnf install chromium` | `sudo pacman -S chromium` |
| Screenshots (X11 / Wayland / GNOME) | `sudo apt install scrot` or `grim` or `gnome-screenshot` | `sudo dnf install scrot grim gnome-screenshot` | `sudo pacman -S scrot grim gnome-screenshot` |
| Clipboard (Wayland / X11) | `sudo apt install wl-clipboard` or `xclip` | `sudo dnf install wl-clipboard xclip` | `sudo pacman -S wl-clipboard xclip` |
| Open links & files | `sudo apt install xdg-utils` | `sudo dnf install xdg-utils` | `sudo pacman -S xdg-utils` |

**Run it as a service** (optional, systemd user unit):

```bash
bash scripts/install.sh --systemd   # writes and enables ~/.config/systemd/user/arc-server.service
systemctl --user status arc-server
journalctl --user -u arc-server -f
```

**From the release archive instead of git:**

```bash
curl -fsSL -o arc.tar.gz https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-beta-0.11-source.tar.gz
tar -xzf arc.tar.gz && cd arc-beta-0.11
bash scripts/install.sh
```

**Build the native core by hand** (needs Rust from [rustup.rs](https://rustup.rs) and `gcc` or `clang`):

```bash
bash scripts/build-core.sh         # → bin/arc-core
./bin/arc-core serve --port 8760   # or just ./scripts/start-server.sh
```

> **What works on Linux:** the native Rust core is the default engine — all 55 tools with native `bash` (`shell_run`), `ps`-based process listing, `xdg-open`, Wayland/X11 clipboard (`wl-copy` / `xclip` / `xsel`), `gnome-screenshot` / `scrot` / `grim` / ImageMagick capture, Chrome/Chromium/Edge over CDP, the full web / vision / git / memory toolset, the HTTP + WebSocket API and the bilingual UI. Windows-only extras (UI Automation tree, virtual cursor, SAPI voices) report themselves as unavailable instead of failing. The Python kernel stays as a fallback (`--engine python`).

#### 🪟 Windows — one command

```powershell
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
```

```powershell
# …or from a clone
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc
cd arc
.\scripts\install.ps1            # venv + deps + .env + UI + native core (builds with cargo, or downloads the prebuilt core)
.\scripts\start-server.ps1       # the Rust core is preferred automatically
# open http://127.0.0.1:8760/ui/
```

`start-server.ps1 -Engine python` starts the Python kernel instead; `-Restart` replaces a running server; `-Port 8761` moves it.

#### 🍎 macOS

```bash
xcode-select --install    # Xcode command line tools (cc, git)
curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.sh | bash
cd ~/arc && ./scripts/start-server.sh
```

The macOS installer builds the native core from source and downloads the encrypted built-in endpoint module (`arc-builtin-key.py` → `arc/_builtin_key.py`); the core loads it at startup, so A.R.C works out of the box there too.

#### Desktop shell (optional)

```powershell
cd desktop
npm install
.\..\scripts\build-ui.ps1 -Shell       # Tauri 2 release binary (arc-desktop.exe)
.\..\scripts\build-ui.ps1 -Installer   # NSIS installer
```

The desktop shell launches `bin\arc-core.exe` (or the Python kernel if it is missing) and kills the kernel it spawned when the window closes.

### Configure your model

> **Official builds work out of the box.** The prebuilt native core (and the Python kernel wheel) downloaded by the installers carry a built-in, encrypted NVIDIA NIM endpoint — no key to enter. It never appears in this repository, `config/arc.toml`, `.env`, the UI or the logs, and it is only ever sent to `https://integrate.api.nvidia.com`. Source builds have no built-in endpoint and use the steps below.

A.R.C talks to any OpenAI-compatible endpoint. The default config targets NVIDIA NIM.

```bash
# Windows — store the key in OS secure storage (DPAPI)
.\.venv\Scripts\python.exe -m arc secrets set nvidia
# Linux / macOS
./.venv/bin/python -m arc secrets set nvidia
```

Or copy `.env.example` → `.env` and fill in `NVIDIA_API_KEY` (or `ARC_PROVIDER__BASE_URL` + `ARC_PROVIDER__MODEL` for another endpoint; a fully local Ollama on `http://127.0.0.1:11434/v1` works too).

Routing lives in two files:

| File | Role |
| --- | --- |
| `config/arc.toml` | shipped defaults: providers, models, roles, routing, security, loop budgets |
| `config/arc.local.toml` | your machine (git-ignored): `workspace_dir` + the `[routing]` written by the **Model Picker** in the UI |

The default routing in `config/arc.toml`:

```toml
[routing]
reasoning = ["nvidia/nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/qwen/qwen4-35b-a3b", "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b"]
coding    = ["nvidia/nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/qwen/qwen4-35b-a3b", "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b"]
fast      = ["nvidia/nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b"]
vision    = ["nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b"]
```

`reasoning_effort = "high"` on a model is what makes it stream its thinking live — with `"none"` the same model answers instantly but sends no `reasoning_content`, and the Thinking panel has nothing to show.

#### Optional: self-hosted relay — keep the real key on a server you control

Official builds already reach NVIDIA NIM through the built-in endpoint encrypted into the native core. If you would rather keep the real key off client machines entirely, A.R.C ships a tiny **relay** (`relay/`) that holds `NVIDIA_API_KEY` on a server you control and gives the app only a public, revocable client token:

```mermaid
flowchart LR
    APP["A.R.C app (any user)<br/>relay URL + public client token"] -->|"Bearer client token"| RELAY["A.R.C relay<br/>NVIDIA_API_KEY (secret)<br/>rate limits per IP + per day"]
    RELAY -->|"Bearer NVIDIA_API_KEY"| NIM["NVIDIA NIM"]
```

- Deploy it on **Cloudflare Workers** (free) or your own server with Docker — see [`relay/README.md`](relay/README.md) for the exact commands.
- No Cloudflare account? On any Linux server with a public IP, one command installs it as a service: `curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install-relay.sh | bash` (prints the relay URL and client token; add `relay/Caddyfile.example` for HTTPS).
- Point the app at it: `python scripts/configure_relay.py --url https://arc-relay.<you>.workers.dev --token <client-token>` and commit `config/arc.toml`. It adds an `arc` provider and appends it to `[routing]` as a fallback.
- Anyone who brings their own `NVIDIA_API_KEY` keeps talking to NVIDIA directly; everyone else automatically falls through to the relay (providers without a key are skipped).

### The 55 tools

| Group | Tools |
| --- | --- |
| **Files** (10) | `fs_list` · `fs_read` · `fs_write` · `fs_mkdir` · `fs_move` · `fs_delete` · `fs_search` · `edit` · `glob` · `grep` |
| **Code** (3) | `code_apply_patch` · `code_read_symbols` · `run_tests` |
| **Shell & system** (8) | `shell_run` · `shell_run_cmd` · `process_list` · `process_kill` · `app_launch` · `system_info` · `workspace_set` · `notify` |
| **Clipboard** (2) | `clipboard_get` · `clipboard_set` |
| **Web** (2) | `web_fetch` · `web_search` |
| **Browser — real Edge/Chrome over CDP** (8) | `browser_open` · `browser_read` · `browser_click` · `browser_type` · `browser_screenshot` · `browser_eval` · `browser_wait` · `browser_close` |
| **Vision** (3) | `screen_capture` · `send_image` · `screen_describe` |
| **Desktop control** (1) | `computer` — real mouse/keyboard, window list & focus, virtual pointer |
| **Git & projects** (6) | `git_status` · `git_diff` · `git_log` · `git_commit` · `git_branch` · `project_detect` |
| **Memory** (3) | `memory_remember` · `memory_recall` · `memory_forget` |
| **Planning & interaction** (4) | `todowrite` · `question` · `skill` · `session_rename` |
| **Automation** (2) | `subagent` · `batch` |
| **Worktrees** (3) | `worktree_create` · `worktree_list` · `worktree_remove` |

High-risk tools (`shell_run`, `shell_run_cmd`, `fs_delete`, `process_kill`, `workspace_set`, `clipboard_get`, `browser_eval`, `memory_forget`) raise an approval card and wait for a human decision (with a timeout).

The OpenCode-parity tools (`edit`, `glob`, `grep`, `todowrite`, `question`, `skill`, `subagent`, `batch`, `worktree_*`, `session_rename`) ship in the native Rust core. `question` opens an answer card in the UI (options plus free text) and waits for the reply; `subagent` runs a child session one level deep; `batch` runs up to eight independent tool calls in parallel.

### Platform support

| Capability | Windows 11 | Linux | macOS |
| --- | :---: | :---: | :---: |
| Native Rust core (`arc-core`) | ✅ prebuilt + source | ✅ prebuilt + source | ✅ source |
| Shell | PowerShell + cmd | bash (sh fallback) | bash (sh fallback) |
| Python kernel, missions, memory, scheduler | ✅ | ✅ | ✅ |
| Files, web, git, memory, browser automation (CDP) | ✅ | ✅ | ✅ |
| Clipboard | ✅ | ✅ `wl-clipboard` / `xclip` | ✅ `pbcopy` |
| Screen capture / vision | ✅ | ✅ `gnome-screenshot` / `scrot` / `grim` | ✅ `screencapture` |
| UI Automation (accessibility tree) | ✅ | — | — |
| Virtual cursor + real input injection | ✅ | — | — |
| Voice (STT / TTS) | ✅ | ✅* | ✅* |

\* needs the optional audio/vision packs installed by the installer. On Linux, screenshots and clipboard read/write need one of the helpers listed in the table — `install.sh` checks them for you.

### CLI at a glance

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
| `bin\arc-core.exe serve --port 8760` | Run the native Rust core directly (Windows) |
| `./bin/arc-core serve --port 8760` | Run the native Rust core directly (Linux / macOS) |
| `bin\arc-core.exe chat "…"` | One-shot turn on the Rust core (Windows) |
| `./bin/arc-core chat "…"` | One-shot turn on the Rust core (Linux / macOS) |

### Security

- The agent can never widen its own privileges. Risky actions are gated by policy and an approval card.
- Keys resolve from environment → OS secure storage (DPAPI on Windows) → `.env`. They never appear in source, logs or the UI; `.env`, `data/` and `config/arc.local.toml` are git-ignored.
- The local profile runs LOW/MEDIUM actions autonomously; **HIGH/CRITICAL actions always require a human**, and OS-damaging paths/commands stay blocked.
- Non-loopback traffic (a tunnel, a second machine) needs the access token: `?token=…` sets an `arc_token` cookie, or send `X-ARC-Token` / `Authorization: Bearer`.
- Want the UI on a public HTTPS link? `scripts\public-tunnel\` ships a Cloudflare Worker + Durable Object tunnel with a local connector: `start-public.ps1` prints `https://…workers.dev/ui/?token=…`, the access token stays enforced (HTTP and `/ws`), streaming and WebSockets pass through, and no port forwarding or admin rights are needed. See [scripts/public-tunnel/README.md](scripts/public-tunnel/README.md).

### Development

```bash
# Python kernel
python -m pytest -q            # 272 offline tests
ruff check arc tests           # lint
python -m arc doctor --probe   # capability report

# Rust core
cd arc-rs && cargo build --release     # or: .\scripts\build-core.ps1
cargo test                              # unit tests

# UI
cd desktop && npm install && npm run build    # or: .\scripts\build-ui.ps1
```

### Project layout

```
arc/                 Python kernel (FastAPI) — fallback runtime, voice, scheduler, UI Automation
arc-rs/              Native Rust core — the default agent runtime
  src/main.rs          serve / chat entry point
  src/agent.rs         tool-calling loop, live events, trace
  src/llm.rs           SSE client, reasoning + tool deltas, fallbacks
  src/server.rs        axum router (/api, /ws, /ws/voice, /ui) + auth
  src/voice.rs         TinyASR streaming STT + tiny-ava neural TTS + voice status
  src/tiny_ava.rs      tiny-ava v2 engine: ByT5 Persian G2P, English lexicon/rule G2P, ONNX synthesis
  src/tools/           fs, shell, web, browser (CDP), vision, misc
desktop/             React 18 + TypeScript + Vite UI and Tauri 2 shell
  src/components/      Thinking, Trace, Sidebar, WorkspacePicker, …
  src/views/           Home, Settings, …
  src/polish.css       the "Liquid Obsidian" theme + motion
config/              arc.toml (defaults) · arc.local.toml (per-machine, ignored)
relay/               key-hiding proxy for sharing your model key (Cloudflare Worker + Docker)
scripts/             install · build-core · build-ui · start-server · stop-server · configure_relay
docs/                branding, screenshots, release notes, specs
tests/               272 offline tests
```

### License

Proprietary — distributed for evaluation. The owner may relicense. See the project owner.

---

<div dir="rtl" align="right">

<a id="farsi"></a>

## 🇮🇷 فارسی

### A.R.C چیست؟

**A.R.C (هسته‌ی استدلال خودمختار)** یک ایجنت هوش مصنوعیِ محلی است که فقط چت نمی‌کند؛ **واقعاً روی کامپیوتر شما کار می‌کند** — و همان لحظه هم نشان می‌دهد چطور فکر می‌کند.

| | |
| --- | --- |
| ⚡ **هسته‌ی بومی Rust** | `arc-rs/` حالا موتور پیش‌فرض است: axum + tokio + reqwest + rusqlite. همان API و همان دیتابیس SQLite هسته‌ی پایتون را دارد، پس UI و همه‌ی گفتگوهای ذخیره‌شده بدون تغییر کار می‌کنند. حدود ۱۰٬۲۰۰ خط کد، ۵۵ ابزار، حلقه‌ی native tool-calling. |
| 🧠 **کارِ زنده، نه دیوار متن** | متن خام فکرکردن مدل به‌صورت پیش‌فرض پنهان است؛ به‌جایش پنل Thinking نشان می‌دهد ایجنت واقعاً چه می‌کند — هر ابزار همان لحظه‌ی صدا زده شدن ظاهر می‌شود و کد یا دستوری که دارد می‌نویسد کاراکتر‌به‌کاراکتر داخل همان step استریم می‌شود، با شمارنده‌ی خط و کاراکتر. استریم قدیمی reasoning با یک کلید در تنظیمات («نمایش متن فکرکردن») هنوز در دسترس است. |
| 🖱 **واقعاً کامپیوتر را می‌گرداند** | فایل، bash (لینوکس/مک) یا PowerShell و cmd (ویندوز)، پردازه‌ها، کلیپ‌بورد، وب، مرورگر واقعی Chrome/Edge/Chromium روی CDP، اسکرین‌شات، سؤال بینایی، گیت، تست و حافظه‌ی بلندمدت. |
| 🎨 **یک کابین خلبان، نه جعبه‌ی متن** | React 18 + TypeScript + Vite 6 (و پوسته‌ی Tauri 2): فارسی‌محور و RTL با فونت وزیرمتن، نسخه‌ی انگلیسی، هیروی نورپردازی‌شده، composer زنده، تایم‌لاین درهم‌تنیده‌ی فکر و ابزار، کارت verdict، کارت تأیید، انتخابگر مدل، انتخابگر پوشه‌ی کاری و پالت فرمان. |
| 🔐 **کمترین دسترسی** | ابزارها ریسک‌بندی شده‌اند؛ کارهای پرخطر (شل، حذف، کشتن پردازه، خواندن کلیپ‌بورد، اجرای JS و…) کارت تأیید انسانی می‌دهند و ایجنت هرگز نمی‌تواند خودش تأیید بگیرد. |
| 🌍 **دو زبانه** | فارسی و انگلیسی زبان‌های اول هستند — در UI، در جواب‌های ایجنت و در همین سند. |
| 🧩 **دو هسته، یک قرارداد** | هسته‌ی پایتون (`arc/`) به‌عنوان جایگزین کامل می‌ماند: ۵۶ ابزار، صدا (Whisper برای شنیدن و TTS عصبی برای گفتن)، زمان‌بند ماندگار، UI Automation ویندوز و نشانگر مجازی. با `start-server.ps1 -Engine python` یا `./scripts/start-server.sh --engine python` برمی‌گردید به پایتون. |

### در این نسخه چه چیزهایی تازه است؟

- **مغز باهوش‌تر، فارسی طبیعی‌تر، و صدایی که خودت انتخاب می‌کنی** — حالا `nvidia/nemotron-3-ultra-550b-a55b` در نقش‌های استدلال/کدنویسی/سریع اول است (فارسی محاوره‌ای و ادامه‌ی حرف را در بافت می‌فهمد: «چطوری» جواب واقعی می‌گیرد، «به به آقا آرش چطوری شما؟» را طبیعی جواب می‌دهد و «خوبه ورگرنه؟» نظر واقعی درباره‌ی جواب قبلی می‌گیرد) و `nemotron-3.5-super-vl` برای بینایی می‌ماند. پرامپت سیستم برای مکالمه‌ی طبیعی و عمل‌گرایی بازنویسی شد: سلام و احوال‌پرسی و شوخی و لقب مثل آدم جواب داده می‌شود، درخواست‌های کلیِ بی‌خطر مثل «موس رو کنترل کن» یا «یک چیزی بکش» یک دموی معقول اجرا می‌کنند نه بازجویی، و کارهای آنلاین (جستجو، افزودن به سبد، باز کردن ویدیو/آهنگ) تا جایی که کامپیوتر می‌تواند انجام می‌شوند. وقتی سرویس content safety بینایی NVIDIA خطای 503 می‌دهد، `screen_describe` و عکس‌های پیوست به OCR ویندوز برمی‌گردند تا اسکرین‌شات‌ها همچنان خوانده شوند. صدا: ۱۱ صدای قابل انتخاب — فارسی Piper آرش/امیر/گیو/رضا/ادیب و tiny-ava پریسا/مانا، انگلیسی Maya/Amy/Ryan/Lessac — هرکدام با اولین استفاده در `data/models/piper/<id>/` دانلود می‌شوند، به‌علاوه **صدای Piper خودت** (`.onnx` + `.onnx.json`) مستقیم از اتاق صدا (`POST /api/voice/import`، `DELETE /api/voice/voices/{id}`).
- **حلقه‌ی ایجنت حالا مثل OpenCode است — دیگر روی جواب‌های طولانی یا نیمه‌کاره گیر نمی‌کند** — `arc-rs/src/agent.rs` و `llm.rs` دور منطق output-limit اوپن‌کد بازنویسی شدند: جوابی که به سقف توکن خروجی می‌خورد به‌جای خطا خودکار ادامه پیدا می‌کند (حداکثر دو بار ادامه، بعد از آن خطای شفاف `output-limit` به‌جای حلقه‌ی بی‌پایان)، tool-callهای ناقص، بریده یا بدفرم **قبل از اجرا رد می‌شوند** (ورودی نامعتبر با یک بریده‌متن به مدل برمی‌گردد تا دوباره بنویسد)، جواب خالی و `content_filter` صریحاً مدیریت می‌شوند و در گام آخر ابزارها برداشته می‌شوند تا نوبت همیشه با یک جواب تمام شود. هر فراخوانی `max_tokens` متناسب با مدل می‌فرستد (۳۲٬۷۶۸ برای Super VL / Qwen4 / Ultra و ۱۶٬۳۸۴ برای Lightning / Nano) به‌جای ۴k ثابت؛ خطاهای موقت provider (408/409/425/429/5xx/529 و استریم قطع‌شده) با backoff نمایی و احترام به `Retry-After` دوباره تلاش می‌شوند، پاسخ‌های 400/422 مقدار `max_tokens` را نصف و دوباره تلاش می‌کنند و timeout هر فراخوانی به ۹۰۰ ثانیه رسید تا یک تولید کامل ۳۲k توکنی جا شود. محافظ تکرار هم درست شد و حالا واقعاً مدلی را که یک فراخوانی را تکرار می‌کند متوقف می‌کند و یک گام آخر بدون ابزار می‌زند تا نوبت با یک جواب واقعی تمام شود، نه با خطای خام. اثبات زنده: یک لندینگ پیج ۷۳ کیلوبایتی فارسی در یک فراخوانی `fs_write` نوشته شد (قبلاً در ۴k توکن بریده می‌شد و روی `content is required` حلقه می‌زد) و یک درخواست غیرممکن ۱۵٬۰۰۰ خطی در زمان محدود با خطای `output-limit: the response was still truncated after two output token limit continuations` تمام می‌شود.
- **ویس‌چت — در حین کار با A.R.C حرف بزنید** — تشخیص گفتار استریم روی خود دستگاه با [TinyASR](https://huggingface.co/TelegramMessenger/TinyASR) (مدل فارسی `fa` و انگلیسی در صورت نیاز در `data/models/tinyasr/` دانلود می‌شوند و هیچ صدایی از دستگاه بیرون نمی‌رود)، تشخیص خودکار پایان نوبت (مدل فارسی هد EOU ندارد، پس ۱ ثانیه سکوت + commit نوبت را می‌بندد)، صداهای عصبی کاملاً لوکال: **آرش** — صدای مرد فارسیِ تمیز از [Piper](https://github.com/OHF-Voice/piper1-gpl) (مدل `fa_IR-ganji-medium`، ۶۳٫۵ مگابایت، یک‌بار در `data/models/piper/` دانلود می‌شود) که فونم‌سازی‌اش با پورت خالص Rust از eSpeak NG داخل خود هسته انجام می‌شود — و **مایا** انگلیسی از [tiny-ava](https://github.com/mallahyari/tiny-ava) نسخه‌ی ۲ (۸٫۲ میلیون پارامتر، مدل ۳۴٫۴ مگابایتی — روی هم ۴۶ مگابایت با G2P فارسی ByT5 و واژه‌نامه‌ی انگلیسی در `data/models/tiny-ava/`، Apache-2.0)، سنتز روی CPU و کش در `data/cache/tts/`، متن زنده‌ی جزئی، پخش جمله‌به‌جمله‌ی TTS هم‌زمان با استریم جواب، قطع با حرف زدن (barge-in: روی حرف A.R.C حرف بزنید تا ساکت شود و گوش کند)، گفتگوی پیوسته‌ی دست‌آزاد، push-to-talk روی میکروفن کامپوزر و یک کشوی **اتاق صدا** با طراحی تازه (صحنه‌ی orb متحرک با موج ۴۴ ستونه‌ی زنده و برچسب فاز، متن زنده، کارت گوینده‌ها با پیش‌نمایش تک‌کلیکی و پیشرفت دانلود، اسلایدر سرعت، تست صدا، حباب‌های گفتگوی زنده و نوار قابلیت‌ها) به‌همراه یک نوار صدای جمع‌وجور روی صفحه‌ی اصلی. نوبت‌های طولانی هرگز ساکت نمی‌مانند: یک گوینده‌ی کم‌حرف حداکثر هر ۱۵ ثانیه یک جمله‌ی کوتاه می‌گوید — کجاست و چه کاری را تمام کرده — با نوار مراحل زنده در اتاق صدا و کلید خاموش‌کردن آن. جواب‌های چت به‌صورت پیش‌فرض خوانده نمی‌شوند؛ روی هر جواب دکمه‌ی **خواندن با صدا** هست و کلید اختیاری «خواندن خودکار جواب‌ها» حالت دست‌آزاد را روشن می‌کند. پشت صحنه: `WS /ws/voice`، `POST /api/voice/transcribe`، `POST /api/voice/speak`، `POST /api/voice/prepare` و `GET /api/voice/status`.
- **می‌بینی چطور کد می‌نویسد** — آرگومان‌های tool-call همان لحظه که می‌رسند به UI استریم می‌شوند (`tool.delta`): وقتی مدل هنوز دارد فایل را می‌نویسد، step در حال اجرا کد واقعی را زنده با شمارنده‌ی خط و کاراکتر نشان می‌دهد و بعد از تمام شدن هم کد نوشته‌شده در یک بلوک جمع‌شو می‌ماند. متن فکرکردن مدل حالا دوباره به‌صورت پیش‌فرض کنار کد زنده با انیمیشن سینمایی (نور چرخان، حاشیه‌ی گرادیانی و خط اسکن) نمایش داده می‌شود و با کلید «نمایش متن فکرکردن» می‌شود خاموشش کرد؛ پس «سایت بساز» یعنی دیدن هم‌زمان فکر مدل و HTML در حال نوشته‌شدن.
- **کنترل واقعی موس و کیبورد + نشانگر مجازی** — هسته‌ی بومی حالا ابزار `computer` دارد: `windows` (لیست پنجره‌های باز با مختصات پیکسلی)، `position`، `move`، `click`، `double_click`، `right_click`، `scroll`، `drag`، `type` و `key` (ترکیب‌هایی مثل `ctrl+s` و `alt+f4`)، همه با `SendInput` ویندوز و مختصات فیزیکی DPI-aware. اسکرین‌شات `screen_capture` هم DPI-aware شد و نشانگر مجازی را داخل عکس می‌کشد. **نشانگر مجازی** (تنظیمات ← «نشانگر مجازی (کار با دسکتاپ)») یک پنجره‌ی لایه‌ای همیشه‌رو، کلیک‌نفوذ و بدون فوکوس است که با یک فلش تیل‌رنگ فنری به سمت هر هدف می‌لغزد، دستورهای `POST /api/cursor/point`، `/demo` و `/wiggle` را دنبال می‌کند و موس واقعی کاربر را دست نمی‌زند. این ابزار فقط ویندوز است و روی بقیه‌ی سیستم‌ها خطای شفاف برمی‌گرداند.
- **مغز پیش‌فرض حالا Ultra 550B است و Super VL برای بینایی** — در `config/arc.toml` حالا `nvidia/nemotron-3-ultra-550b-a55b` در نقش‌های `reasoning`، `coding` و `fast` اول است چون فارسی محاوره‌ای، ادامه‌ی حرف و فکرکردن زنده را خیلی بهتر می‌فهمد؛ `nvidia/nemotron-3.5-super-vl-120b-a12b` همه‌جا دوم است و رهبر `vision` (با `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` به‌عنوان پشتیبان بینایی). وقتی مدل بینایی در دسترس نباشد، اسکرین‌شات‌ها با OCR لوکال ویندوز خوانده می‌شوند.
- **لینوکس حالا شهروند درجه‌یک است** — هسته‌ی بومی Rust روی لینوکس و مک هم build و اجرا می‌شود: `shell_run` از `bash` (و در نبودش `sh`) استفاده می‌کند، ابزارهای پردازه با `ps` / `kill`، باز کردن با `xdg-open` (یا `open` روی مک)، کلیپ‌بورد با `wl-copy` / `xclip` / `xsel` (یا `pbcopy`)، اسکرین‌شات با `gnome-screenshot` / `scrot` / `grim` / ImageMagick (یا `screencapture`)، پیدا کردن مرورگر Chrome / Chromium / Edge روی هر سیستم‌عامل، پرامپت سیستم سیستم‌عامل و شل واقعی را گزارش می‌کند و TLS حالا rustls است — پس برای build روی لینوکس به هدرهای OpenSSL نیازی نیست. `cargo check --target x86_64-unknown-linux-gnu` بدون خطاست و باینری روی Ubuntu 24.04 تست شده.
- **نصب‌کننده‌هایی که حس یک محصول را دارند** — بنر گرادیانی، پیشرفت قدم‌به‌قدم، دانلود هسته‌ی آماده وقتی `cargo` نباشد، بررسی ابزارهای میزبان لینوکس با راهنمای هر توزیع، سرویس اختیاری systemd با `--systemd` و اسکریپت‌های POSIX (`build-core.sh`، `start-server.sh`، `stop-server.sh`) که آینه‌ی نسخه‌های PowerShell هستند.
- **هسته‌های آماده در ریلیز** — `arc-core-windows-x64.exe` و `arc-core-linux-x64` کنار آرشیوهای سورس و اسکریپت‌های نصب در [صفحه‌ی ریلیز](https://github.com/PersianBearStudio/arc-beta-0.11/releases/tag/v1.0.0) قرار دارند.
- **هسته‌ی بومی Rust** (`arc-rs/`، خروجی `arc-core.exe` در ویندوز و `arc-core` در لینوکس/مک) — جایگزین کامل FastAPI در مسیر اصلی:
  - کلاینت استریم SSE سازگار با OpenAI با استخراج reasoning، دلتای tool-call، افت‌ادن خودکار به مدل بعدی، سازگارشدن با خطاهای ۴۰۰، ادامه‌ی خودکار پس از سقف توکن خروجی و retry/backoff با `Retry-After` (سبک OpenCode) و timeout واقعی (۶۰ ثانیه هدر · ۵۰ ثانیه اولین توکن · ۹۰ ثانیه سکوت · ۹۰۰ ثانیه کل).
  - حلقه‌ی native tool-calling با پرامپت سیستم، تاریخچه، محافظ تکرار، دروازه‌ی تأیید، artifact و trace کامل ماموریت.
  - انبار SQLite که حالا **روی نصب تازه هم کل اسکیما را می‌سازد** (۲۲ جدول + FTS5)، پس یک کلون تازه از همان اول کار می‌کند.
  - نوبت‌ها از درخواست HTTP جدا شدند: timeout کلاینت دیگر نوبت را نمی‌کشد و ماموریت‌های نیمه‌کاره در ری‌استارت «failed» علامت می‌خورند.
  - احراز هویت با توکن برای ترافیک تونل‌شده (`?token=` ← کوکی `arc_token`) تا UI از پشت لینک عمومی هم کار کند.
- **فکر کردن زنده، همه‌جا** — هسته از همان لحظه‌ی ارسال رویدادهای `agent.status` را می‌فرستد، پس پنل Thinking نشان می‌دهد عامل *همین حالا* چه کار می‌کند: اتصال به مدل، ارسال ۵۵ ابزار، انتظار اولین توکن (با موج زنده، چیپ مدل، شمارنده‌ی زمان و مراحل پیشرفت)، اندیشیدن همراه با استریم reasoning، آماده‌سازی ابزار، اجرای ابزار، نوشتن پاسخ یا رفتن به مدل بعدی — برای هر چت جدید از اولین لحظه. به‌علاوه استریم reasoning، پیش‌نمایش تصمیم ابزار (`task.updated` وقتی مدل هنوز دارد آرگومان‌ها را می‌نویسد)، جمع‌شدن جمله‌های میانی در جریان فکر (`stream.reset`)، استریم توکن‌های جواب، و ماندن پنل Thinking کنار متن استریم. بعد از پایان هم trace آخرین جواب باز و سر جایش می‌ماند.
- **رابط کاربری v3 — «Liquid Obsidian»** — فونت وزیرمتن bundle شد (بدون CDN)، پنل Thinking نفس می‌کشد، orb دوکمانه، نوار نور در حالت انتظار، فکر زنده‌ی درخشان، خط جاروب روی step در حال اجرا، قرص فازها، هاله‌ی آواتار، کرسر درخشان استریم، و پشتیبانی از `prefers-reduced-motion` برای همه‌ی انیمیشن‌ها.
- **مسیریابی سریع + دقیق** — `nvidia/nemotron-3-ultra-550b-a55b` (کیفیت ۹۸، استدلال زنده، جواب سریع) رهبر استدلال، کدنویسی و سریع است؛ `nvidia/nemotron-3.5-super-vl-120b-a12b` همه‌جا دوم و رهبر بینایی؛ `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` پشتیبان بینایی؛ و بعد `qwen/qwen4-35b-a3b` و `nvidia/nemotron-3.5-lightning-30b-a3b`.
- **شل دیگر هیچ نوبتی را قفل نمی‌کند** — `shell_run` خروجی را با مهلت می‌خواند و در timeout کل درخت پردازه را می‌کشد، پس فرزند پس‌زمینه‌ای مثل `cmd /c start …` نمی‌تواند لوله‌ها را باز نگه دارد و نوبت را بی‌نهایت معلق کند. اندازه‌گیری: همین دستور قبلاً یک نوبت را **۱۸٫۷ دقیقه** قفل کرده بود؛ حالا در **۱٫۴ ثانیه** برمی‌گردد و نوبت تمام می‌شود.
- **مستندات** — همین README دوزبانه، اصلاح کدگذاری `PROJECT_STATUS.md` و یادداشت انتشار (فارسی‌شان دوبار encode شده بود) و بخش معماری هسته‌ی Rust.

### اندازه‌گیری روی payload واقعی ایجنت

۵۵ ابزار + پرامپت سیستم، NVIDIA NIM، با `reasoning_effort: "high"` (ردیف‌های Ultra 550B بنچمارک متنی هستند؛ ردیف‌های Super VL مدل پیش‌فرض فعلی‌اند):

| سناریو | نتیجه |
| --- | --- |
| سلام فارسی، از اول تا آخر (استریم زنده‌ی فکر + جواب) | **۱٫۹ ثانیه** |
| صدا زدن ابزار (`system_info`) ← نتیجه‌ی ابزار ← جواب نهایی فارسی | **۴٫۶ ثانیه** |
| مجموعه‌ی متنی (ریاضی، کد، حلقه‌ی ابزار، پیروی از دستور، ۳ نوبت چت) | **همه قبول** |
| استریم زنده‌ی فکر در هر فراخوانی | ✅ (از حدود ثانیه‌ی ۱٫۵ در پنل Thinking) |
| پشتیبان `nvidia/nemotron-3.5-super-vl-120b-a12b` (بینایی + استدلال عمیق) | ۳٫۹ تا ۷٫۴ ثانیه هر جواب، GPQA-Diamond ۸۹٫۵ |
| `shell_run` با فرزند پس‌زمینه‌ی جداشده | **۱٫۴ ثانیه** (قبلاً ۱۸٫۷ دقیقه) |
| مدل پیش‌فرض `nemotron-3.5-super-vl-120b-a12b` — چت فارسی از اول تا آخر (استریم زنده‌ی فکر + جواب) | **۳٫۴ ثانیه** |
| مدل پیش‌فرض — صدا زدن ابزار (`system_info`) با آرگومان معتبر | **۲٫۲ ثانیه** |
| یک `fs_write` برای لندینگ پیج ۷۳ کیلوبایتی فارسی (بودجه‌ی ۳۲٬۷۶۸ توکن) | **۳۰۵٫۸ ثانیه**، فایل کامل، نوبت تمام |
| درخواست غیرممکن ۱۵٬۰۰۰ خطی | محدود: `output-limit` بعد از ۲ ادامه، بدون حلقه |

> هر ۳۳ مدل اکانت NVIDIA زنده سنجیده شدند. قوی‌ترین روی کاغذ — Kimi K3.1 Pro (کانتکست ۱M، چندوجهی ۳T-class، Terminal-Bench 4.0 برابر ۶۵٫۷٪) — در ۲۰۰ ثانیه حتی یک توکن هم نفرستاد؛ Step-5-Preview هم timeout خورد، GLM-5.3 Flash قبل از هدرها ~۳۰ ثانیه می‌خواهد، Laguna XS 2.1 برای یک تابع کوچک ۲۴۰ ثانیه گرفت و باز هم درست نبود (از جدول حذف شد و سوپر VL جایش را گرفت)، Gemma 3 و Cosmos Reason 2 خطای ۴۰۴ می‌دهند و Ising Calibration degraded است. Ultra 550B سریع‌ترین مدلی بود که هنوز بلند فکر می‌کند.

### تصاویر

<div align="center">
  <img src="docs/screenshots/v3-thinking.png" alt="فکر کردن زنده" width="900" />
  <br/>
  <sub><b>فکر کردن زنده</b> — استدلال در جای خودش استریم می‌شود، فاز فعال روشن می‌شود و جواب همان پایین تایپ می‌شود.</sub>
</div>

<br/>

<div align="center">
  <img src="docs/screenshots/v3-trace.png" alt="trace کامل ماموریت" width="900" />
  <br/>
  <sub><b>Trace</b> — هر فکر و هر ابزار واقعی به ترتیب، همراه با verdict و جواب نهایی.</sub>
</div>

<br/>

<div align="center">
  <img src="docs/screenshots/v3-models.png" alt="انتخابگر مدل و مسیریابی" width="900" />
  <br/>
  <sub><b>مدل‌ها</b> — مسیریابی برای هر نقش (استدلال · کدنویسی · سریع · بینایی) با ترتیب جایگزین یک‌کلیکی.</sub>
</div>

### معماری

```mermaid
flowchart LR
    UI["رابط React 18 / پوسته‌ی Tauri 2<br/>فارسی‌محور RTL + انگلیسی"] -->|HTTP + WebSocket| SRV
    subgraph CORE["arc-core — Rust بومی (پیش‌فرض)"]
        direction TB
        SRV["سرور axum<br/>/api · /ws · /ui"]
        AG["حلقه‌ی ایجنت<br/>native tool calling"]
        LLM["کلاینت LLM<br/>استریم SSE + جایگزین‌ها"]
        TOOLS["۵۵ ابزار<br/>فایل · شل · وب · مرورگر · بینایی · گیت · حافظه · عامل‌ها"]
        DB[("SQLite<br/>data/arc.db")]
        BUS["گذرگاه رویداد<br/>reasoning · tokens · steps"]
    end
    AG --> LLM
    AG --> TOOLS
    AG --> BUS
    BUS --> SRV
    AG --> DB
    LLM -->|سازگار با OpenAI| M["NVIDIA NIM · Ollama · هر endpoint"]
    PY["هسته‌ی پایتون (جایگزین)<br/>صدا · زمان‌بند · UI Automation · نشانگر مجازی"] -.->|همان API · همان دیتابیس| UI
```

| ماژول Rust (`arc-rs/src/`) | مسئولیت |
| --- | --- |
| `main.rs` | `serve --host --port`، `chat "…"`، `--version`؛ باز کردن دیتابیس، failed کردن ماموریت‌های نیمه‌کاره، بالا آوردن axum |
| `config.rs` | خواندن `config/arc.toml` + `config/arc.local.toml` + `.env`؛ مسیریابی، سیاست امنیتی، ردیف‌های provider |
| `db.rs` | انبار rusqlite: گفتگوها، پیام‌ها، ماموریت‌ها، tool_callها، artifactها، یادداشت‌ها (+FTS5)، اعلان‌ها، تأییدها — ساخت کامل اسکیما در open |
| `bus.rs` | گذرگاه رویداد broadcast با حلقه‌ی replay برای اتصال دوباره‌ی WebSocket |
| `llm.rs` | کلاینت SSE: `reasoning_content`، دلتای tool-call، زنجیره‌ی جایگزین، سازگاری پارامترها، ادامه پس از سقف خروجی، تلاش دوباره با backoff، timeoutها |
| `agent.rs` | حلقه‌ی tool-calling: پرامپت، تاریخچه، رویدادهای زنده، تأییدها، محافظ تکرار، trace |
| `approvals.rs` | کارگزار تأیید (`approval.requested` / `approval.decided`) |
| `server.rs` | روتر: `/api/*`، `/ws`، `/ws/voice`، `/ui`، میان‌افزار توکن دسترسی |
| `voice.rs` | تشخیص گفتار استریم TinyASR (`/ws/voice`، `/api/voice/transcribe`)، TTS عصبی tiny-ava (`/api/voice/speak`، `/api/voice/prepare`) با کش، انتخاب گوینده و پیشرفت دانلود |
| `tiny_ava.rs` | پورت کامل Rust خط لوله‌ی tiny-ava v2: G2P فارسی ByT5، واژه‌نامه/قواعد انگلیسی، تقسیم جمله و سنتز ONNX (`ort`) با نرخ ۲۴ کیلوهرتز |
| `tools/` | `fs`، `shell`، `web`، `browser` (CDP)، `vision`، `misc` (گیت، تست، حافظه، سیستم) |

رویدادهای یک نوبت: `turn.started` ← `phase.changed` ← `reasoning` ← `token` ←
`task.updated` (حتی وقتی ابزار هنوز در حال شکل‌گرفتن است) ← `stream.reset` ← `tool.started` ←
`tool.finished` ← `assistant.stored` ← `mission.finished` ← `turn.finished`.

### دانلود و نصب

<p align="center">
  <a href="https://github.com/PersianBearStudio/arc-beta-0.11/releases/tag/v1.0.0"><b>⬇ دانلود A.R.C نسخه‌ی ۱.۰</b></a><br/>
  <sub><code>arc-beta-0.11-source.tar.gz</code> · <code>arc-beta-0.11-source.zip</code> · <code>arc-core-windows-x64.exe</code> · <code>arc-core-linux-x64</code> · <code>install.sh</code> · <code>install.ps1</code></sub>
</p>

#### 🐧 لینوکس — با یک دستور

```bash
curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.sh | bash
```

نصب‌کننده با بنر گرادیانی شروع می‌کند و همه‌ی مراحل را قدم‌به‌قدم انجام می‌دهد: مخزن را در `~/arc` کلون می‌کند، `.venv` می‌سازد و وابستگی‌های پایتون را نصب می‌کند، **هسته‌ی بومی Rust را می‌سازد** (`bin/arc-core`) — یا اگر `cargo` نصب نباشد نسخه‌ی آماده‌ی `arc-core-linux-x64` را دانلود می‌کند — ابزارهای میزبان لینوکس را بررسی می‌کند، `.env` را می‌سازد و اگر `npm` باشد رابط کاربری را build می‌کند. در پایان کارت «آماده» را نشان می‌دهد:

```bash
cd ~/arc
./scripts/start-server.sh          # هسته‌ی بومی Rust → http://127.0.0.1:8760/ui/
./scripts/start-server.sh --restart --port 8761 --engine python
./scripts/stop-server.sh           # توقف سرور روی پورت 8760
```

**پیش‌نیازهای لینوکس** — یک خط برای هر توزیع:

| توزیع | بسته‌ها |
| --- | --- |
| Debian / Ubuntu | `sudo apt install git curl python3 python3-venv build-essential` |
| Fedora | `sudo dnf install git curl python3 gcc` |
| Arch | `sudo pacman -S git curl python base-devel` |

ابزارهای اختیاری میزبان — نصب‌کننده دقیقاً می‌گوید کدام‌ها را ندارید:

| قابلیت | Debian / Ubuntu | Fedora | Arch |
| --- | --- | --- | --- |
| اتوماسیون مرورگر (Chrome/Chromium/Edge روی CDP) | `sudo apt install chromium` | `sudo dnf install chromium` | `sudo pacman -S chromium` |
| اسکرین‌شات (X11 / Wayland / GNOME) | `sudo apt install scrot` یا `grim` یا `gnome-screenshot` | `sudo dnf install scrot grim gnome-screenshot` | `sudo pacman -S scrot grim gnome-screenshot` |
| کلیپ‌بورد (Wayland / X11) | `sudo apt install wl-clipboard` یا `xclip` | `sudo dnf install wl-clipboard xclip` | `sudo pacman -S wl-clipboard xclip` |
| باز کردن لینک و فایل | `sudo apt install xdg-utils` | `sudo dnf install xdg-utils` | `sudo pacman -S xdg-utils` |

**اجرا به‌عنوان سرویس** (اختیاری، با systemd user unit):

```bash
bash scripts/install.sh --systemd   # فایل ~/.config/systemd/user/arc-server.service را می‌سازد و فعال می‌کند
systemctl --user status arc-server
journalctl --user -u arc-server -f
```

**نصب از آرشیو ریلیز به‌جای گیت:**

```bash
curl -fsSL -o arc.tar.gz https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.0.0/arc-beta-0.11-source.tar.gz
tar -xzf arc.tar.gz && cd arc-beta-0.11
bash scripts/install.sh
```

**ساخت دستی هسته‌ی بومی** (نیازمند Rust از [rustup.rs](https://rustup.rs) و `gcc` یا `clang`):

```bash
bash scripts/build-core.sh         # → bin/arc-core
./bin/arc-core serve --port 8760   # یا فقط ./scripts/start-server.sh
```

> **روی لینوکس چه چیزهایی کار می‌کند:** هسته‌ی بومی Rust موتور پیش‌فرض است — هر ۵۵ ابزار با `bash` بومی (`shell_run`)، فهرست پردازه‌ها با `ps`، باز کردن با `xdg-open`، کلیپ‌بورد Wayland/X11 (`wl-copy` / `xclip` / `xsel`)، اسکرین‌شات با `gnome-screenshot` / `scrot` / `grim` / ImageMagick، مرورگر Chrome/Chromium/Edge روی CDP، کل ابزارهای وب / بینایی / گیت / حافظه، API وب‌سوکت و رابط کاربری دوزبانه. قابلیت‌های مخصوص ویندوز (درخت UI Automation، نشانگر مجازی، صدای SAPI) خودشان را «در دسترس نیست» اعلام می‌کنند و کرش نمی‌کنند. هسته‌ی پایتون هم به‌عنوان جایگزین باقی می‌ماند (`--engine python`).

#### 🪟 ویندوز — با یک دستور

```powershell
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
```

```powershell
# یا از یک کلون
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc
cd arc
.\scripts\install.ps1            # venv + وابستگی‌ها + .env + UI + هسته‌ی بومی (با cargo می‌سازد یا نسخه‌ی آماده را دانلود می‌کند)
.\scripts\start-server.ps1       # هسته‌ی Rust خودکار ترجیح داده می‌شود
# سپس http://127.0.0.1:8760/ui/ را باز کنید
```

`start-server.ps1 -Engine python` هسته‌ی پایتون را اجرا می‌کند؛ `-Restart` سرور در حال اجرا را جایگزین می‌کند و `-Port 8761` پورت را عوض می‌کند.

#### 🍎 مک

```bash
xcode-select --install    # ابزارهای خط فرمان Xcode (cc، git)
curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.sh | bash
cd ~/arc && ./scripts/start-server.sh
```

نصب‌کننده‌ی مک هسته را از سورس می‌سازد و ماژول endpoint داخلی رمزشده را دانلود می‌کند (`arc-builtin-key.py` → `arc/_builtin_key.py`)؛ هسته آن را در استارتاپ می‌خواند، پس روی مک هم A.R.C بدون تنظیم کار می‌کند.

#### پوسته‌ی دسکتاپ (اختیاری)

```powershell
cd desktop
npm install
.\..\scripts\build-ui.ps1 -Shell       # خروجی Tauri 2 (arc-desktop.exe)
.\..\scripts\build-ui.ps1 -Installer   # نصب‌کننده‌ی NSIS
```

پوسته‌ی دسکتاپ `bin\arc-core.exe` را اجرا می‌کند (و اگر نبود، هسته‌ی پایتون را) و هسته‌ای را که خودش ساخته با بسته‌شدن پنجره می‌بندد.

### پیکربندی مدل

> **نسخه‌ی رسمی بدون تنظیم کار می‌کند.** هسته‌ی بومی از پیش ساخته‌شده (و wheel هسته‌ی پایتون) که نصب‌کننده‌ها دانلود می‌کنند یک endpoint داخلی NVIDIA NIM رمزشده را همراه دارند — نیازی به وارد کردن کلید نیست. این کلید هرگز در این ریپو، `config/arc.toml`، `.env`، UI یا لاگ‌ها ظاهر نمی‌شود و فقط به `https://integrate.api.nvidia.com` فرستاده می‌شود. بیلد از سورس endpoint داخلی ندارد و از راه‌های زیر استفاده می‌کند.

A.R.C با هر endpoint سازگار با OpenAI حرف می‌زند. پیکربندی پیش‌فرض روی NVIDIA NIM است.

```bash
# ویندوز — ذخیره‌ی کلید در حافظه‌ی امن سیستم (DPAPI)
.\.venv\Scripts\python.exe -m arc secrets set nvidia
# لینوکس / مک
./.venv/bin/python -m arc secrets set nvidia
```

یا `.env.example` را به `.env` کپی کنید و `NVIDIA_API_KEY` را پر کنید (یا برای endpoint دیگر `ARC_PROVIDER__BASE_URL` و `ARC_PROVIDER__MODEL` را؛ Ollama محلی روی `http://127.0.0.1:11434/v1` هم کار می‌کند).

مسیریابی در دو فایل است:

| فایل | نقش |
| --- | --- |
| `config/arc.toml` | پیش‌فرض‌های همراه پروژه: providerها، مدل‌ها، نقش‌ها، مسیریابی، امنیت، بودجه‌ی حلقه |
| `config/arc.local.toml` | مخصوص دستگاه شما (git-ignored): `workspace_dir` و `[routing]` که **Model Picker** در UI می‌نویسد |

مسیریابی پیش‌فرض در `config/arc.toml`:

```toml
[routing]
reasoning = ["nvidia/nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/qwen/qwen4-35b-a3b", "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b"]
coding    = ["nvidia/nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/qwen/qwen4-35b-a3b", "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b"]
fast      = ["nvidia/nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b"]
vision    = ["nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b"]
```

`reasoning_effort = "high"` روی یک مدل همان چیزی است که باعث می‌شود فکر کردنش را زنده استریم کند؛ با `"none"` همان مدل فوری جواب می‌دهد ولی `reasoning_content` نمی‌فرستد و پنل Thinking چیزی برای نشان دادن ندارد.

#### اختیاری: رله‌ی self-hosted — نگه‌داشتن کلید واقعی روی سرور خودتان

نسخه‌ی رسمی همین حالا از طریق endpoint داخلیِ رمزشده در هسته‌ی بومی به NVIDIA NIM وصل می‌شود. اگر می‌خواهید کلید واقعی اصلاً روی دستگاه کاربران نباشد، A.R.C یک **رله**ی کوچک (`relay/`) دارد که `NVIDIA_API_KEY` را روی سرور تحت کنترل شما نگه می‌دارد و به اپ فقط یک توکن عمومی و قابل‌ابطال می‌دهد:

- روی **Cloudflare Workers** (رایگان) یا سرور خودتان با Docker بالا بیاورید — دستورهای دقیق در [`relay/README.md`](relay/README.md).
- حساب Cloudflare نداری؟ روی هر سرور لینوکسی با IP عمومی، یک دستور آن را به‌صورت سرویس نصب می‌کند: `curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install-relay.sh | bash` (آدرس رله و توکن کلاینت را چاپ می‌کند؛ برای HTTPS از `relay/Caddyfile.example` استفاده کن).
- اپ را به آن وصل کنید: `python scripts/configure_relay.py --url https://arc-relay.<you>.workers.dev --token <client-token>` و `config/arc.toml` را commit کنید. این اسکریپت یک provider با شناسه‌ی `arc` اضافه می‌کند و آن را به‌عنوان fallback در `[routing]` می‌گذارد.
- هر کس کلید `NVIDIA_API_KEY` خودش را داشته باشد مستقیم با NVIDIA حرف می‌زند؛ بقیه خودکار به رله می‌روند (provider بدون کلید رد می‌شود).

### ۵۵ ابزار

| گروه | ابزارها |
| --- | --- |
| **فایل** (۱۰) | `fs_list` · `fs_read` · `fs_write` · `fs_mkdir` · `fs_move` · `fs_delete` · `fs_search` · `edit` · `glob` · `grep` |
| **کد** (۳) | `code_apply_patch` · `code_read_symbols` · `run_tests` |
| **شل و سیستم** (۸) | `shell_run` · `shell_run_cmd` · `process_list` · `process_kill` · `app_launch` · `system_info` · `workspace_set` · `notify` |
| **کلیپ‌بورد** (۲) | `clipboard_get` · `clipboard_set` |
| **وب** (۲) | `web_fetch` · `web_search` |
| **مرورگر — Edge/Chrome واقعی روی CDP** (۸) | `browser_open` · `browser_read` · `browser_click` · `browser_type` · `browser_screenshot` · `browser_eval` · `browser_wait` · `browser_close` |
| **بینایی** (۳) | `screen_capture` · `send_image` · `screen_describe` |
| **کنترل دسکتاپ** (۱) | `computer` — موس/کیبورد واقعی، لیست و فوکوس پنجره‌ها، نشانگر مجازی |
| **گیت و پروژه** (۶) | `git_status` · `git_diff` · `git_log` · `git_commit` · `git_branch` · `project_detect` |
| **حافظه** (۳) | `memory_remember` · `memory_recall` · `memory_forget` |
| **برنامه‌ریزی و تعامل** (۴) | `todowrite` · `question` · `skill` · `session_rename` |
| **اتوماسیون** (۲) | `subagent` · `batch` |
| **ورک‌تری** (۳) | `worktree_create` · `worktree_list` · `worktree_remove` |

ابزارهای پرخطر (`shell_run`، `shell_run_cmd`، `fs_delete`، `process_kill`، `workspace_set`، `clipboard_get`، `browser_eval`، `memory_forget`) کارت تأیید می‌دهند و منتظر تصمیم انسان می‌مانند (با timeout).

ابزارهای هم‌تراز OpenCode (`edit`، `glob`، `grep`، `todowrite`، `question`، `skill`، `subagent`، `batch`، `worktree_*`، `session_rename`) در هسته‌ی بومی Rust پیاده شده‌اند. `question` کارت پاسخ را در UI باز می‌کند (گزینه + متن آزاد) و منتظر جواب می‌ماند؛ `subagent` یک سشن فرزند تا یک سطح اجرا می‌کند؛ `batch` تا هشت ابزار مستقل را هم‌زمان اجرا می‌کند.

### پشتیبانی پلتفرم

| قابلیت | ویندوز ۱۱ | لینوکس | مک |
| --- | :---: | :---: | :---: |
| هسته‌ی بومی Rust (`arc-core`) | ✅ آماده + سورس | ✅ آماده + سورس | ✅ سورس |
| شل | PowerShell + cmd | bash (جایگزین sh) | bash (جایگزین sh) |
| هسته‌ی پایتون، ماموریت‌ها، حافظه، زمان‌بند | ✅ | ✅ | ✅ |
| فایل، وب، گیت، حافظه، مرورگر (CDP) | ✅ | ✅ | ✅ |
| کلیپ‌بورد | ✅ | ✅ `wl-clipboard` / `xclip` | ✅ `pbcopy` |
| اسکرین‌شات / بینایی | ✅ | ✅ `gnome-screenshot` / `scrot` / `grim` | ✅ `screencapture` |
| UI Automation (درخت دسترس‌پذیری) | ✅ | — | — |
| نشانگر مجازی + ورودی واقعی | ✅ | — | — |
| صدا (STT / TTS) | ✅ | ✅* | ✅* |

\* نیازمند بسته‌های اختیاری صوت/بینایی که نصب‌کننده نصب می‌کند. در لینوکس، اسکرین‌شات و کلیپ‌بورد به یکی از ابزارهای جدول بالا نیاز دارند — `install.sh` خودش آن‌ها را بررسی می‌کند.

### CLI در یک نگاه

| فرمان | کار |
| --- | --- |
| `arc serve` | اجرای سرور API + UI |
| `arc chat "…"` | یک نوبت در ترمینال |
| `arc chat` | REPL تعاملی |
| `arc doctor --probe` | گزارش صادقانه از چیزهایی که روی این دستگاه کار می‌کنند |
| `arc tools` | فهرست ابزارها |
| `arc memory` | مشاهده و ویرایش حافظه‌ی بلندمدت |
| `arc secrets set <name>` | ذخیره‌ی کلید در حافظه‌ی امن سیستم |
| `arc mission` | مشاهده / ادامه / لغو ماموریت‌ها |
| `bin\arc-core.exe serve --port 8760` | اجرای مستقیم هسته‌ی بومی Rust (ویندوز) |
| `./bin/arc-core serve --port 8760` | اجرای مستقیم هسته‌ی بومی Rust (لینوکس / مک) |
| `bin\arc-core.exe chat "…"` | یک نوبت روی هسته‌ی Rust (ویندوز) |
| `./bin/arc-core chat "…"` | یک نوبت روی هسته‌ی Rust (لینوکس / مک) |

### امنیت

- ایجنت هرگز نمی‌تواند دسترسی خودش را بیشتر کند. کارهای پرخطر با سیاست و کارت تأیید مهار می‌شوند.
- کلیدها از محیط ← حافظه‌ی امن سیستم (DPAPI در ویندوز) ← `.env` خوانده می‌شوند و هرگز در سورس، لاگ یا UI ظاهر نمی‌شوند؛ `.env`، `data/` و `config/arc.local.toml` در gitignore هستند.
- پروفایل محلی کارهای LOW/MEDIUM را خودکار انجام می‌دهد؛ **کارهای HIGH/CRITICAL همیشه انسان را می‌خواهند** و مسیرها/دستورهای آسیب‌زن به سیستم مسدود می‌مانند.
- ترافیک غیرحلقه‌ای (تونل یا دستگاه دوم) توکن دسترسی می‌خواهد: `?token=…` کوکی `arc_token` می‌سازد، یا هدر `X-ARC-Token` / `Authorization: Bearer` بفرستید.
- UI را روی لینک عمومی HTTPS می‌خواهی؟ پوشه‌ی `scripts\public-tunnel\` یک تونل Cloudflare Worker + Durable Object با کانکتور محلی دارد: `start-public.ps1` لینک `https://…workers.dev/ui/?token=…` را چاپ می‌کند، توکن دسترسی همچنان برای HTTP و `/ws` اجباری است، استریم و WebSocket از تونل رد می‌شوند و نه port forwarding لازم است نه دسترسی ادمین. راهنما: [scripts/public-tunnel/README.md](scripts/public-tunnel/README.md).

### توسعه

```bash
# هسته‌ی پایتون
python -m pytest -q            # ۲۷۱ تست آفلاین
ruff check arc tests           # لینت
python -m arc doctor --probe   # گزارش قابلیت‌ها

# هسته‌ی Rust
cd arc-rs && cargo build --release     # یا: .\scripts\build-core.ps1
cargo test                              # تست‌های واحد

# رابط کاربری
cd desktop && npm install && npm run build    # یا: .\scripts\build-ui.ps1
```

### ساختار پروژه

```
arc/                 هسته‌ی پایتون (FastAPI) — جایگزین، صدا، زمان‌بند، UI Automation
arc-rs/              هسته‌ی بومی Rust — موتور پیش‌فرض ایجنت
  src/main.rs          نقطه‌ی ورود serve / chat
  src/agent.rs         حلقه‌ی tool-calling، رویدادهای زنده، trace
  src/llm.rs           کلاینت SSE، reasoning و دلتای ابزار، جایگزین‌ها
  src/server.rs        روتر axum (/api، /ws، /ws/voice، /ui) + احراز هویت
  src/voice.rs         STT استریم TinyASR + TTS عصبی tiny-ava + وضعیت صدا
  src/tiny_ava.rs      موتور tiny-ava v2: G2P فارسی ByT5، واژه‌نامه/قواعد انگلیسی، سنتز ONNX
  src/tools/           fs، shell، web، browser (CDP)، vision، misc
desktop/             رابط React 18 + TypeScript + Vite و پوسته‌ی Tauri 2
  src/components/      Thinking، Trace، Sidebar، WorkspacePicker، …
  src/views/           Home، Settings، …
  src/polish.css       تم «Liquid Obsidian» و انیمیشن‌ها
config/              arc.toml (پیش‌فرض) · arc.local.toml (مخصوص دستگاه، ignored)
relay/               پراکسی مخفی‌کننده‌ی کلید مدل برای اشتراک‌گذاری (Cloudflare Worker + Docker)
scripts/             install · build-core · build-ui · start-server · stop-server · configure_relay
docs/                برندینگ، اسکرین‌شات‌ها، یادداشت انتشار، مشخصات
tests/               ۲۷۲ تست آفلاین
```

### مجوز

اختصاصی (Proprietary) — این نسخه برای ارزیابی منتشر شده است. مالک می‌تواند مجوز را تغییر دهد. با مالک پروژه تماس بگیرید.

</div>
