# A.R.C — Architecture

> Autonomous Reasoning Core. A local-first autonomous agent kernel for Windows 11, Linux and macOS.

This document is the contract between the subsystems. Code follows this document; where
reality differs, `PROJECT_STATUS.md` records the gap.

---

## 1. Principles

1. **Local-first.** The kernel runs on the user's machine. No mandatory cloud dependency.
   A remote model is a pluggable *resource*, never a structural requirement.
2. **No vendor lock-in.** Models are addressed through OpenAI-compatible transports.
   Providers are data, not code paths. Swapping a model is a config change.
3. **Real or absent.** Every capability either performs a genuine action or reports
   itself unavailable. There are no decorative buttons and no canned responses.
4. **Observation before action.** The agent reads actual state (filesystem, process
   table, UI Automation tree, screen) instead of assuming it.
5. **Least privilege, human in the loop.** Tools are risk-graded. Irreversible or
   sensitive actions require explicit approval and cannot be self-granted.
6. **Crash-resilient missions.** Mission and task state is durable. Interrupted work
   resumes rather than restarting.
7. **Structural over pixel.** Windows UI Automation is preferred over raw mouse
   coordinates; coordinates are a last resort with recorded justification.

---

## 2. Process topology

```
┌──────────────────────────────────────────────────────────────────┐
│  Tauri 2 desktop shell (WebView2)                                │
│  React + TypeScript + Vite  ──  the control surface              │
└───────────────┬──────────────────────────────────────────────────┘
                │  HTTP (commands, config, history)
                │  WebSocket (live event stream, token stream)
┌───────────────▼──────────────────────────────────────────────────┐
│  arc.server  —  FastAPI + uvicorn                                │
│    routes/  projects, memory, models, missions, settings,        │
│             security, reports, tools, health                     │
│    ws.py    EventBus → WebSocket fan-out                         │
└───────────────┬──────────────────────────────────────────────────┘
                │  in-process calls
┌───────────────▼──────────────────────────────────────────────────┐
│  arc.core — the kernel                                            │
│    Kernel      orchestrates the six-phase loop                    │
│    Understand  intent + goal extraction (LLM)                     │
│    Planner     goal → task graph (LLM, JSON-schema constrained)    │
│    Executor    task → tool invocation, retries, recovery           │
│    Verifier    result → success/failure judgement + evidence       │
│    Mission     durable state machine, pause/resume/replan          │
└──┬──────────┬──────────┬──────────┬──────────┬───────────────────┘
   │          │          │          │          │
   ▼          ▼          ▼          ▼          ▼
 arc.llm   arc.tools  arc.memory arc.vision arc.voice
 ModelMgr  Registry   Store      Screen+UIA STT/TTS/VAD
```

Everything is `async` at the boundary. Blocking Win32 work runs on a dedicated worker
thread pool (`arc.runtime.blocking`) so the event loop is never stalled.

### The native Rust core (`arc-rs/`) — the default runtime

The server can run entirely on a native Rust runtime, `arc-core.exe` (crate `arc-core`
in `arc-rs/`). It speaks the same HTTP + WebSocket API and uses the same SQLite file
(`data/arc.db`), so the React UI and every stored session work unchanged.
`scripts/start-server.ps1` (Windows) and `scripts/start-server.sh` (Linux / macOS)
prefer it; `-Engine python` / `--engine python` falls back to the FastAPI kernel
described below. The core is cross-platform: on Linux/macOS `shell_run` runs `bash`
(falling back to `sh`), processes come from `ps` / `kill`, `app_launch` uses
`xdg-open` / `open`, clipboard uses `wl-copy` / `xclip` / `xsel` / `pbcopy`,
screenshots use `gnome-screenshot` / `scrot` / `grim` / `screencapture`, and browser
discovery checks Chrome, Chromium, Edge and Brave in their standard locations and on
`PATH`. TLS is rustls (no OpenSSL headers needed to build).

