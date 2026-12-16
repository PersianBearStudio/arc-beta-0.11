# PROJECT STATUS

> The single source of truth for what A.R.C does **on this machine today**.
> Rule enforced throughout: nothing is listed as working unless a test, a doctor
> probe, or a real end-to-end run demonstrated it. Gaps are named, not hidden.

- **Version:** 0.1.0
- **Target:** Windows 11
- **Verified on:** Windows 11 Pro 22621 Â· Python 3.14.6 Â· Node 24.16 Â· Chromium 152 (WebView2 151)
- **Primary brain:** `qwen/qwen4-35b-a3b` via NVIDIA NIM (every text role)
- **Vision:** `nvidia/nemotron-3.5-super-vl-120b-a12b` (only working vision model on this account)
- **Interface:** one conversation (talk or type), no panels; full history and traces
- **Suite:** offline (hermetic) + 10 live wire tests
- **Last verified:** session 4 (proactivity, attachments, coding loop)

---

## 1. Verification snapshot

### 1.1 NVIDIA Nemotron â€” live, against the real endpoint

| Test | Result | Evidence |
| --- | --- | --- |
| Connectivity + model listing | âœ… | `test_nvidia_live.py::test_01` â€” 34 models, exact ID present, ~1.9 s |
| Persian conversation | âœ… | `test_02` â€” answered Â«ØªÙ‡Ø±Ø§Ù†Â» with reasoning channel separated |
| Streaming (SSE) | âœ… | `test_03` â€” incremental chunks, first token before completion, usage in final frame |
| Vision | âœ… | `test_04` â€” read a dialog: title, warning count, both button labels |
| Function calling | âœ… | `test_05` â€” emitted `fs_list{"path": "...Windows"}` |
| Full kernel mission | âœ… | `test_06` â€” planned, wrote a file, read it back, verified, reported |
| Tool result fed back â†’ next decision | âœ… | `test_06` â€” dependent steps: `fs_write` then `fs_read` |
| API error handling | âœ… | `test_08` â€” invalid key fails in <15 s with `ProviderAuthError`, no retry storm |
| No key in logs/reports/API | âœ… | `test_09` â€” scanned logs, mission report, secrets endpoint |
| Kernel + memory integration | âœ… | `test_06/10` â€” mission, tasks, tool audit and experience all persisted |
| Screen observation + privacy gate | âœ… | `test_11` â€” refused by default, analysed after explicit consent |
| Stop / resume | âœ… | `test_12` â€” resumed a pending task to completion |

Manual end-to-end run (Persian, through the real CLI):

```
arc chat "ÛŒÚ© ÙØ§ÛŒÙ„ Ø¨Ù‡ Ù†Ø§Ù… Ú¯Ø²Ø§Ø±Ø´.txt Ø¯Ø± Ù¾ÙˆØ´Ù‡ Ø¬Ø§Ø±ÛŒ Ø¨Ø³Ø§Ø² Ú©Ù‡ Ù…Ø­ØªÙˆØ§ÛŒØ´ Ø¯Ù‚ÛŒÙ‚Ø§ Ø§ÛŒÙ† Ø¨Ø§Ø´Ø¯: Ø³Ù„Ø§Ù… Ø§Ø² Ù†Ù…ØªØ±ÙˆÙ†"
  Â· observe Â· understand Â· plan Â· execute
  âš™ fs_write {...\data\mission-test\Ú¯Ø²Ø§Ø±Ø´.txt, "Ø³Ù„Ø§Ù… Ø§Ø² Ù†Ù…ØªØ±ÙˆÙ†"}
  âš™ fs_read  {...\data\mission-test\Ú¯Ø²Ø§Ø±Ø´.txt}
  Â· verify Â· learn
  status completed Â· verdict satisfied Â· 33.8s
```

### 1.2 Everything else

