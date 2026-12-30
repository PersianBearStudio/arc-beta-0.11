# A.R.C relay — share your model key without exposing it

> Official A.R.C builds already work out of the box: the prebuilt core carries an encrypted
> built-in NVIDIA endpoint (generated at release build time, never in the public source) that is
> only sent to `integrate.api.nvidia.com`. Use this relay when you want the real key to stay on a
> server you control and never touch client machines at all.

A key that ships inside an app (or a public repo) is not a secret. Anyone can read it out of the
binary, the config file, or the traffic — obfuscating or encrypting it in the client only slows
them down, because the client must be able to decrypt it to use it.

The safest way to let other people use **your** model key from **your** app is to keep the key on
a server you control and let the app talk to that server instead:

```mermaid
flowchart LR
    APP["A.R.C app (any user)<br/>holds: relay URL + public client token"] -->|"Authorization: Bearer &lt;client token&gt;"| RELAY["A.R.C relay<br/>holds: NVIDIA_API_KEY (secret)<br/>rate limits per IP + per day"]
    RELAY -->|"Authorization: Bearer &lt;NVIDIA_API_KEY&gt;"| NIM["NVIDIA NIM<br/>integrate.api.nvidia.com/v1"]
```

- **The real key never leaves the relay.** The public repository, the release binaries and the
  installer only ever contain the relay URL and a *public client token*.
- **The client token is revocable.** Change `ARC_CLIENT_TOKEN` on the relay, re-run
  `scripts/configure_relay.py` with the new token, commit, done — the old token stops working.
- **The relay is rate-limited** per IP per minute, per IP per day and globally per day, so one
  person cannot burn the whole budget.
- **A.R.C works with zero configuration for downloaders.** `config/arc.toml` routes `nvidia/…` first
  (for anyone who brings their own `NVIDIA_API_KEY`) and `arc/…` second (the relay, used by everyone
  else automatically — providers without a key are skipped).

## What is secret and what is public

| Value | Where it lives | Public? |
| --- | --- | --- |
| `NVIDIA_API_KEY` (`nvapi-…`) | relay secret / your `.env` (git-ignored) | **never** |
| `ARC_CLIENT_TOKEN` (e.g. `arc_pub_…`) | relay secret + `config/arc.toml` (`api_key` of the `arc` provider) | public app token, revocable |
| Relay URL | `config/arc.toml` (`base_url` of the `arc` provider) | public |

## Option A — Cloudflare Workers (free, recommended)

No server to maintain; the free plan allows 100,000 requests/day and streams SSE natively.

```bash
cd relay/cloudflare
npx wrangler login
npx wrangler kv namespace create ARC_KV     # copy the id into wrangler.toml (uncomment the [[kv_namespaces]] block)
npx wrangler secret put NVIDIA_API_KEY      # paste your real nvapi-... key (never committed)
npx wrangler secret put ARC_CLIENT_TOKEN    # paste a random token: openssl rand -hex 16  (or: arc_pub_ + random)
npx wrangler deploy                         # prints https://arc-relay.<your-subdomain>.workers.dev
```

Then, from the repository root:

```bash
python scripts/configure_relay.py --url https://arc-relay.<your-subdomain>.workers.dev --token <the same ARC_CLIENT_TOKEN>
git add config/arc.toml
git commit -m "config: route through the A.R.C relay"
git push
```

Tune the limits in `relay/cloudflare/wrangler.toml` → `[vars]` (`RATE_PER_MIN`, `DAILY_PER_IP`,
`DAILY_GLOBAL`). Without the KV binding the relay still checks the token, it just skips the limits.

## Option C — one command on a Linux server (VPS)

No Cloudflare account needed — any Linux box with a public IP works. The script installs the
relay into `~/arc-relay`, generates a client token, keeps the NVIDIA key in a `600` env file and
registers a systemd service (or starts it with `nohup` when systemd is unavailable):

```bash
curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install-relay.sh | bash
```

If `NVIDIA_API_KEY` is not already in the environment (or in `~/arc/.env`), export it first:

