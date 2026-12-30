<p align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/branding/banner.png" alt="A.R.C" width="100%" />
</p>

<h1 align="center">A.R.C <code>beta 0.11</code></h1>
<p align="center"><b>Autonomous Reasoning Core</b> — a local-first agent that actually operates your computer.</p>

---

## âœ¨ Highlights

- 🖱 **Virtual cursor (computer use)** — a separate, click-through pointer that glides across your
  desktop, tilts toward its motion, and acts through UI Automation. Your own mouse keeps working.
- ⌨ **Real input layer** — a `computer` tool built on `SendInput`: click, double/right-click, drag,
  wheel, Unicode typing and key chords (`ctrl+s`, `alt+f4`). Works on canvases and games too.
- 🧠 **Streaming + live "thinking" panel** — you see what it is doing, step by step, with the exact
  tool arguments, then the answer types itself out.
- 👁 **Vision** — screen capture, UI trees, OCR and a vision model (`screen_describe`).
- 🛠 **56 tools** — files, shell, persistent PowerShell, web, browser, UI automation, input, coding,
  memory, scheduling.
- 🗣 **Voice** — Whisper in, neural Persian/English out, wake word.
- ⏰ **Proactive scheduler** — interval / daily / once / folder-watch with notifications.
- 🌍 **Bilingual** — Persian and English are first-class.

## â¬‡ï¸ Download

| Package | Size | SHA-256 |
| --- | --- | --- |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.ps1) — Windows installer | 2.6 KB | `3d3436d4…e679fcb0ea867e4fc4565d8` |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.sh) — Linux/macOS installer | 5.0 KB | `30463429…b35201d29007fb7c862094e9` |
| [`arc_kernel-0.11.0b1-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl) — wheel | 299 KB | `05c679cb…339bcecc754d6ccc1` |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip) | 1.0 MB | `66ad6a65…40b874ad379b246f6551b2f` |
| [`arc-beta-0.11-source.tar.gz`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.tar.gz) | 0.9 MB | `0d42d7a1…9a2e314038bda74b97653862` |

<details>
<summary>Full checksums</summary>

```text
05c679cb69e265046b911c69d721dacbcf8b0a9978cac7e339bcecc754d6ccc1  arc_kernel-0.11.0b1-py3-none-any.whl
66ad6a65c157cf20138a845f843083d884247b33140b874ad379b246f6551b2f  arc-beta-0.11-source.zip
0d42d7a138b7df3b594de6e57bbbf65191c5cc109a2e314038bda74b97653862  arc-beta-0.11-source.tar.gz
3d3436d47ba7d9b11227ea652611ebd7e3d099335e679fcb0ea867e4fc4565d8  install.ps1
30463429b324d9360644385aa559f7e6dc176101b35201d29007fb7c862094e9  install.sh
```
</details>

## 🚀 Install

**Windows**
```powershell
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
```

**Linux / macOS**
```bash
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc
cd arc
bash scripts/install.sh
./.venv/bin/python -m arc serve
```

Then open **http://127.0.0.1:8760/ui/** and try:
*“Open Calculator and work out 5 + 7 by clicking.”*

## 📌 Notes

- The beta runs on Windows 11 fully. On Linux/macOS the kernel, tools, API and CLI work; Windows-only
  features (UI Automation, virtual cursor, SAPI) report themselves unavailable instead of crashing.
- No keys are bundled. Add your own with `arc secrets set nvidia` or edit `.env`.
- 271 offline tests pass; `ruff` is clean.

---

<div dir="rtl" align="right">

## 🇮🇷 نسخه‌ی بتا ۰.۱۱

**A.R.C (هسته‌ی استدلال خودمختار)** یک ایجنت محلی است که فقط چت نمی‌کند؛ واقعاً روی
کامپیوتر شما کار می‌کند — با یک **موسِ دوم** که کنار موس خودتان برنامه‌ها را اداره می‌کند.

### ⬇️ دانلود

| بسته | حجم | توضیح |
| --- | --- | --- |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.ps1) | ۲.۵ KB | نصب‌کننده‌ی ویندوز |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.sh) | ۵ KB | نصب‌کننده‌ی لینوکس/مک |
| [`arc_kernel-0.11.0b1-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl) | ۲۹۹ KB | چرخ پایتون |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip) | ۱ MB | سورس کامل |

### 🚀 نصب

**ویندوز**
```powershell
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
```

**لینوکس / مک**
```bash
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc
cd arc
bash scripts/install.sh
./.venv/bin/python -m arc serve
```

سپس **http://127.0.0.1:8760/ui/** را باز کنید. کلیدهای مدل داخل بسته نیست؛ با
`arc secrets set nvidia` یا ویرایش `.env` اضافه کنید.

</div>