| Subsystem | State | Evidence |
| --- | --- | --- |
| Config merge (5 sources) + role routing | âœ… | `test_nvidia.py`, `test_doctor.py`, `arc models list` |
| SQLite memory (14 tables, FTS5) | âœ… | `test_memory.py` â€” 21 tests |
| Hybrid recall (BM25 + vector + RRF) | âœ… | `test_memory.py`, live `arc memory search` |
| Provider embeddings | âš ï¸ unverified | no `/embeddings` model configured; local hashing is the fallback |
| Tool registry enforcement | âœ… | `test_tools.py` â€” 23 tests |
| Filesystem / PowerShell / process tools | âœ… | real round trips, timeout + tree-kill |
| Approval broker (default deny) | âœ… | `test_tools.py`, `test_server.py` |
| Screen capture / UIA / diff | âœ… | `test_vision.py` â€” 12 tests |
| Browser automation | âœ… | `test_browser.py` â€” real Chromium |
| Kernel loop, resume, cancel | âœ… | `test_kernel.py` â€” 12 tests |
| Learning: strategy reuse + errors | âœ… | `test_learning.py` â€” 13 tests |
| Output sanitiser (control tokens) | âœ… | `test_nvidia.py` â€” incl. split-across-chunk cases |
| Voice: VAD endpointing | âœ… | `test_voice.py` â€” state machine |
| Voice: wake word (en + fa) | âœ… | `test_voice.py` â€” parametrised matches |
| Voice: microphone â†’ WAV (browser) | âœ… design-complete | `recorder.ts`; needs a real mic + permission (Â§5.4) |
| Voice: speech to text (local Whisper) | âœ… | English exact; Persian `fa` @ confidence 1.00 |
| Voice: Arabic/Persian TTS | âœ… | `edge` engine `fa-IR-DilaraNeural` via `/api/voice/speak` |
| Voice: English TTS | âœ… | `edge` neural, `sapi` offline fallback |
| Voice: language routing | âœ… | `test_voice_audio.py` â€” English voice never reads Persian |
| Simple UI (default surface) | âœ… | one conversation, RTL, inline approvals, 0 console errors |
| Live typing of answers (chat + missions) | âœ… | real run: 104 token events, reveal climbed 9â†’197â†’â€¦â†’full |
| Verbatim action log (real tool args on screen) | âœ… | real `fs_write`: `path=â€¦ content=â€¦ mode=overwrite` shown |
| OCR local | â›” absent | Tesseract not installed on this machine |
| HTTP API + WebSocket | âœ… | `test_server.py` â€” 17 tests |
| Proactivity: scheduler + notifications | âœ… | `test_schedule.py` â€” 23 tests; durable in SQLite, catch-up aware |
| Crash recovery: orphan missions + expired approvals | âœ… | `test_schedule.py`; reconciled on startup |
| Attachments in, artifacts out | âœ… | `test_server.py`, uploads/`/api/artifacts` verified live via curl |
| Coding loop: persistent shell + test runner + multi-file patch | âœ… | `test_coding.py` â€” 22 tests; real PowerShell + pytest |
| Approval card shows the diff | âœ… | `preview_diff` in `arc/security/policy.py`; `test_coding.py` |
| Desktop UI (12 panels, RTL) | âœ… | built; all views rendered with 0 console errors |
| Native Tauri `.exe` | â›” not linkable here | MSVC C++ build tools absent (Â§5.1) |

---

## 2. NVIDIA integration â€” how it is built

### 2.1 Provider (`arc/llm/providers/nvidia.py`)
Official `openai` SDK (3.69) as required, with A.R.C. owning policy:

- SDK retries disabled; the model manager's backoff is the only one in play.
- `reasoning_effort` (`none` / `low` / `high`) sent only when the model declares
  reasoning support or the provider kind is `nvidia`; on a 400 naming the field it is
  dropped and the call retried once.
- The reasoning channel (`reasoning_content` / `model_extra`) is parsed separately and
  **never rendered as the answer**.
- `finish_reason == "length"` is reported as truncated, not silently accepted.
- Errors are classified (auth vs rate-limit vs transient) and **redacted** before they
  reach a log line or the UI.
- The client is rebuilt when the event loop changes, so a server reload or a test
  harness cannot leave a tombstoned connection pool.
- `nvcf-reqid` is captured for support tickets.

### 2.2 Request defaults
Text roles route to `qwen/qwen4-35b-a3b` (`reasoning_effort = none`, so it answers
directly); `vision` routes to `nvidia/nemotron-3.5-super-vl-120b-a12b`. Streaming is on:
every mode answer is emitted token by token and typed out in the UI. Reasoning effort is
`high` for the Nemotron fallbacks â€” cost where it buys quality, thrift where it does not.

### 2.3 Secrets (`arc/secrets.py`)
- Writes go to **Windows DPAPI** (`CryptProtectData`, per-user). Reads resolve in the
  order: environment â†’ DPAPI vault â†’ `.env`.
- **No API can read a key back.** `GET /api/secrets` returns names, presence, source
  and length only. `PUT /api/secrets/{name}` accepts a value and never echoes it.
- `arc secrets set|list|check|delete|migrate` â€” `set` prompts with a hidden input, so a
  key never lands in shell history. `migrate` moves a plaintext `.env` entry into the
  vault and deletes the plaintext.