```bash
export NVIDIA_API_KEY=nvapi-...
curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install-relay.sh | bash
```

It prints the relay URL, the generated client token, the `configure_relay.py` command to run on
your A.R.C machine, and how to manage the service. Options: `--port 8787`, `--token <token>`,
`--no-systemd`, `--uninstall`. Open the port in your firewall (`sudo ufw allow 8787/tcp`) and put
HTTPS in front of it with Caddy (`relay/Caddyfile.example`) for a production URL.

## Option B — your own server (Docker)

```bash
docker build -t arc-relay relay/
docker run -d --name arc-relay --restart unless-stopped -p 8787:8787 \
  -e NVIDIA_API_KEY=nvapi-... \
  -e ARC_CLIENT_TOKEN=arc_pub_... \
  -e ARC_RATE_PER_MIN=20 -e ARC_DAILY_PER_IP=200 -e ARC_DAILY_GLOBAL=2000 \
  arc-relay
```

Without Docker:

```bash
NVIDIA_API_KEY=nvapi-... ARC_CLIENT_TOKEN=arc_pub_... python relay/server.py   # port 8787
```

Put it behind HTTPS (Caddy, nginx + certbot, Cloudflare Tunnel, …) — the app must talk to
`https://your-host/...`. Then run `scripts/configure_relay.py --url https://your-host --token arc_pub_...`
and commit `config/arc.toml`.

Environment variables for `relay/server.py`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `NVIDIA_API_KEY` | — | upstream key (required; never sent to clients) |
| `ARC_CLIENT_TOKEN` | — | token the app must present (required) |
| `ARC_UPSTREAM` | `https://integrate.api.nvidia.com/v1` | upstream OpenAI-compatible base URL |
| `ARC_PORT` | `8787` | port for `python relay/server.py` |
| `ARC_RATE_PER_MIN` | `20` | requests per IP per minute |
| `ARC_DAILY_PER_IP` | `200` | requests per IP per day |
| `ARC_DAILY_GLOBAL` | `2000` | requests across all IPs per day |

## Option D — this Windows PC + Tailscale Funnel (no new account)

If you already run Tailscale on the PC that hosts A.R.C, you can serve the relay from that PC with a
stable HTTPS URL and no extra hosting account:

```powershell
# 1. one-time: enable Funnel for this node (the owner clicks the link Tailscale prints)
tailscale funnel --bg 8787
#    -> https://<machine>.<tailnet>.ts.net   (HTTPS is automatic)

# 2. start the relay (reads data\relay\relay.env, hidden process, waits for /health)
.\scripts\start-relay.ps1            # -Restart to replace, .\scripts\stop-relay.ps1 to stop
```

`data\relay\relay.env` (git-ignored) holds `NVIDIA_API_KEY`, `ARC_CLIENT_TOKEN`, `ARC_PORT` and the
limits. The relay runs as long as the PC and Tailscale are on — the same condition your A.R.C server
already has. Point the app at the public URL with `scripts/configure_relay.py`.

## Verify

```bash
# health (no auth needed, leaks nothing)
curl -s https://arc-relay.<you>.workers.dev/health
# -> {"ok":true,"service":"arc-relay","upstream":"nvidia-nim","configured":true}

# without the token -> 401
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://arc-relay.<you>.workers.dev/v1/chat/completions -d '{}'

# with the token -> streams SSE from NVIDIA
curl -N https://arc-relay.<you>.workers.dev/v1/chat/completions \
  -H "Authorization: Bearer <ARC_CLIENT_TOKEN>" -H "Content-Type: application/json" \
  -d '{"model":"nvidia/nemotron-3.5-lightning-30b-a3b","stream":true,"max_tokens":40,
       "messages":[{"role":"user","content":"say hello in one word"}]}'
```

## How A.R.C uses it

`scripts/configure_relay.py` writes an `arc` provider (a clone of the `nvidia` provider's model
table with `kind = "openai"`, the relay `base_url` and the client token) into `config/arc.toml`
and appends `arc/…` entries to `[routing]`. The Rust core and the Python kernel both read
`config/arc.toml`; each tries routing candidates in order and skips providers with no key, so:

