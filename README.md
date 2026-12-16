# A.R.C — Autonomous Reasoning Core

A local-first, self-hosted autonomous AI agent for Windows 11.

A.R.C is not a chat wrapper. It is an agent kernel that **observes** the machine,
**understands** a goal, **plans** a mission, **executes** it with real tools,
**verifies** its own results, and **learns** from what worked.

```
observe → understand → plan → execute → verify → learn
    ↑                                              │
    └──────────────── replan if needed ────────────┘
```

> What is verified today, and what is not: [`PROJECT_STATUS.md`](PROJECT_STATUS.md).
> System design: [`ARCHITECTURE.md`](ARCHITECTURE.md).

---

## At a glance

| | |
| --- | --- |
| **Kernel** | Python 3.11+, async, crash-resilient missions with pause/resume |
| **Tools** | 56 real capabilities, risk-graded, schema-validated, audited |
| **Proactive** | Durable scheduler (interval/daily/once/folder-watch) + notifications |
| **Cursor** | A second click-through pointer drives apps via accessibility — your mouse stays free |
| **Perception** | DPI-aware screen capture, Windows UI Automation, OCR, pixel diff |
| **Memory** | SQLite + FTS5 + vector recall with fusion and decay |
| **Models** | Any OpenAI-compatible endpoint, role routing, automatic failover |
| Voice | Whisper (local) speech in, neural Persian/English speech out, wake word |
| **UI** | One conversation, Muse-style: type or talk, attach files, preview output |
| **Tests** | 261 real tests (offline) + 10 live wire tests |

---

## Quick start

```powershell
# 1. one-time setup: venv, dependencies, .env, icons, UI build
.\scripts\bootstrap.ps1

# 2. what actually works on THIS machine (no marketing)
.\.venv\Scripts\python.exe -m arc doctor --probe

# 3. point A.R.C at a model
notepad .env        # ARC_PROVIDER__BASE_URL / __API_KEY / __MODEL

# 4. talk to it
.\scripts\run-cli.ps1 "list the 10 largest files in my Downloads folder"

# 5. or start the API + web UI
.\scripts\start-server.ps1          # runs detached, waits for health, survives the shell
.\scripts\stop-server.ps1           # stops it
```

`start-server.ps1` launches the kernel as its own process, so closing a terminal (or
any tool that spawned it) does not take the agent down. Logs go to
`data\logs\server.out.log`, and the UI shows a clear banner and reconnects on its own
if the kernel ever goes away.

## Talk to it

Press the microphone, speak, press it again. A.R.C transcribes locally with
Whisper, thinks with Nemotron, and answers out loud.

```powershell
.\scripts\run-server.ps1 -Open
# 1. allow microphone access when Windows asks
# 2. press the mic, say «سلام، حالت چطور است؟», press it again
```

The default screen is deliberately one thing: a conversation. There are no panels,
no dashboards and no settings in the way — approvals appear inline, and settings is a
small sheet behind the gear.

Speech quality is honest about its sources:

* **Recognition** runs locally (`faster-whisper`), so your voice does not leave the
  machine. Persian and English both work; the first run downloads the model once.
* **Persian speech out** uses Microsoft's neural voices (cloud). There is no free
  offline Persian voice on Windows, and an English voice mispronouncing Persian is
  worse than silence, so the engine refuses rather than fakes it.
* **English speech out** prefers the same neural voice and falls back to offline SAPI.

```powershell
.\.venv\Scripts\python.exe -m arc voice status   # what is installed
.\.venv\Scripts\python.exe -m arc voice warmup   # preload the speech model
```

Any endpoint that speaks the OpenAI wire format works: Ollama, LM Studio, llama.cpp,
vLLM, OpenRouter, Together, Groq, DeepSeek, Mistral, or OpenAI itself. Swapping
providers is a config change, never a code change.

---

## Design commitments