- Redaction understands `nvapi-â€¦` and `nvcf-â€¦`, on top of `sk-`, `ghp_`, JWT, private
  keys, bearer tokens, password assignments and card numbers.
- Secrets are deliberately **not** exported into `os.environ`: the agent runs
  PowerShell, and children inherit the environment.

### 2.4 Vision privacy (`arc/vision/privacy.py`)
Cloud image upload is **off by default**. A remote vision provider is refused unless
`vision.allow_cloud_upload` is enabled; local endpoints are always allowed. The gate
lives in the tool, not only in configuration, so it cannot be bypassed by calling the
tool directly.

### 2.5 Output sanitisation (`arc/llm/sanitize.py`)
Nemotron is trained with an in-band tool protocol, so plain-prose requests can emit
`<tool_call>â€¦</tool_call>` and sentinel tokens (`<|close|>`, `<|sep|>`) as text. A
complete-response filter and a streaming filter (which handles markers split across
chunks) remove them before anything reaches a user, a report or another prompt.

### 2.6 Closing the loop
Two improvements came directly from live observation:

1. The planner is now required to add a read-back step after every mutation.
   Previously it wrote a file and declared success without proof; the verifier
   correctly refused.
2. A `retry` verdict now triggers a replan (bounded by the same budget) instead of
   failing the mission outright.

### 2.7 Voice â€” the full loop, in both languages

```
microphone (webview) â†’ 16 kHz mono WAV (encoded in the browser, no ffmpeg)
        â†’ /api/voice/transcribe â†’ faster-whisper (local, multilingual)
        â†’ /api/chat â†’ Nemotron plans and acts
        â†’ /api/voice/speak â†’ neural voice â†’ speakers
```

* **Capture** â€” the browser records raw PCM and writes the WAV header itself, so the
  server needs no media dependency. `arc/voice/audio.py` still accepts webm/mp3 via
  PyAV so the endpoint is not tied to one recorder.
* **Recognition** â€” `faster-whisper` `small`, CPU int8. The model is warmed at server
  start so the first sentence does not wait for a download.
  Verified: English â†’ exact transcript; Persian â†’ `fa` with confidence 1.00.
* **Synthesis** â€” `CompositeTTS` routes **by language**. Neural (Edge) voices are
  preferred; SAPI remains the offline fallback *only for languages it can actually
  render*. An English phonemiser is never allowed to read Persian, because that
  sounds like success while being useless.
* **Bounded work** â€” playback polls the output stream with a deadline instead of
  `sd.wait()`. A wedged sound card previously starved the blocking pool and froze the
  whole kernel; that is fixed and the pool grew to 12 workers with a slow-call
  watchdog.

### 2.8 The surface â€” one conversation, nothing else

Modelled on how a personal agent should feel (Muse-class): a single continuous chat,
a single place to type or talk, approvals inline where the work happens.

* **No panels.** The twelve instrument panels were removed from the product. Their
  source remains under `desktop/src/views/` but nothing imports it, so it is not in
  the bundle (35 modules, 186 kB instead of 49 modules, 250 kB).
* **Home** is a greeting, four suggestion cards, and the composer. Once a
  conversation starts, it is just the transcript.
* **Approvals appear inside the conversation**, above the composer â€” approve or deny
  without leaving the chat.
* **The transcript never jumps.** Auto-scroll only follows when you are already at the
  bottom, so reading history is not interrupted.
* **No duplicate messages.** Disconnected/replayed WebSocket events older than the
  page load are ignored, and an identical reply is never appended twice.
* **Settings is a small sheet**, not a screen: language, spoken replies, voice status,
  which brain is answering, and "start a new conversation".
* Every wait state is visible, and a refused microphone produces a specific
  instruction rather than a dead button.

### 2.9 The transcript is the product

Everything the agent does is visible **inside the conversation**, and the whole
record survives a reload.

**Persistence bug found and fixed:** mission answers were published as live events
but never written to `messages`. Reloading a conversation therefore made the answer
disappear â€” which the user experienced as "messages jumping". Every completed turn is
now stored with its trace.

Each assistant turn carries a `meta.trace`:

```json
{
  "phases": ["observe","understand","plan","execute","verify","learn"],
  "reasoning": [{"phase":"answer","text":"â€¦"}],
  "plan": {"rationale":"â€¦","success_criteria":"â€¦","tasks":[â€¦]},
  "steps": [{"title":"â€¦","tool":"fs_write","status":"done","result":"â€¦","duration_ms":20}],
  "verdict": {"kind":"satisfied","reason":"â€¦","evidence":[â€¦]},
  "usage": {"in":â€¦,"out":â€¦,"cost_usd":â€¦},
  "model": "nvidia/â€¦"
}
```