| Module | Responsibility |
| --- | --- |
| `main.rs` | `arc-core serve --host --port`, `arc-core chat "…"`, `--version`; opens the store, marks stale missions failed, boots axum |
| `config.rs` | reads `config/arc.toml` + `config/arc.local.toml` + `.env`; routing resolution, security policy, provider rows |
| `db.rs` | rusqlite store: sessions, messages, missions, tool_calls, artifacts, notes (+FTS5), notifications, approvals; creates the full schema on a fresh install |
| `bus.rs` | broadcast event bus with a replay ring for WebSocket reconnects |
| `llm.rs` | OpenAI-compatible SSE client: `reasoning_content`, tool-call deltas, fallback chain, 400-parameter adaptation, header / first-token / idle / total timeouts |
| `agent.rs` | native tool-calling loop: system prompt, history, live reasoning/token/tool events, approval gate, repeat guard, mission trace |
| `approvals.rs` | approval broker (`approval.requested` / `approval.decided`) |
| `server.rs` | axum router: `/api/*`, `/ws`, `/ui`, access-token auth (`?token=` → `arc_token` cookie) |
| `tools/` | the 55 tools: fs, shell, web, browser (CDP to Chrome/Edge/Chromium), vision, git, memory, … (Windows branches and POSIX branches behind `cfg`) |

Events emitted during one turn: `turn.started`, `phase.changed`, `reasoning`,
`token`, `task.updated` (also while a tool call is still being formed),
`stream.reset`, `tool.started`, `tool.finished`, `approval.requested`,
`assistant.stored`, `mission.finished`, `turn.finished`.

---

## 3. The kernel loop

`arc/core/kernel.py` — `Kernel.handle(user_text) -> MissionOutcome`

| Phase | Module | Produces |
| --- | --- | --- |
| **Observe** | `core/observer.py` | `Observation`: cwd, clock, active window, running processes, clipboard, memory hits |
| **Understand** | `core/understand.py` | `Intent`: kind (`question` \| `mission` \| `chat`), goal, constraints, entities, ambiguity |
| **Plan** | `core/planner.py` | `Plan`: ordered `Task`s with tool hints, dependencies, acceptance criteria |
| **Execute** | `core/executor.py` | per-task `TaskResult` with verification evidence |
| **Verify** | `core/verifier.py` | `Verdict`: satisfied / retry / replan / fail, plus reasoning |
| **Learn** | `learning/experience.py` | `Experience` record: strategy, tools, outcome, duration, cost |

Routing decisions (`core/router.py`) pick a *model role* per phase:
`understand → fast`, `plan → reasoning`, `execute(steps) → coding | fast`,
`verify → reasoning`, `vision tasks → vision`.

A mission is a **task graph**, not a script. Tasks declare `depends_on`; the executor
schedules ready tasks, and the verifier may inject repair tasks or request replanning.
Loop guard: `max_iterations`, `max_tool_calls`, `max_wall_clock_s`, `max_cost_usd`.

### Failure handling

| Signal | Reaction |
| --- | --- |
| Tool timeout | retry once with backoff, then mark task failed |
| Tool error (recoverable) | feed error text back to the planner as a repair task |
| Verification negative | one targeted retry, then replan the mission |
| Repeated identical failure | abort mission, record `Experience` as a dead end |
| Approval denied | mark task skipped, continue with independent tasks, report to user |

---

## 4. Tool system

`arc/tools/base.py`

```python
class Tool(ABC):
    name: str
    description: str
    parameters: dict        # JSON Schema
    risk: Risk              # LOW | MEDIUM | HIGH | CRITICAL
    reversibility: Reversibility
    requires: list[str]     # capability keys, e.g. ["filesystem.read", "shell.exec"]
    timeout_s: float = 30

    async def run(self, **kwargs) -> ToolResult: ...
    async def precheck(self, **kwargs) -> PrecheckResult: ...   # dry-run guard
```

`ToolResult` carries `ok`, `output`, `data`, `error`, `artifacts`, `metrics`
(`duration_ms`, `bytes_in/out`) and never raises to the caller — exceptions are captured
and classified.

`ToolRegistry.invoke()` is the single choke point. It applies, in order:
1. capability lookup + enablement (security policy)
2. argument validation against the JSON Schema
3. approval gate if `risk >= policy.approval_threshold`
4. timeout enforcement (hard cancel)
5. structured logging to `tool_calls`
6. metrics accumulation for the learning subsystem