**Real or absent.** Every capability performs a genuine action or reports itself
unavailable with the exact fix. There are no decorative buttons and no canned
responses. `arc doctor` is the ground truth.

**Structural over pixel.** Windows UI Automation is preferred over coordinates.
When a click has to fall back to raw coordinates, the result says so.

**Least privilege, human in the loop.** Reads and reversible writes run
autonomously; deletion, shell execution, process termination and anything
CRITICAL require your explicit approval. With no approval channel connected, the
answer is *no*. The agent has no API to widen its own permissions.

**No vendor lock-in.** Models are data. Providers are pluggable. The kernel never
depends on a specific service.

**Honest failure.** Budgets are enforced, loops are bounded, and a failed
verification produces "here is what went wrong", never a fabricated "done".

---

## Layout

| Path | What lives there |
| --- | --- |
| `arc/core/` | the six-phase kernel loop, planner, executor, verifier |
| `arc/tools/` | tool framework + 56 tools (fs, shell, session shell, web, browser, vision, cursor, computer, dev, coding, memory, schedule) |
| `arc/memory/` | SQLite store, embeddings, hybrid recall |
| `arc/llm/` | OpenAI-compatible transport, routing, JSON repair |
| `arc/security/` | policy, approvals, redaction |
| `arc/vision/` | capture, UI Automation, OCR, diff |
| `arc/voice/` | VAD, wake word, TTS, STT, conversation loop |
| `arc/learning/` | strategy reuse, error clustering |
| `arc/server/` | FastAPI routes + WebSocket |
| `desktop/` | Tauri 2 shell + React/TypeScript control surface |
| `tests/` | 135 tests |
| `config/arc.toml` | committed defaults (providers, routing, policy, budgets) |
| `scripts/` | bootstrap, run-server, run-cli, build-ui, make_icons |

---

## The desktop shell

The UI is a real Vite build served at `/ui/` by `arc serve`, and also packaged as a
Tauri app. It opens on the simple surface; the advanced panels live behind `⋯`.

```powershell
cd desktop
npm install
npm run dev          # UI in a browser at http://127.0.0.1:1420
npm run tauri:dev    # native window (needs MSVC C++ build tools)
```

Building the native `.exe` requires **Visual Studio Build Tools 2022** with the
*Desktop development with C++* workload — Rust links through `link.exe`. Without it,
`npm run dev` and `arc serve` still give you the complete product. See
`PROJECT_STATUS.md` §5.1.

---

## Safety model

| Risk | Examples | Behaviour |
| --- | --- | --- |
| `low` | list, read, inspect, capture | runs freely |
| `medium` | create file, move, launch app, fetch URL | runs freely (reversible) |
| `high` | delete, shell, kill process, overwrite file | **asks you** |
| `critical` | credentials, security settings, money | **always asks**, cannot be disabled |

Paths are confined to sandbox roots — including reads. A deny-list blocks
`C:\Windows`, `C:\Program Files`, destructive shell patterns and more. Every tool
call lands in the audit trail with its arguments, risk, duration and outcome.

---

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

| File | Coverage |
| --- | --- |
| `test_memory.py` | schema, FTS triggers, dedupe, decay, recall fusion, threads |
| `test_tools.py` | validation, policy, approvals, real execution, audit |
| `test_kernel.py` | full loop, persistence, failures, cancel, resume, learning |
| `test_vision.py` | real capture, UIA tree, element resolve, diff |
| `test_browser.py` | real Chromium: open/read/click/type |
| `test_voice.py` | VAD state machine, wake word, SAPI speech |
| `test_server.py` | HTTP routes, approvals over API, WebSocket |
| `test_learning.py` | similarity, strategy reuse, lessons, suggestions |
| `test_doctor.py` | honest capability reporting |

The only thing substituted in tests is the remote model. Everything else — the
kernel, planner, executor, registry, policy, SQLite, learning — runs for real.

---

## License

Proprietary. See the project owner.