In the UI this renders as a collapsible block above each answer: status dot, step
count, duration, tokens â€” expanding to the model's reasoning, the plan, the phase
chips, every tool call with its result, and the verification verdict. While a turn is
running the block is open and fills in live from the event stream.

**Per-conversation memory.** Each chat gets its own recap: every fourth message the
kernel summarises the exchange into `sessions.summary` and a `session:<id>` note.
That recap is injected into the next turn's understanding prompt, and recall already
searches `global` + the current session scope. Durable facts still go to global
memory through the memory tools; chat-specific context stays in the chat.

**Conversation history.** A drawer lists every conversation with its message count
and date; open, rename or delete. Tokens are now accounted across the whole turn â€”
planning and verification included â€” so the numbers in the trace are real.

### 2.11 Presentation

* **Markdown, rendered safely.** Answers arrive with headings, lists, quotes and
  fenced code; a small renderer builds React elements directly (never
  `dangerouslySetInnerHTML`), so untrusted model text cannot inject markup. Code
  blocks carry a language label and a copy button.
* **Motion that communicates.** Newly streamed tokens fade in, the caret pulses while
  the model is writing, finished blocks lift into place, and a very slow aurora drifts
  behind the conversation. All of it respects `prefers-reduced-motion`.
* **Artifacts.** Files and screenshots a turn produced appear as chips in its trace.
* **Live timing.** While a turn runs, the elapsed seconds are shown next to the
  current phase.
* **Vision consent** is a switch in the settings sheet, off by default, with the exact
  consequence spelled out.

### 2.10 Fixes that came from real use

Running the agent against this actual desktop surfaced bugs no test had caught:

| Symptom | Cause | Fix |
| --- | --- | --- |
| Mission answers vanished after a reload | they were only published as live events, never stored | every completed turn is persisted with its trace |
| `config/arc.toml` changes were silently ignored | PowerShell wrote a UTF-8 **BOM**; TOML rejects it | loader reads `utf-8-sig` and records load errors for `arc doctor` |
| The agent claimed "no vision model" while one was configured | the ignored config hid `supports_vision` | same fix; vision candidates resolve again |

### 2.12 From reactive to active â€” this session

The agent only moved when spoken to. Three gaps closed it: it can now act on its own,
receive files, and run a real code loop.

**Proactivity (`arc/schedule/`).** A durable scheduler polls SQLite for due work and
fires it as an ordinary kernel turn, leaving a notification behind. Four shapes:
`interval`, `daily HH:MM`, `once`, and `watch <path>` (fires only when the folder
actually changes). Human phrases â€” Â«Ù‡Ø± Û³Û° Ø¯Ù‚ÛŒÙ‚Ù‡Â», `daily 09:00`, `Ø¨Ø¹Ø¯ Ø§Ø² Û±Ûµ Ø¯Ù‚ÛŒÙ‚Ù‡` â€”
are parsed by `parse_when`. A run missed while the machine was off fires **once** on
startup, never a storm. On boot the kernel also reconciles orphans: any mission left
`RUNNING` by a crash becomes `PAUSED` (resumable, honest) and expired approvals close.

**Attachments and artifacts (`arc/server/routes/artifacts.py`).** The two dead ends are
gone. Files the user drops, pastes or picks are stored and inlined into the prompt
(text) or handed to a vision model (images, subject to the privacy gate). Anything a
tool produces â€” screenshots, generated files â€” is recorded in the database and can be
listed, previewed inline and downloaded. Every path is re-checked against the sandbox,
so a crafted id cannot read the disk.

**The coding loop (`arc/tools/session_shell.py`, `arc/tools/coding.py`).**
`shell_session` keeps one PowerShell process alive, so `cd`, `$env:` and activated
virtualenvs survive between steps â€” a build that spans several commands now works.
`run_tests` detects the suite (pytest/npm/cargo/go/make), runs it and reports pass/fail
counts. `code_apply_edits` applies a batch of edits across several files **atomically**:
every anchor is verified first, so a batch either fully applies or writes nothing. All
three feed the approval card, which now shows the **actual unified diff** instead of a
path â€” approving a write is no longer a rubber stamp.

### 2.13 The transcript, made honest â€” every action, typed out live

Two defects made the conversation feel broken, both found by watching a real turn:

