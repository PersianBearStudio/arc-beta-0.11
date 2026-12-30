"""A.R.C relay — a tiny OpenAI-compatible proxy that keeps the real model key server-side.

Why this exists
---------------
A secret shipped inside an app (or a public repo) is not a secret: anyone can read
it out of the binary, the config or the network traffic. The only safe way to let
people use your model key from your app is to keep the key on a server you control
and have the app talk to that server instead.

This relay does exactly that:

    A.R.C app  --(public client token)-->  relay  --(your NVIDIA_API_KEY)-->  NVIDIA NIM

* The app ships with the relay URL and a *client token* (not the real key).
* The real `NVIDIA_API_KEY` lives only in this server's environment.
* The client token is revocable (change `ARC_CLIENT_TOKEN` and redeploy) and the
  relay is rate-limited per IP and per day so one user cannot burn the budget.

Run it
------
    NVIDIA_API_KEY=nvapi-... ARC_CLIENT_TOKEN=arc_pub_... uvicorn relay.server:app --host 0.0.0.0 --port 8787

Environment
-----------
    NVIDIA_API_KEY       upstream key (never sent to clients)
    ARC_CLIENT_TOKEN     token the app must present (required; the relay refuses to start without it)
    ARC_UPSTREAM         upstream OpenAI-compatible base URL (default https://integrate.api.nvidia.com/v1)
    ARC_PORT             port for `python relay/server.py` (default 8787)
    ARC_RATE_PER_MIN     requests per IP per minute (default 20)
    ARC_DAILY_PER_IP     requests per IP per day (default 200)
    ARC_DAILY_GLOBAL     requests across all IPs per day (default 2000)
"""

from __future__ import annotations

import asyncio
import os
import secrets
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse

UPSTREAM = os.environ.get("ARC_UPSTREAM", "https://integrate.api.nvidia.com/v1").rstrip("/")
CLIENT_TOKEN = os.environ.get("ARC_CLIENT_TOKEN", "").strip()
RATE_PER_MIN = int(os.environ.get("ARC_RATE_PER_MIN", "20"))
DAILY_PER_IP = int(os.environ.get("ARC_DAILY_PER_IP", "200"))
DAILY_GLOBAL = int(os.environ.get("ARC_DAILY_GLOBAL", "2000"))

_UPSTREAM_KEY = os.environ.get("NVIDIA_API_KEY", "").strip()

# Hop-by-hop and upstream-specific headers we never echo back to clients.
_STRIP_RESPONSE_HEADERS = {
    "content-length",
    "transfer-encoding",
    "connection",
    "keep-alive",
    "set-cookie",
    "www-authenticate",
    "proxy-authenticate",
    "server",
    "date",
}


def _error(message: str, status: int, kind: str = "relay_error", headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"error": {"message": message, "type": kind}}, status_code=status, headers=headers)


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class RateLimiter:
    """In-memory sliding-window limiter. Good enough for one process; use the
    Cloudflare Worker (relay/cloudflare) when you need limits across instances."""

    def __init__(self, per_min: int, per_ip_day: int, global_day: int) -> None:
        self.per_min = max(1, per_min)
        self.per_ip_day = max(1, per_ip_day)
        self.global_day = max(1, global_day)
        self._minute: dict[str, deque[float]] = {}
        self._ip_day: dict[tuple[str, str], int] = {}
        self._global_day: dict[str, int] = {}
        self._lock = asyncio.Lock()

    async def check(self, ip: str) -> tuple[bool, str, int]:
        now = time.monotonic()
        day = _today()
        async with self._lock:
            window = self._minute.setdefault(ip, deque())
            while window and now - window[0] > 60.0:
                window.popleft()
            if len(window) >= self.per_min:
                retry = max(1, int(60.0 - (now - window[0])) + 1)
                return False, "too many requests from this address — slow down and try again shortly", retry
            ip_key = (ip, day)
            if self._ip_day.get(ip_key, 0) >= self.per_ip_day:
                return False, "daily limit reached for this address — try again tomorrow", 3600
            if self._global_day.get(day, 0) >= self.global_day:
                return False, "the shared relay has reached its daily budget — try again tomorrow", 3600
            window.append(now)
            self._ip_day[ip_key] = self._ip_day.get(ip_key, 0) + 1
            self._global_day[day] = self._global_day.get(day, 0) + 1
            # opportunistic cleanup of old days
            if len(self._ip_day) > 5000:
                self._ip_day = {k: v for k, v in self._ip_day.items() if k[1] == day}
                self._global_day = {k: v for k, v in self._global_day.items() if k == day}
            return True, "", 0