A tool a model invents that is not registered is rejected before execution.

### Tool inventory

| Group | Tools |
| --- | --- |
| Filesystem | `fs_list`, `fs_read`, `fs_write`, `fs_mkdir`, `fs_move`, `fs_delete`, `fs_search` |
| Shell | `shell_run` (PowerShell), `shell_run_cmd`, `process_list`, `process_kill`, `app_launch` |
| Web | `web_search`, `web_fetch`, `browser_*` (Playwright session control) |
| Perception | `screen_capture`, `screen_ocr`, `ui_tree`, `ui_click`, `ui_type`, `ui_focus`, `screen_diff` |
| Development | `code_apply_patch`, `code_read_symbols`, `project_detect`, `git_*` |
| System | `system_info`, `clipboard_get`, `clipboard_set`, `service_status` |

Every tool declares its capability requirements so the security centre can render
exactly what the agent may do, and what it may never do without a human.

---

## 5. Memory

`arc/memory/` — one SQLite file (`data/arc.db`), WAL mode, foreign keys on.

| Table | Role |
| --- | --- |
| `messages` | conversation turns, per session |
| `sessions` | session metadata, active model, summary |
| `missions` | mission header: goal, status, plan JSON, budget, timings |
| `tasks` | graph nodes: status, attempts, tool, args, result, evidence |
| `observations` | distilled environment facts worth keeping |
| `notes` | long-term semantic memory (facts, preferences, decisions) |
| `note_embeddings` | vector per note (BLOB float32) + model tag |
| `preferences` | key/value user preferences with confidence + provenance |
| `experiences` | strategy records: signature, tools, outcome, lessons |
| `error_patterns` | recurring failures and their resolutions |
| `tool_calls` | full audit trail of every tool invocation |
| `approvals` | who approved what, when, in which mission |
| `projects` | workspace registry + detected stack |
| `notes_fts` | FTS5 index over `notes` for keyword/prefix recall |

### Recall pipeline (`memory/recall.py`)

```
query ──► normalize ──► lexical pass (FTS5/BM25)  ─┐
                    └──► semantic pass (cosine)   ─┼──► reciprocal-rank fusion
                                                    ──► recency + salience rerank
                                                    ──► dedupe (near-identical)
                                                    ──► top-k
```

Embeddings come from the configured provider when an embedding model exists.
When none is available, a deterministic local hashing vectoriser provides a genuine
(if shallower) semantic index, and the memory view labels the mode honestly.
Retention: notes carry `salience` and `last_used_at`; decay lowers unused salience and a
compaction pass archives the tail instead of silently deleting it.

---

## 6. Model manager

`arc/llm/manager.py`

* **Transport** — `providers/openai_compat.py` speaks `/chat/completions`,
  `/models`, `/embeddings`, streaming SSE and tool-calling. Retries with jittered
  backoff; distinguishes retryable (429/5xx/timeout) from terminal errors.
* **Routing** — role → ordered candidate list. Selection filters by capability
  (`tools`, `vision`, `streaming`), context window fit, then quality/cost.
* **Fallback** — on terminal failure the next candidate is tried; every switch is
  emitted on the event bus so the UI can show it.
* **Budgets** — per-mission token and cost ceilings; the kernel asks the manager for
  headroom and degrades to a cheaper model when a ceiling approaches.
* **Health** — `ping()`, `list_models()`, latency probe, and a cached status surface.
* **Observability** — every call is recorded with provider, model, tokens, latency.

---

## 7. Perception (the eye)

`arc/vision/`

* `capture.py` — full-screen / window / region grabs via `mss`, multi-monitor aware,
  DPI-correct.
* `uia.py` — walks the UI Automation tree: window → pane → control, exposing
  name, control type, automation id, bounding rect, enabled/focus state, patterns.
  This is the primary interaction surface.
* `ocr.py` — Windows.Media.Ocr when available, Tesseract when present, otherwise the
  vision model. Reports which engine answered.
* `diff.py` — perceptual diff between two frames: changed regions + summary, used to
  confirm that a click did something.