1. **Mission answers never streamed.** The final report of every mission was produced by
   a non-streaming call and emitted as one `assistant.message`, so the "writing" the
   user saw only ever happened for chit-chat. The report is now generated through the
   streaming path (`Kernel._stream_summary`) and each token is published live.
2. **The streamed answer blinked on hand-off.** The live text lived only in a temporary
   `streaming` buffer that was cleared the instant the row was stored, so the answer
   vanished for a frame before the stored message re-rendered â€” the "jumping" the user
   reported. `assistant.stored` now carries the reply text, and the client holds the
   final row until the typewriter has caught up (`pendingFinal` â†’ `commitFinal`), so the
   text is already fully on screen when it is swapped in. There is no gap and no re-fade.

**Every action, verbatim.** `StepOutcome` now records the exact `args` a step ran with,
`task.updated` and the stored trace both carry them, and the trace renders them as a
console line â€” `$ <command>` for shell steps, `key=value` for everything else. The
trace is open by default for the newest turn, so a run reads top to bottom: phase chips,
the plan, each tool with its real arguments and result, the verdict, then the typed answer.

### 2.14 Choosing the brain â€” measured, not assumed

Every model on the NVIDIA endpoint was called directly and profiled (latency, tool-calling,
Persian, JSON obedience). Most entries in the catalogue are **not enabled** for this account
and return `404`/`400` (`gemma-3-12b`, `gemma-3-4b`, `cosmos-reason2-8b`, `pplx-decider`,
`nemotron-3.5-decision-8b`, `bolt-e4b`), so the list is not the choice set.

| Model | Tools | Real task | Note |
| --- | --- | --- | --- |
| **`qwen/qwen4-35b-a3b`** | âœ… | **~4â€“7 s** | fastest tool-caller with top quality |
| `thinkingmachines/inkling-2-mini` | âœ… | ~10 s | clean runner-up |
| `nvidia/nemotron-3-ultra-550b-a55b` | âœ… | ~25 s | heavy reasoning fallback |
| `moonshotai/kimi-k3.1-pro` / `inkling-2-small` | âœ… | 100 s+ | quality-first, too slow interactively |
| `poolside/laguna-xs-2.1` | âœ… | ~3 s | fast but code-only, sloppy prose |
| `z-ai/glm-5.3-flash` | âœ… | 212 s | unusable |

**Decision:** `qwen/qwen4-35b-a3b` leads `reasoning`, `coding` and `fast`; Nemotron Ultra
is the reasoning fallback and Nemotron Lightning the fast fallback; `vision` stays on the
Nemotron VL pair because the only working vision models here are Nemotron. The routing
lives in `config/arc.toml`; the partial `ARC_PROVIDER*` overlay that used to shadow it was
removed from `.env`. The UI header now shows the **active** model (the head of the reasoning
route), not the first configured one.

### 2.15 Watching it think â€” a named, live activity panel

A turn spends most of its wall-clock time *before* the first token of the answer:
observing, understanding, planning, running tools, verifying. A lone pulsing dot said
nothing about that, so the wait felt like a black box and the answer "arrived suddenly".

`desktop/src/components/Thinking.tsx` replaces the dot with a live panel that says exactly
what is happening right now:

- a **named activity** (`Ø¯Ø± Ø­Ø§Ù„ Ù†Ú¯Ø§Ù‡ Ø¨Ù‡ ØµÙØ­Ù‡` â†’ `Ø¯Ø± Ø­Ø§Ù„ Ø®ÙˆØ§Ù†Ø¯Ù† Ø¯Ø±Ø®ÙˆØ§Ø³Øª` â†’
  `Ø¯Ø± Ø­Ø§Ù„ Ø·Ø±Ø§Ø­ÛŒ Ø¨Ø±Ù†Ø§Ù…Ù‡` â†’ `Ø¯Ø± Ø­Ø§Ù„ Ø§Ø¬Ø±Ø§ÛŒ Ú¯Ø§Ù…Ù‡Ø§` â†’ `Ø¯Ø± Ø­Ø§Ù„ Ø¨Ø±Ø±Ø³ÛŒ Ù†ØªÛŒØ¬Ù‡` â†’ `Ø¯Ø± Ø­Ø§Ù„ Ø¬Ù…Ø¹Ø¨Ù†Ø¯ÛŒ`
  â†’ `Ø¯Ø± Ø­Ø§Ù„ Ù†ÙˆØ´ØªÙ† Ù¾Ø§Ø³Ø®`), driven by `PHASE_CHANGED`;
- the **exact step being worked on** â€” the running task's title/description and the tool
  name â€” plus a `done/total` step counter and a seconds ticker;