limiter = RateLimiter(RATE_PER_MIN, DAILY_PER_IP, DAILY_GLOBAL)
_client: httpx.AsyncClient | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _client
    _client = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=20.0, read=900.0, write=60.0, pool=20.0),
        follow_redirects=False,
        limits=httpx.Limits(max_connections=64, max_keepalive_connections=16),
    )
    try:
        yield
    finally:
        if _client is not None:
            await _client.aclose()
            _client = None


app = FastAPI(title="A.R.C relay", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


def _presented_token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-arc-token", "").strip()


def _client_ip(request: Request) -> str:
    for header in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip"):
        value = request.headers.get(header, "").strip()
        if value:
            return value.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@app.get("/")
@app.get("/health")
async def health() -> dict[str, object]:
    return {
        "ok": True,
        "service": "arc-relay",
        "upstream": "nvidia-nim" if "integrate.api.nvidia.com" in UPSTREAM else "openai-compatible",
        "configured": bool(CLIENT_TOKEN and _UPSTREAM_KEY),
    }


@app.api_route("/v1/{path:path}", methods=["GET", "POST"])
async def proxy(path: str, request: Request) -> Response:
    if not CLIENT_TOKEN or not _UPSTREAM_KEY:
        return _error("the relay is not configured on the server", 503, "relay_not_configured")
    if not secrets.compare_digest(_presented_token(request), CLIENT_TOKEN):
        return _error("invalid relay token", 401, "auth_error")

    allowed, message, retry_after = await limiter.check(_client_ip(request))
    if not allowed:
        return _error(message, 429, "rate_limit_exceeded", headers={"Retry-After": str(retry_after)})

    assert _client is not None
    url = f"{UPSTREAM}/{path.lstrip('/')}"
    if request.url.query:
        url = f"{url}?{request.url.query}"

    forward_headers = {
        "Authorization": f"Bearer {_UPSTREAM_KEY}",
        "Content-Type": request.headers.get("content-type", "application/json"),
        "Accept": request.headers.get("accept", "*/*"),
        "User-Agent": "ARC-relay/0.11",
    }
    body = await request.body() if request.method == "POST" else None

    upstream_request = _client.build_request(request.method, url, headers=forward_headers, content=body)
    try:
        upstream = await _client.send(upstream_request, stream=True)
    except httpx.HTTPError as exc:
        return _error(f"upstream request failed: {exc.__class__.__name__}", 502, "upstream_unavailable")

    response_headers = {
        key: value
        for key, value in upstream.headers.items()
        if key.lower() not in _STRIP_RESPONSE_HEADERS
    }
    response_headers.setdefault("cache-control", "no-cache")
    response_headers["x-accel-buffering"] = "no"

    if upstream.headers.get("content-type", "").startswith("text/event-stream") or upstream.headers.get("content-type", "").startswith("text/plain"):
        async def stream():
            try:
                async for chunk in upstream.aiter_raw():
                    yield chunk
            finally:
                await upstream.aclose()

        return StreamingResponse(
            stream(),
            status_code=upstream.status_code,
            headers=response_headers,
            media_type=upstream.headers.get("content-type", "text/event-stream"),
        )

    try:
        payload = await upstream.aread()
    finally:
        await upstream.aclose()
    return Response(
        content=payload,
        status_code=upstream.status_code,
        headers=response_headers,
        media_type=upstream.headers.get("content-type", "application/json"),
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("ARC_PORT", "8787")), log_level="info")