- a user **with** `NVIDIA_API_KEY` in `.env` (or a `[routing]` override in `config/arc.local.toml`)
  talks to NVIDIA directly;
- everyone else falls through to the relay automatically.

## Rotate or revoke the client token

```bash
# Cloudflare
npx wrangler secret put ARC_CLIENT_TOKEN      # enter the new token
# self-hosted: change ARC_CLIENT_TOKEN in the container env and restart
python scripts/configure_relay.py --url <relay> --token <new token>
git add config/arc.toml && git commit -m "config: rotate relay token" && git push
```

---

<div dir="rtl" align="right">

## 🇮🇷 رله‌ی A.R.C — اشتراک کلید مدل بدون افشای آن

کلیدی که داخل اپ (یا ریپوی عمومی) قرار بگیرد دیگر «رمز» نیست: هر کسی می‌تواند آن را از باینری،
فایل کانفیگ یا ترافیک شبکه بیرون بکشد. رمزنگاری یا obfuscation در سمت کلاینت فقط کار را سخت‌تر
می‌کند، چون خود اپ باید بتواند آن را باز کند.

تنها راه امن برای اینکه دیگران از **کلید مدل شما** در **اپ شما** استفاده کنند این است که کلید روی
سروری باشد که خودتان کنترل می‌کنید و اپ به‌جای NVIDIA با آن سرور حرف بزند:

- **کلید واقعی (`NVIDIA_API_KEY`) هیچ‌وقت از رله بیرون نمی‌رود.** ریپوی عمومی، فایل‌های ریلیز و
  نصب‌کننده فقط آدرس رله و یک **توکن عمومی کلاینت** را دارند.
- **توکن کلاینت قابل ابطال است:** با عوض کردن `ARC_CLIENT_TOKEN` روی رله و اجرای دوباره‌ی
  `scripts/configure_relay.py` توکن قبلی از کار می‌افتد.
- **رله محدودیت نرخ دارد:** برای هر IP در دقیقه، برای هر IP در روز و سقف کلی روزانه، تا یک نفر
  نتواند کل بودجه را مصرف کند.
- **برای کاربران عادی بدون تنظیمات کار می‌کند:** `config/arc.toml` اول `nvidia/…` را امتحان
  می‌کند (برای کسی که کلید خودش را در `.env` دارد) و بعد `arc/…` (رله) را؛ ارائه‌دهنده‌ای که کلید
  ندارد خودکار رد می‌شود.

### راه‌اندازی با Cloudflare Workers (رایگان، پیشنهادی)

```bash
cd relay/cloudflare
npx wrangler login
npx wrangler kv namespace create ARC_KV     # شناسه را در wrangler.toml بگذارید (بخش [[kv_namespaces]] را از کامنت دربیاورید)
npx wrangler secret put NVIDIA_API_KEY      # کلید واقعی nvapi-... (هیچ‌وقت commit نمی‌شود)
npx wrangler secret put ARC_CLIENT_TOKEN    # یک توکن تصادفی، مثلاً: openssl rand -hex 16
npx wrangler deploy                         # آدرس https://arc-relay.<subdomain>.workers.dev چاپ می‌شود
```

سپس در ریشه‌ی ریپو:

```bash
python scripts/configure_relay.py --url https://arc-relay.<subdomain>.workers.dev --token <همان ARC_CLIENT_TOKEN>
git add config/arc.toml && git commit -m "config: route through the A.R.C relay" && git push
```

### راه‌اندازی با یک دستور روی سرور لینوکسی (VPS) — بدون نیاز به حساب Cloudflare

هر سرور لینوکسی با IP عمومی کافی است. این اسکریپت رله را در `~/arc-relay` نصب می‌کند، یک توکن
کلاینت می‌سازد، کلید NVIDIA را در یک فایل env با دسترسی `600` نگه می‌دارد و سرویس systemd ثبت
می‌کند (اگر systemd نبود با `nohup` اجرا می‌شود):