- a **phase rail** of chips that flip `todo â†’ active â†’ done (âœ“)` as the turn advances;
- a bottom **shimmer** bar.

The `answer` phase is now published by the kernel (`_phase_answer` and `_stream_summary`)
so the panel reads "writing the answer" during the hand-off, then the panel yields to the
typewriter. All transitions are opacity/colour only â€” never transforms â€” both to keep the
motion soft and to avoid the composited-layer bug that once let content paint above the
fixed overlays. Every `trace-step` eases in rather than popping.

### 2.16 The second cursor â€” background computer use

Toggle **Cursor mode** (the pointer icon in the composer, or Settings â†’ *Virtual
pointer*) and the agent stops looking like a chat and starts looking like a hand. A
separate, always-on-top pointer glides across the real desktop while the user keeps
using their own mouse â€” the two coexist. The design is taken from Codex's computer use.

How it is built (`arc/vision/cursor.py`):

- **A real overlay window, not a DOM trick.** A `WS_EX_LAYERED | WS_EX_TRANSPARENT |
  WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE` popup is blitted with
  `UpdateLayeredWindow` from premultiplied BGRA sprites. It is click-through, never
  takes focus, and is invisible to the taskbar. The physical mouse is untouched.
- **Motion, not teleport.** A damped spring (`k=190, c=24`) pulls the pointer toward its
  target; speed-dependent heading selects one of 24 pre-rendered rotations, so the arrow
  *turns* in the direction it is swimming. A click dips the sprite for 140 ms.
- **Acting without stealing the mouse.** Structural actions use UI Automation
  (`Invoke`/`Toggle`/`Select` â†’ `SetValue`). `ui_click`, `ui_type`, `ui_focus` and the
  new `cursor_move` glide the pointer to the element first, then act through
  accessibility. Coordinate clicks try `ControlFromPoint` â†’ automation before a real
  click, and label the fallback.
- **A mode, not a tool.** Enabling it injects `prompts.CURSOR_MODE` into understanding,
  planning and answering, steering the agent to GUI tools and element grounding over
  shell shortcuts. The kernel owns the overlay lifecycle (`apply_cursor_mode`, started
  from config, stopped on shutdown).
- **API + UI.** `GET /api/cursor`, `POST /api/cursor/{toggle,demo,point,wiggle}`; the
  composer has a glowing pointer toggle and Settings has a labelled switch. Toggling on
  plays a short four-corner tour so the pointer announces itself.

Verified live on this machine: toggling from the UI started the overlay, `cursor_move`
through the registry reported `pointer moved to (760, 520)`, a full-desktop capture
showed the teal arrow at that point floating over the browser, and toggling off removed
it (`position: null`).

### 2.17 Machine-local autonomy (`config/arc.local.toml`)

At the owner's request this machine runs a fully-capable, autonomous profile. It lives in
the git-ignored `config/arc.local.toml`, so the committed defaults stay conservative:

- `security.approval_threshold = "critical"` â€” LOW/MEDIUM/HIGH run without a prompt; only
  CRITICAL asks. CRITICAL can never be auto-approved (a core invariant, not a setting).
- `allow_registry`, `allow_system_settings`, `allow_package_install`,
  `allow_self_modification` all true, which unblocks the last gated tools. Result:
  **all 56 tools are available, none blocked.**
- `vision.allow_cloud_upload = true` â€” the agent can *see*. `screen_describe` / `screen_ocr`
  route through the Nemotron VL vision model (there is no local OCR here). Verified live:
  asked to describe the screen, it returned a correct description of the open application.
- `cursor.enabled = true` â€” the virtual pointer starts with the server.

The OS-level rails are kept on purpose: `denied_paths` (`C:\Windows`, `Program Files`, â€¦)
and `denied_commands` (`format`, `diskpart`, `shutdown`, â€¦) remain in force. Revert by
deleting `config/arc.local.toml` and restarting the server.

### 2.18 Making the cursor actually *work*

Watching the agent try to add two numbers in Calculator exposed three defects that made the
virtual pointer look decorative. All three are fixed:

1. **`null` arguments failed the whole call.** A model that wrote `"window_handle": null` for
   an optional field got `invalid arguments â€¦ should be integer (got null)` and the tool never
   ran. The registry now treats an explicit null as "absent" before validation.
2. **A control name lost to placeholder coordinates.** `ui_click` used `x`/`y` first, so a
   planner that filled them with `0` clicked the top-left corner and reported success. The tool
   now prefers an `element` or a `name`, and **refuses a blind (0,0) click** outright.
