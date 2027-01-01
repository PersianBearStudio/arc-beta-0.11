# Public link for the A.R.C UI

Put the A.R.C UI on a public HTTPS address (for example `https://arc-remote.<you>.workers.dev/ui/?token=…`)
so you can drive the agent on this computer from a phone or another machine.

```mermaid
flowchart LR
    BROWSER["Phone / laptop browser<br/>https://arc-remote.…workers.dev"] -->|HTTPS + WebSocket| WORKER["Cloudflare Worker + Durable Object<br/>(worker.js)"]
    WORKER -->|outbound WebSocket| CONNECTOR["Local connector<br/>connector.mjs"]
    CONNECTOR -->|127.0.0.1:8760| ARC["A.R.C server<br/>(access token enforced)"]
```

- **No port forwarding, no admin rights.** The connector dials out to Cloudflare; nothing listens on the public internet.
- **The access token stays mandatory.** Requests arrive with the public `Host`, so A.R.C's middleware still demands
  `?token=<ARC_ACCESS_TOKEN>` (which sets the `arc_token` cookie), `X-ARC-Token` or `Authorization: Bearer`.
  Anyone without the token gets `401`, including on `/ws`.
- **Streaming works.** SSE responses stream chunk by chunk and the `/ws` and `/ws/voice` WebSockets are proxied
  through the same tunnel.
- **Nothing secret is committed.** `TUNNEL_KEY` is a Cloudflare Worker secret; `data/tunnel.env` (worker URL + key)
  and `.env` (access token) are git-ignored.

## One-time setup

Requirements: Node.js 20+, a free Cloudflare account, and `ARC_ACCESS_TOKEN` set in `.env`
(see the Security section of the main README).

```powershell
cd scripts\public-tunnel
npm install
npx wrangler login
$key = node -e "console.log(require('crypto').randomBytes(24).toString('hex'))"
$key | npx wrangler secret put TUNNEL_KEY
npx wrangler deploy            # prints https://arc-remote.<subdomain>.workers.dev
```

Then create `data\tunnel.env` in the repository root (git-ignored):

```ini
ARC_TUNNEL_URL=wss://arc-remote.<subdomain>.workers.dev/__tunnel/connect
ARC_TUNNEL_KEY=<the same key you put in TUNNEL_KEY>
```

## Everyday use

```powershell
.\scripts\public-tunnel\start-public.ps1       # starts A.R.C (if needed), starts the connector, prints the public link
.\scripts\public-tunnel\stop-public.ps1        # takes the public link offline
```

`start-public.ps1` prints `Public link: https://…/ui/?token=…`; open it once on any device and the
`arc_token` cookie keeps that browser signed in for a week.

## Notes

- The connector reconnects automatically with backoff, and a ping every 25 s keeps the Durable Object
  WebSocket alive. If the PC sleeps or reboots, run `start-public.ps1` again — or drop a shortcut to
  `powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File D:\arc\scripts\public-tunnel\start-public.ps1`
  into `shell:startup` to bring A.R.C and the link back at every sign-in.
- To rotate the tunnel key: `npx wrangler secret put TUNNEL_KEY` with a new value, update `data\tunnel.env`,
  then `start-public.ps1 -Restart`.
- To rotate the access token: change `ARC_ACCESS_TOKEN` in `.env`, restart A.R.C, and share the new link.
- The public link grants full control of this computer while it is open. Keep it private and run
  `stop-public.ps1` when you do not need remote access.

---

## خلاصه‌ی فارسی

با این پوشه می‌شود UI برنامه را روی یک لینک عمومی HTTPS (روی Cloudflare Workers) باز کرد تا از موبایل یا هر کامپیوتر
دیگری ایجنت همین سیستم را کنترل کرد. کانکتور محلی از داخل به Cloudflare وصل می‌شود؛ نه port forwarding لازم است نه
دسترسی ادمین. احراز هویت A.R.C همچنان برقرار است و لینک باید `?token=<ARC_ACCESS_TOKEN>` را همراه داشته باشد.
راه‌اندازی یک‌باره در بخش بالا آمده و استفاده‌ی روزمره با `scripts\public-tunnel\start-public.ps1` است.