```bash
curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install-relay.sh | bash
```

اگر `NVIDIA_API_KEY` در محیط (یا در `~/arc/.env`) نیست، اول export کن:

```bash
export NVIDIA_API_KEY=nvapi-...
curl -fsSL https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install-relay.sh | bash
```

در پایان، آدرس رله، توکن کلاینت، دستور `configure_relay.py` برای اجرا روی دستگاه A.R.C و
دستورهای مدیریت سرویس را چاپ می‌کند. گزینه‌ها: `--port 8787`، `--token <token>`،
`--no-systemd`، `--uninstall`. پورت را در فایروال باز کن (`sudo ufw allow 8787/tcp`) و برای
آدرس نهایی HTTPS را با Caddy جلوی آن بگذار (`relay/Caddyfile.example`).

### راه‌اندازی روی سرور خودتان (Docker)

```bash
docker build -t arc-relay relay/
docker run -d --name arc-relay --restart unless-stopped -p 8787:8787 \
  -e NVIDIA_API_KEY=nvapi-... -e ARC_CLIENT_TOKEN=arc_pub_... arc-relay
```

یا بدون داکر: `NVIDIA_API_KEY=nvapi-... ARC_CLIENT_TOKEN=arc_pub_... python relay/server.py`
(پورت ۸۷۸۷). حتماً پشت HTTPS قرارش دهید (Caddy، nginx، Cloudflare Tunnel و…).

> نسخه‌ی رسمی A.R.C از قبل بدون تنظیم کار می‌کند: هسته‌ی از پیش ساخته‌شده یک endpoint داخلی NVIDIA را به‌صورت رمزشده همراه دارد (در زمان بیلد ساخته می‌شود و در سورس عمومی نیست) که فقط به `integrate.api.nvidia.com` فرستاده می‌شود. از این رله استفاده کن وقتی می‌خواهی کلید واقعی فقط روی سرور تحت کنترل تو بماند و اصلاً به دستگاه کاربران نرسد.

### گزینه D — همین کامپیوتر ویندوزی + Tailscale Funnel (بدون حساب جدید)

اگر Tailscale روی کامپیوتری که A.R.C را اجرا می‌کند نصب است، می‌توانی رله را از همان کامپیوتر با یک
آدرس HTTPS ثابت و بدون هیچ حساب hosting جدیدی سرو کنی:

```powershell
# ۱. یک‌بار: فعال‌کردن Funnel برای این دستگاه (مالک tailnet لینکی را که Tailscale چاپ می‌کند باز می‌کند)
tailscale funnel --bg 8787
#    -> https://<machine>.<tailnet>.ts.net   (HTTPS خودکار است)

# ۲. اجرای رله (از data\relay\relay.env می‌خواند، مخفی اجرا می‌شود، منتظر /health می‌ماند)
.\scripts\start-relay.ps1            # برای جایگزینی: -Restart · برای توقف: .\scripts\stop-relay.ps1
```

فایل `data\relay\relay.env` (git-ignored) شامل `NVIDIA_API_KEY`، `ARC_CLIENT_TOKEN`، `ARC_PORT` و
محدودیت‌هاست. رله تا وقتی کامپیوتر و Tailscale روشن باشند کار می‌کند — همان شرطی که سرور A.R.C خودت
هم دارد. با `scripts/configure_relay.py` اپ را به آدرس عمومی وصل کن.

### تست سریع

```bash
curl -s https://arc-relay.<you>.workers.dev/health
# بدون توکن -> 401
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://arc-relay.<you>.workers.dev/v1/chat/completions -d '{}'
# با توکن -> پاسخ استریم SSE از NVIDIA
curl -N https://arc-relay.<you>.workers.dev/v1/chat/completions \
  -H "Authorization: Bearer <ARC_CLIENT_TOKEN>" -H "Content-Type: application/json" \
  -d '{"model":"nvidia/nemotron-3.5-lightning-30b-a3b","stream":true,"max_tokens":40,
       "messages":[{"role":"user","content":"say hello in one word"}]}'
```

</div>
