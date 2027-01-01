<p align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/branding/banner.png" alt="A.R.C" width="100%" />
</p>

<h1 align="center">A.R.C <code>v1.1.0</code></h1>
<p align="center"><b>Autonomous Reasoning Core</b> — a local-first AI agent with a native Rust core, 55 real tools, live thinking, selectable &amp; custom voices, and a bilingual Persian / English cockpit. Now on <b>Windows</b>, <b>Linux</b> and <b>macOS</b>.</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-1.1.0-2ee6d6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/core-Rust%20native-2ee6d6?style=flat-square&labelColor=0b1220&logo=rust&logoColor=white" />
  <img src="https://img.shields.io/badge/tools-55-7ee787?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/thinking-live%20stream-8b5cf6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/voices-11%20%2B%20bring%20your%20own-f0b429?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/tests-42%20Rust-7ee787?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-2ee6d6?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/UI-Persian%20%7C%20English%20(RTL)-f0b429?style=flat-square&labelColor=0b1220" />
  <img src="https://img.shields.io/badge/license-proprietary-8b5cf6?style=flat-square&labelColor=0b1220" />
</p>

---

## 🎉 A.R.C 1.1 — a smarter brain, voices you choose, and a live workspace

**v1.1.0** is a full pass over the agent itself: the default brain is now **Nemotron 3 Ultra 550B**, the system prompt was rewritten so A.R.C actually understands colloquial Persian and *does* what you ask instead of interrogating you, the voice room offers **11 selectable voices plus bring-your-own Piper voices**, screenshots stay readable through a local **OCR fallback** when the vision endpoint is down, and the UI now shows live code, real mouse/keyboard control, cinematic thinking, and an optional **public HTTPS tunnel**.

### 🆕 New since 1.0.0

- **Voices you choose — and voices you bring** — 11 built-in Piper voices: Persian آرش / امیر / گیو / رضا / ادیب (HQ) plus tiny-ava پریسا / مانا, and English Maya / Amy / Ryan / Lessac. Every voice downloads on demand into its own `data/models/piper/<id>/` folder with per-voice progress, quality badges and descriptions. The voice room has an **Add a voice** panel: upload any Piper voice as `.onnx` + `.onnx.json` (≤ 300 MB), pick language/gender, and it appears immediately; custom voices can be deleted with one click. Dropping folders into `data/models/piper/custom/<name>/` is auto-discovered too (`POST /api/voice/import`, `DELETE /api/voice/voices/{id}`).
- **Smarter brain, natural Persian** — `nvidia/nemotron-3-ultra-550b-a55b` now leads `reasoning`, `coding` and `fast` (with `nemotron-3.5-super-vl-120b-a12b` second everywhere and leading `vision`). The system prompt was rewritten for natural small talk, nicknames and typos, follow-up context, and an **action bias**: vague-but-safe requests get executed. Live proof: «چطوری» → «خوبم، ممنون! تو چطوری؟ 😊»; «به به آقا آرش چطوری شما؟» → warm reply in the same tone; «خوبه ورگرنه» → an actual verdict on the previous answer; «موس رو کنترل کن» → `computer move` + `computer drag` executed and reported.
- **Vision that survives an outage** — when NVIDIA's vision endpoint returns 503 (content-safety screening unavailable), `screen_describe` and attached images fall back to the local Windows WinRT OCR via PowerShell and feed the recognized text to the model. Verified live against the landing page and attached screenshots.
- **Live work & real desktop control** — live code streaming into the UI while the model writes, real mouse and keyboard control (`computer move / click / drag / type / key`), and a virtual pointer overlay so you can watch A.R.C work.
- **Reasoning visible by default** — the Thinking panel streams the model's reasoning live with a cinematic animation, and every answer keeps a read-aloud button.
- **Voice chat while it works** — on-device streaming speech recognition with TinyASR (Persian + English, nothing leaves the machine), sentence-by-sentence streaming TTS, barge-in, push-to-talk, a redesigned voice room with waveform stage, and a sparse narrator that speaks a short status line every ~15 s during long turns (chat stays quiet by default).
- **Public HTTPS link (optional)** — `scripts/public-tunnel/` publishes the local UI through a Cloudflare Worker + local connector with the access token still enforced (`/ui/` without token → 401). A Startup shortcut keeps the connector running after reboot.
- **Hardened agent loop** — output-limit continuation, rejection of truncated/malformed tool calls, transient-error retries with `Retry-After`, model-fitted `max_tokens`, a repeat guard that ends with a real answer instead of an error, and the full OpenCode toolset (55 tools).

---

## 🧠 Models & routing