* `grounding.py` — resolves a natural-language element description ("the blue Save
  button") to a concrete automation element, so the agent clicks *identities* not
  coordinates whenever the tree allows it.

---

## 8. Voice

`arc/voice/`

* `stt.py` — provider speech-to-text when configured; local `faster-whisper` otherwise.
  The local model is warmed at startup and accepts 16 kHz mono PCM.
* `tts.py` — a **composite** engine that routes by language: neural voices first,
  Windows SAPI as an offline fallback *only* for languages it can actually pronounce.
  An English phonemiser is never allowed to read Persian.
* `audio.py` — converts whatever an encoder produced (wav, webm/opus, mp3) into
  16 kHz mono PCM via PyAV, and plays audio with a bounded deadline so a wedged
  output device cannot starve the worker pool.
* `vad.py` — energy + zero-crossing endpointing, so utterance boundaries are detected
  without a cloud round-trip.
* `wake.py` — wake-word matching (normalised, tolerant) gating continuous mode.
* `session.py` — half-duplex conversational loop with barge-in (speaking is
  interrupted when the user starts talking), and linkage of spoken turns to missions.

---

## 9. Security

`arc/security/`

* `policy.py` — declarative policy: capability grants, path allow/deny roots, shell
  enablement, network egress rules, `approval_threshold` risk level.
* `approvals.py` — request/response broker. Requests surface in the UI and on the
  event bus. Default-deny with a timeout. Every decision is written to `approvals`.
* `redaction.py` — strips secrets (keys, tokens, passwords, card-like digit runs) from
  logs and from anything sent to a remote model.
* **Immutable invariants** (hard-coded, not configurable by the agent):
  1. the agent cannot modify its own policy or approval records;
  2. `CRITICAL` actions always require a human, even in "autonomous" mode;
  3. approval prompts never render model-authored text as privileged UI.

---

## 10. Server surface

`arc/server/`

| Route group | Purpose |
| --- | --- |
| `/api/health`, `/api/doctor` | liveness + honest capability report |
| `/api/chat` | send a turn, receive mission id |
| `/api/missions` | list/inspect/pause/resume/cancel |
| `/api/memory` | browse, search, add, edit, forget notes; preferences |
| `/api/models` | providers, models, routing, health, live switch |
| `/api/tools` | inventory, run-single (with approval), history |
| `/api/security` | policy view, pending approvals, decide, audit log |
| `/api/projects` | workspace registry, detection, tasks |
| `/api/reports` | mission reports, errors, metrics |
| `/api/settings` | read/write settings, secrets stay out of responses |
| `/ws` | realtime: token stream, phase transitions, tool calls, approvals |

---

## 11. Data flow of one mission

```
user: "clean up my Downloads folder"
  │
  ├─ Observe   → cwd, Downloads path, size, item count, disk free
  ├─ Understand→ mission, goal="tidy Downloads", constraints=["ask before delete"]
  ├─ Plan      → [scan] → [classify by type/age] → [propose plan] → [approve] → [move/delete]
  ├─ Execute   → fs_search, fs_list, project_detect, then gated fs_move/fs_delete
  │               ↑ MEDIUM/HIGH risk → approval request → UI card → human decides
  ├─ Verify    → re-scan: is the folder actually tidier? evidence = before/after counts
  └─ Learn     → experience: "type+age triage on Downloads worked; ask first" 
```

---

## 12. Extension points

* **New tool** — subclass `Tool`, register in `arc/tools/registry.py::default_registry`.
* **New provider** — implement the `Provider` protocol; OpenAI-compatible is one impl.
* **New capability check** — add a key to `security/policy.py` capability set.
* **New UI panel** — add a route group and a React panel; the WebSocket contract is the
  only coupling.

---

## 13. Quality bar

* Tests exercise the real subsystems on a real SQLite file and a real registry.
* Network-dependent tests are marked and skip when no provider is configured.
* `arc doctor` is the single source of truth for "what works on this machine".
* Nothing is reported as working in `PROJECT_STATUS.md` unless a test or a doctor probe
  demonstrates it.
