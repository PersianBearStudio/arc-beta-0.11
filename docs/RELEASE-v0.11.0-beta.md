<p align="center">
  <img src="https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/docs/branding/banner.png" alt="A.R.C" width="100%" />
</p>

<h1 align="center">A.R.C <code>beta 0.11</code></h1>
<p align="center"><b>Autonomous Reasoning Core</b> â€” a local-first agent that actually operates your computer.</p>

---

## âœ¨ Highlights

- ðŸ–± **Virtual cursor (computer use)** â€” a separate, click-through pointer that glides across your
  desktop, tilts toward its motion, and acts through UI Automation. Your own mouse keeps working.
- âŒ¨ **Real input layer** â€” a `computer` tool built on `SendInput`: click, double/right-click, drag,
  wheel, Unicode typing and key chords (`ctrl+s`, `alt+f4`). Works on canvases and games too.
- ðŸ§  **Streaming + live "thinking" panel** â€” you see what it is doing, step by step, with the exact
  tool arguments, then the answer types itself out.
- ðŸ‘ **Vision** â€” screen capture, UI trees, OCR and a vision model (`screen_describe`).
- ðŸ›  **56 tools** â€” files, shell, persistent PowerShell, web, browser, UI automation, input, coding,
  memory, scheduling.
- ðŸ—£ **Voice** â€” Whisper in, neural Persian/English out, wake word.
- â° **Proactive scheduler** â€” interval / daily / once / folder-watch with notifications.
- ðŸŒ **Bilingual** â€” Persian and English are first-class.

## â¬‡ï¸ Download

| Package | Size | SHA-256 |
| --- | --- | --- |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.ps1) â€” Windows installer | 2.6 KB | `3d3436d4â€¦e679fcb0ea867e4fc4565d8` |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.sh) â€” Linux/macOS installer | 5.0 KB | `30463429â€¦b35201d29007fb7c862094e9` |
| [`arc_kernel-0.11.0b1-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl) â€” wheel | 299 KB | `05c679cbâ€¦339bcecc754d6ccc1` |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip) | 1.0 MB | `66ad6a65â€¦40b874ad379b246f6551b2f` |
| [`arc-beta-0.11-source.tar.gz`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.tar.gz) | 0.9 MB | `0d42d7a1â€¦9a2e314038bda74b97653862` |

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

## ðŸš€ Install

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
*â€œOpen Calculator and work out 5 + 7 by clicking.â€*

## ðŸ“Œ Notes

- The beta runs on Windows 11 fully. On Linux/macOS the kernel, tools, API and CLI work; Windows-only
  features (UI Automation, virtual cursor, SAPI) report themselves unavailable instead of crashing.
- No keys are bundled. Add your own with `arc secrets set nvidia` or edit `.env`.
- 271 offline tests pass; `ruff` is clean.

---

<div dir="rtl" align="right">

## ðŸ‡®ðŸ‡· Ù†Ø³Ø®Ù‡â€ŒÛŒ Ø¨ØªØ§ Û°.Û±Û±

**A.R.C (Ù‡Ø³ØªÙ‡â€ŒÛŒ Ø§Ø³ØªØ¯Ù„Ø§Ù„ Ø®ÙˆØ¯Ù…Ø®ØªØ§Ø±)** ÛŒÚ© Ø§ÛŒØ¬Ù†Øª Ù…Ø­Ù„ÛŒ Ø§Ø³Øª Ú©Ù‡ ÙÙ‚Ø· Ú†Øª Ù†Ù…ÛŒâ€ŒÚ©Ù†Ø¯Ø› ÙˆØ§Ù‚Ø¹Ø§Ù‹ Ø±ÙˆÛŒ
Ú©Ø§Ù…Ù¾ÛŒÙˆØªØ± Ø´Ù…Ø§ Ú©Ø§Ø± Ù…ÛŒâ€ŒÚ©Ù†Ø¯ â€” Ø¨Ø§ ÛŒÚ© **Ù…ÙˆØ³Ù Ø¯ÙˆÙ…** Ú©Ù‡ Ú©Ù†Ø§Ø± Ù…ÙˆØ³ Ø®ÙˆØ¯ØªØ§Ù† Ø¨Ø±Ù†Ø§Ù…Ù‡â€ŒÙ‡Ø§ Ø±Ø§ Ø§Ø¯Ø§Ø±Ù‡ Ù…ÛŒâ€ŒÚ©Ù†Ø¯.

### â¬‡ï¸ Ø¯Ø§Ù†Ù„ÙˆØ¯

| Ø¨Ø³ØªÙ‡ | Ø­Ø¬Ù… | ØªÙˆØ¶ÛŒØ­ |
| --- | --- | --- |
| [`install.ps1`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.ps1) | Û².Ûµ KB | Ù†ØµØ¨â€ŒÚ©Ù†Ù†Ø¯Ù‡â€ŒÛŒ ÙˆÛŒÙ†Ø¯ÙˆØ² |
| [`install.sh`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/install.sh) | Ûµ KB | Ù†ØµØ¨â€ŒÚ©Ù†Ù†Ø¯Ù‡â€ŒÛŒ Ù„ÛŒÙ†ÙˆÚ©Ø³/Ù…Ú© |
| [`arc_kernel-0.11.0b1-py3-none-any.whl`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc_kernel-0.11.0b1-py3-none-any.whl) | Û²Û¹Û¹ KB | Ú†Ø±Ø® Ù¾Ø§ÛŒØªÙˆÙ† |
| [`arc-beta-0.11-source.zip`](https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta/arc-beta-0.11-source.zip) | Û± MB | Ø³ÙˆØ±Ø³ Ú©Ø§Ù…Ù„ |

### ðŸš€ Ù†ØµØ¨

**ÙˆÛŒÙ†Ø¯ÙˆØ²**
```powershell
irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
```

**Ù„ÛŒÙ†ÙˆÚ©Ø³ / Ù…Ú©**
```bash
git clone https://github.com/PersianBearStudio/arc-beta-0.11.git arc
cd arc
bash scripts/install.sh
./.venv/bin/python -m arc serve
```

Ø³Ù¾Ø³ **http://127.0.0.1:8760/ui/** Ø±Ø§ Ø¨Ø§Ø² Ú©Ù†ÛŒØ¯. Ú©Ù„ÛŒØ¯Ù‡Ø§ÛŒ Ù…Ø¯Ù„ Ø¯Ø§Ø®Ù„ Ø¨Ø³ØªÙ‡ Ù†ÛŒØ³ØªØ› Ø¨Ø§
`arc secrets set nvidia` ÛŒØ§ ÙˆÛŒØ±Ø§ÛŒØ´ `.env` Ø§Ø¶Ø§ÙÙ‡ Ú©Ù†ÛŒØ¯.

</div>