| Role | Primary | Fallbacks |
| --- | --- | --- |
| `reasoning` / `coding` / `fast` | `nvidia/nemotron-3-ultra-550b-a55b` | `nemotron-3.5-super-vl-120b-a12b` → `qwen/qwen4-35b-a3b` → `nemotron-3.5-lightning-30b-a3b` |
| `vision` | `nvidia/nemotron-3.5-super-vl-120b-a12b` | `nemotron-3-nano-omni-30b-a3b-reasoning` → local Windows OCR |

---

## ⬇️ Download

| Package | Size | SHA-256 |
| --- | --- | --- |
| [`arc-core-windows-x64.exe`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.1.0/arc-core-windows-x64.exe) — prebuilt native core for Windows x64 | 34.0 MB | `4c1e2096…0312d094` |
| [`arc-core-linux-x64`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.1.0/arc-core-linux-x64) — prebuilt native core for Linux x86-64 (glibc ≥ 2.39, libstdc++) | 32.1 MB | `832e516f…c10dbf4b` |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.1.0/install.ps1) — Windows one-command installer | 6 KB | `098c700d…515426ec` |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.1.0/install.sh) — Linux / macOS one-command installer | 13 KB | `0ef4fbaf…c1ddbe7e` |
| [`arc-beta-0.11-source.tar.gz`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.1.0/arc-beta-0.11-source.tar.gz) — full source + prebuilt UI (tar.gz) | 3.0 MB | `716f34c1…306c7f71` |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.1.0/arc-beta-0.11-source.zip) — full source + prebuilt UI (zip) | 3.1 MB | `b90ba5b6…03d8d1e2` |
| [`arc_kernel-1.1.0-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.1.0/arc_kernel-1.1.0-py3-none-any.whl) — Python kernel wheel (fallback engine) | 358 KB | `362afece…d300d3fb` |
| [`arc-builtin-key.py`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.1.0/arc-builtin-key.py) — encrypted built-in endpoint for the Python fallback (fetched automatically) | 1 KB | `40417fd2…b4b07612` |

<details>
<summary>Full checksums</summary>

```text
716f34c142db74eb8ad12f5d8c349a65dfa5e67ccdb2f5244f157c02306c7f71  arc-beta-0.11-source.tar.gz
b90ba5b6ec6e7e6e81f9cb39255cd067d4abc742d8ac85f95021d85f03d8d1e2  arc-beta-0.11-source.zip
40417fd20e10a03378e1c01d968dc2a26b5bac28f59b32093a9aa72ab4b07612  arc-builtin-key.py
832e516f77f12a1a5aa18be75cbed4e50ea27c3ad6f90a1ecda2fd31c10dbf4b  arc-core-linux-x64
4c1e20960c7e251abce5fe157bc9f8e7e52cceecd8f5bd25b235484f0312d094  arc-core-windows-x64.exe
362afecefe6ace5bfdc4f1f14a9f3696fea1d27b97d1addadf55f962d300d3fb  arc_kernel-1.1.0-py3-none-any.whl
098c700df57ae26005b939490f4a7ed71803b5a56abab642a56b6e84515426ec  install.ps1
0ef4fbaf06fc005fda751b9b3c5917e9d458c4bc9d00e59318fabb7cc1ddbe7e  install.sh
```
</details>

---

## 🚀 Install

**Windows — one command**

```powershell
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
cd $HOME\arc; .\scripts\start-server.ps1
```

**Linux / macOS — one command**

```bash
curl -fsSL -o arc.tar.gz https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.1.0/arc-beta-0.11-source.tar.gz
tar -xzf arc.tar.gz && cd arc-beta-0.11
bash scripts/install.sh
```

**From source**

```bash
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc && cd arc
bash scripts/build-core.sh         # → bin/arc-core
./scripts/start-server.sh          # → http://127.0.0.1:8760/ui/
```

Open **http://127.0.0.1:8760/ui/** — prebuilt cores and the official wheel ship with the encrypted built-in NVIDIA NIM endpoint; your own `NVIDIA_API_KEY` is optional.

---

## 🔐 Security & privacy

- **Approval by default** — risky tools show an approval card; the agent can never approve itself. Subagents run with approvals denied.
- **No keys in source or public config** — prebuilt cores and the official wheel embed an encrypted NVIDIA endpoint blob generated at release time (never committed) that is only sent to `https://integrate.api.nvidia.com`.
- **Local by default** — sessions, messages, missions, tool calls, notes and artifacts stay in the local SQLite database (`data/arc.db`).
- **Honest logs** — tool arguments and results are traced; keys never appear in logs, reports, the API or the UI.

---

## 📌 Notes

- Verified on Windows 11: `cargo test --release` → **42 passed, 0 failed**; desktop UI `npm run build` clean; live checks for chat comprehension, mouse control, OCR fallback, voice download/speak, custom voice import → speak → delete, and the public tunnel (WebSocket connected, 50 sessions, 401 without token).
- The voice catalog downloads Piper / tiny-ava models on first use into `data/models/`; custom voices live under `data/models/piper/custom/`.
- Proprietary — published for evaluation. The owner may change the license.

---

# 🇮🇷 A.R.C نسخه‌ی ۱.۱

**نسخه‌ی ۱.۱.۰** یک بازنگری کامل روی خودِ عامل است: مغز پیش‌فرض حالا **Nemotron 3 Ultra 550B** است، پرامپت سیستم بازنویسی شده تا فارسی محاوره‌ای را واقعاً بفهمد و به‌جای بازپرسی، کار را انجام دهد، اتاق صدا **۱۱ صدای انتخابی به‌علاوه‌ی صدای دلخواه خودتان** دارد، اسکرین‌شات‌ها با **OCR محلی** حتی وقتی سرویس ویژن قطع است خوانده می‌شوند، و رابط کاربری کد زنده، کنترل واقعی موس/کیبورد، نمایش سینمایی فکر کردن و **تونل HTTPS عمومی** اختیاری را نشان می‌دهد.

### 🆕 تازه‌های نسخه‌ی ۱.۱ نسبت به ۱.۰

- **صدای دلخواه شما** — ۱۱ صدای آماده: فارسی آرش / امیر / گیو / رضا / ادیب (HQ) و پریسا / مانا (tiny-ava)، انگلیسی Maya / Amy / Ryan / Lessac. هر صدا با اولین استفاده در پوشه‌ی خودش (`data/models/piper/<id>/`) دانلود می‌شود، با نوار پیشرفت و برچسب کیفیت و توضیح. دکمه‌ی **«افزودن صدا»** در اتاق صدا: هر صدای Piper را با دو فایل `.onnx` و `.onnx.json` (حداکثر ۳۰۰ مگابایت) آپلود کنید، زبان و جنسیت را انتخاب کنید و بلافاصله در لیست ظاهر می‌شود؛ صداهای سفارشی با یک کلیک حذف می‌شوند. ریختن پوشه در `data/models/piper/custom/<name>/` هم خودکار شناسایی می‌شود (`POST /api/voice/import`، `DELETE /api/voice/voices/{id}`).
- **مغز باهوش‌تر، فارسی طبیعی** — `nvidia/nemotron-3-ultra-550b-a55b` حالا اولِ `reasoning`، `coding` و `fast` است (و `nemotron-3.5-super-vl-120b-a12b` دوم همه‌جا و اولِ `vision`). پرامپت سیستم برای گفتگوی خودمانی، لقب‌ها و غلط‌های تایپی، فهم ادامه‌ی حرف و **عمل‌گرایی** بازنویسی شد: درخواست‌های مبهمِ بی‌خطر انجام می‌شوند. نمونه‌ی زنده: «چطوری» → «خوبم، ممنون! تو چطوری؟ 😊»؛ «به به آقا آرش چطوری شما؟» → جواب گرم با همان لحن؛ «خوبه ورگرنه» → نظر واقعی درباره‌ی جواب قبلی؛ «موس رو کنترل کن» → اجرای واقعی `computer move` و `computer drag` و گزارش نتیجه.
- **ویژن که با قطعی کنار می‌آید** — وقتی سرویس تصویر NVIDIA خطای ۵۰۳ می‌دهد، `screen_describe` و عکس‌های پیوست با OCR محلی ویندوز (WinRT) متن تصویر را می‌خوانند و به مدل می‌دهند. تست زنده روی صفحه‌ی اصلی و اسکرین‌شات پیوست موفق بود.
- **کار زنده و کنترل واقعی دسکتاپ** — نمایش زنده‌ی کد هنگام نوشتن، کنترل واقعی موس و کیبورد (`computer move / click / drag / type / key`) و نشانگر مجازی.
- **نمایش فکر کردن به‌صورت پیش‌فرض** — پنل Thinking استدلال مدل را زنده با انیمیشن سینمایی نشان می‌دهد و هر پاسخ دکمه‌ی «بخوان» دارد.
- **گفتگوی صوتی حین کار** — تشخیص گفتار روی دستگاه با TinyASR (فارسی و انگلیسی، بدون ارسال به بیرون)، پخش جمله‌به‌جمله، قطع با صحبت کردن، دکمه‌ی میکروفن، اتاق صدای بازطراحی‌شده با موج زنده، و راوی کوتاه که هر ~۱۵ ثانیه وضعیت را می‌گوید (چت به‌صورت پیش‌فرض ساکت است).
- **لینک HTTPS عمومی (اختیاری)** — `scripts/public-tunnel/` رابط محلی را از طریق Cloudflare Worker و کانکتور محلی منتشر می‌کند و توکن دسترسی همچنان اجباری است (`/ui/` بدون توکن → ۴۰۱). شورتکات Startup کانکتور را بعد از ری‌استارت زنده نگه می‌دارد.
- **حلقه‌ی عامل مقاوم‌تر** — ادامه‌ی خودکار پاسخ‌های بریده‌شده، رد فراخوانی‌های ناقص ابزار، تلاش مجدد با `Retry-After`، `max_tokens` متناسب با مدل، محافظ تکرار که با پاسخ واقعی تمام می‌شود و مجموعه‌ی کامل ابزارهای OpenCode (۵۵ ابزار).

### 🧠 مدل‌ها و مسیریابی

| نقش | اصلی | جایگزین‌ها |
| --- | --- | --- |
| `reasoning` / `coding` / `fast` | `nvidia/nemotron-3-ultra-550b-a55b` | `nemotron-3.5-super-vl-120b-a12b` → `qwen/qwen4-35b-a3b` → `nemotron-3.5-lightning-30b-a3b` |
| `vision` | `nvidia/nemotron-3.5-super-vl-120b-a12b` | `nemotron-3-nano-omni-30b-a3b-reasoning` → OCR محلی ویندوز |

### ⬇️ دانلود

| بسته | حجم | SHA-256 |
| --- | --- | --- |
| `arc-core-windows-x64.exe` — هسته‌ی آماده ویندوز x64 | 34.0 MB | `4c1e2096…0312d094` |
| `arc-core-linux-x64` — هسته‌ی آماده لینوکس x86-64 | 32.1 MB | `832e516f…c10dbf4b` |
| `install.ps1` — نصب‌کننده‌ی یک‌خطی ویندوز | 6 KB | `098c700d…515426ec` |
| `install.sh` — نصب‌کننده‌ی یک‌خطی لینوکس / مک | 13 KB | `0ef4fbaf…c1ddbe7e` |
| `arc-beta-0.11-source.tar.gz` — سورس کامل + UI آماده | 3.0 MB | `716f34c1…306c7f71` |
| `arc-beta-0.11-source.zip` — سورس کامل + UI آماده | 3.1 MB | `b90ba5b6…03d8d1e2` |
| `arc_kernel-1.1.0-py3-none-any.whl` — wheel هسته‌ی پایتون | 358 KB | `362afece…d300d3fb` |
| `arc-builtin-key.py` — endpoint رمزنگاری‌شده‌ی داخلی برای هسته‌ی پایتون | 1 KB | `40417fd2…b4b07612` |

### 🚀 نصب

**ویندوز — یک دستور**

```powershell
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
cd $HOME\arc; .\scripts\start-server.ps1
```

**لینوکس / مک — یک دستور**

```bash
curl -fsSL -o arc.tar.gz https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v1.1.0/arc-beta-0.11-source.tar.gz
tar -xzf arc.tar.gz && cd arc-beta-0.11
bash scripts/install.sh
```

**از سورس**

```bash
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc && cd arc
bash scripts/build-core.sh         # → bin/arc-core
./scripts/start-server.sh          # → http://127.0.0.1:8760/ui/
```

سپس **http://127.0.0.1:8760/ui/** را باز کنید — هسته‌های آماده و wheel رسمی endpoint داخلی NVIDIA NIM را رمزنگاری‌شده همراه دارند و کلید شخصی اختیاری است.

### 📌 نکته‌ها

- تست‌شده روی ویندوز ۱۱: `cargo test --release` → **۴۲ تست پاس، ۰ خطا**؛ بیلد UI سالم؛ تست‌های زنده‌ی فهم چت، کنترل موس، OCR، دانلود/پخش صدا، آپلود صدای سفارشی → پخش → حذف، و تونل عمومی (اتصال WebSocket، ۵۰ سشن، ۴۰۱ بدون توکن).
- کاتالوگ صداها در اولین استفاده در `data/models/` دانلود می‌شود؛ صداهای سفارشی زیر `data/models/piper/custom/` می‌مانند.
- اختصاصی (Proprietary) — برای ارزیابی منتشر شده است. مالک می‌تواند مجوز را تغییر دهد.