3. **Digit/symbol names did not match.** Calculator's buttons are `Five`, `Plus`, `Equals`; a
   model writes `5`, `+`, `=`. `uia.find` now tries aliases ('5'â†”'Five', '+'â†”'Plus',
   '='â†”'Equals') after the literal name.

To let the pointer do real work on apps with *no* accessibility tree (canvases, games, custom
widgets), there is now a genuine input layer:

- `arc/vision/input.py` â€” `SendInput` for clicks, double/right-click, drag, wheel and Unicode
  typing, plus a key parser (`ctrl+s`, `alt+f4`, `page-down`). Every pointer action restores
  the user's real cursor, so the physical mouse is left where the user had it.
- `arc/tools/computer.py` â€” the `computer` tool: `move`, `click`, `double_click`,
  `right_click`, `type`, `key`, `scroll`, `drag`. The visible pointer flies to the target
  first, then the real input fires. This is the escape hatch for anything `ui_*` cannot reach.

Verified live, end to end: asked to *"open Calculator and work out 5 + 7 by clicking"*, the
agent read the UI tree, took each button's AutomationId, glided the virtual pointer to each and
invoked it â€” the display ended at **12** and the mission reported **completed**.

### 2.19 Step outputs are referenceable â€” the fix that makes multi-step work

A mission that took two screenshots and then compared them failed with
`image not found: â€¦\{{0.result.path}}`. The planner had done the natural thing: cite the
first step's file. The executor had no notion of citations, so the literal placeholder
string reached `screen_diff`.

`arc/core/executor.py` now keeps a namespace per completed step and substitutes
`{{INDEX.field}}` in a task's arguments before it runs:

- `{{0.result.path}}` â€” a screenshot path task 0 returned; also `{{0.path}}`.
- `{{1.result.best}}` â€” the element `ui_find` returned in task 1 (a whole dict).
- `{{2.artifacts.0.path}}` â€” the first artifact of task 2.
- synonyms `step0` / `steps[0]` are accepted; a whole-string citation returns the typed
  value, an embedded one is stringified.

An unresolvable citation now **fails the step with an explanation** naming the token and
the `{{INDEX.field}}` syntax, instead of running a tool on a literal string. The planner
prompt documents the syntax (with the captureâ†’captureâ†’diff example) and states plainly that
it has a mouse and keyboard: `ui_*` for accessible controls, `computer` for everything else.

The same round closed the test-hygiene debt. The suite now runs with **zero warnings**:
tests close the persistent PowerShell inside their own loop (the leak that produced
`unclosed transport` / `loop is closed`), open kernels register with `close_open_services()`
so SQLite connections are closed (no more `unclosed database`), the deprecated
`event_loop_policy` fixture is gone, `asyncio_default_fixture_loop_scope` is set, and
`mss.mss` became `mss.MSS`.

Finally, the agent is told what body it has. `IDENTITY` now lists its eyes (capture, vision,
accessibility tree), hands (accessibility tools and the real `computer` input), and feet
(shell, files, browser), and `observe()` reports `real_input`, `virtual_cursor` and the
cursor's position â€” so it chooses the mouse instead of only describing it. `computer`
gained `window_handle`: it raises the target window (restore + ALT-tap + SetForegroundWindow)
before clicking or typing, so real input lands in the right place.

Replaying a real capture→move→capture→diff mission exposed three more defects, now fixed:

- **The "simple" profile capped plans at 3 tasks**, so the natural four-step GUI pattern
  (capture, act, capture, compare) was rejected with "4 tasks but the limit is 3" and the
  model was forced into a broken 3-step fallback. Raised to 6 tasks.
- **Every streamed mission understood itself twice**: `stream_turn` ran observe + recall +
  `understand`, then `handle` ran all three again. `handle` now accepts the intent and reuses
  it, saving one full model call per mission.
- **Screenshots did not contain the pointer**: `BitBlt` excludes the cursor and the layered
  overlay, so `screen_diff` reported "no visible change" after a move. Captures now stamp the
  virtual pointer at its real position, so its movement is visible in the evidence.
- A wrong step citation (for example `{{1.path}}` pointing at the mouse move instead of a
  capture) is now repaired once by the model before the step is allowed to fail.

---

## 3. Repository map

```
arc/
  core/          kernel loop, planner, executor, verifier, observer, router, prompts
  tools/         56 tools (fs, shell, session shell, web, browser, vision, cursor, computer, dev, coding, memory, schedule) + registry
  memory/        SQLite store, embeddings, hybrid recall, schedules & notifications
  llm/           manager, openai-compat transport, nvidia provider, json repair, sanitizer
  security/      policy, approvals (+ diff preview), redaction
  secrets.py     DPAPI vault + .env + env resolution
  vision/        capture, UIA, OCR, diff, privacy gate
  voice/         VAD, wake word, TTS, STT, session
  schedule/      durable scheduler + human time phrases
  learning/      strategy reuse, error clustering
  server/        FastAPI routes (system, chat, missions, memory, ops, providers, schedules, artifacts, voice) + WS
  doctor.py      honest capability report
  __main__.py    CLI: doctor/serve/chat/memory/models/tools/mission/secrets/nvidia
tests/           270 offline + 10 live
desktop/         Tauri 2 shell + React UI (simple surface + optional panels, RTL)
config/arc.toml  providers, routing, policy, budgets
scripts/         bootstrap, start-server (detached), stop-server, run-cli, build-ui, probe_nvidia, make_icons
```

---

## 4. How to verify

```powershell
# offline: hermetic, no network, no credentials
.\.venv\Scripts\python.exe -m pytest -q

# live: real NVIDIA endpoint (costs requests)
.\.venv\Scripts\python.exe -m pytest -m live -q

# machine truth
.\.venv\Scripts\python.exe -m arc doctor --probe

# provider probe
.\.venv\Scripts\python.exe -m arc nvidia --tools
```

---

## 5. Known gaps â€” stated plainly

### 5.1 The native `.exe` cannot be built on this machine
Rust's MSVC target needs `link.exe`. Visual Studio 2022 is installed **without the C++
workload** (`VC\Tools\MSVC` is absent). Remedy: install **Build Tools 2022** with
*Desktop development with C++*, then `.\scripts\build-ui.ps1 -Installer`.
The product is fully usable without it: `desktop/dist` is built and served at `/ui/`.

### 5.2 Other honest gaps
1. **Provider embeddings unverified** â€” no embedding model is configured; recall uses
   the labelled lexical backend.
2. **Persian STT orthography is imperfect** â€” Whisper `small` heard Â«Ø¢Ø²Ù…Ø§ÛŒØ´ ØªØ´Ø®ÛŒØµÂ» as
   Â«Ø§Ø²Ù…Ø§Ø¦ÛŒØ´ ØªØ´Ø®ØµÂ». Semantically right, orthographically loose. `medium` is better.
3. **Edge TTS is a cloud service** â€” the natural Persian voice calls Microsoft's
   endpoint; it is the only free way to speak Persian without a Windows voice pack.
   With no network, Persian replies stay silent rather than mispronounced.
4. **Microphone permission is a real dependency** â€” the browser/WebView2 must be
   allowed to record. The UI explains this clearly when it is refused.
5. **Local OCR absent** â€” Tesseract is not installed. Vision-model OCR works.
6. **No Persian SAPI voice** â€” SAPI here is English-only, which is exactly why the
   composite engine routes Persian elsewhere.
7. **Reasoning tokens are billed** â€” effort `high` improves planning and costs tokens.
8. **`anthropic` / `google` native protocols** â€” still via the OpenAI-compatible path.
9. **Web search** â€” DuckDuckGo HTML parsing is fragile; failures are reported honestly.
10. **Barge-in** â€” microphone-energy based; open speakers can self-interrupt.
11. **One tool per step** â€” the transport parses several `tool_calls`, but the executor
    serialises steps so UI Automation and file writes cannot race.

### 5.3 What still needs you to prove
The microphone path is wired end to end and each half is verified independently
(capture format, transcription, agent turn, speech output). The one thing an automated
agent cannot grant itself is microphone permission in the desktop webview, so the
first real spoken turn is yours:

```powershell
.\scripts\start-server.ps1 -Open
# press the mic, say Â«Ø³Ù„Ø§Ù…ØŒ Ø­Ø§Ù„Øª Ú†Ø·ÙˆØ± Ø§Ø³ØªØŸÂ», press it again
```

### 5.4 Credential hygiene
Provider keys are never stored in the repository. They resolve from the environment, then
the Windows DPAPI vault (`arc secrets set nvidia`), then `.env`. Keep keys out of source
control and rotate them on a schedule:

```powershell
.\.venv\Scripts\python.exe -m arc secrets set nvidia
```

---

## 6. Next steps (priority order)

1. Rotate provider keys periodically and re-run `pytest -m live`.
2. Install MSVC C++ build tools and produce the signed NSIS installer.
3. Regenerate an answer, and search across conversation history.
4. Add a real embedding model so recall upgrades from lexical to semantic.
5. Install Tesseract + a Persian SAPI voice for offline OCR and Persian speech.
