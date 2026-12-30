// A.R.C relay — Cloudflare Worker edition.
//
// The app talks to this Worker with a *public client token*. The Worker holds the
// real NVIDIA_API_KEY as a secret and forwards /v1/* requests to NVIDIA NIM,
// streaming SSE responses straight back. The upstream key never leaves the Worker.
//
// Secrets (set with `npx wrangler secret put <NAME>`):
//   NVIDIA_API_KEY    your real upstream key
//   ARC_CLIENT_TOKEN  the public token the app must present
//
// Vars (wrangler.toml [vars]):
//   UPSTREAM          https://integrate.api.nvidia.com/v1
//   RATE_PER_MIN      20     requests per IP per minute
//   DAILY_PER_IP      200    requests per IP per day
//   DAILY_GLOBAL      2000   requests across everyone per day
//
// Optional KV binding (ARC_KV) enables the rate limits; without it only the token
// check runs.

const DEFAULT_UPSTREAM = "https://integrate.api.nvidia.com/v1";

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-methods": "GET, POST, OPTIONS",
  "access-control-allow-headers": "authorization, content-type, accept, x-arc-token",
  "access-control-max-age": "86400",
};

function json(body, status = 200, extra = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", ...CORS, ...extra },
  });
}

function error(message, status, type = "relay_error", extra = {}) {
  return json({ error: { message, type } }, status, extra);
}

function safeEqual(a, b) {
  const enc = new TextEncoder();
  const x = enc.encode(String(a));
  const y = enc.encode(String(b));
  if (x.length !== y.length) return false;
  let diff = 0;
  for (let i = 0; i < x.length; i += 1) diff |= x[i] ^ y[i];
  return diff === 0;
}

function intVar(env, key, fallback) {
  const value = parseInt(env[key], 10);
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

async function underLimit(kv, key, ttlSeconds, limit) {
  if (!kv) return true;
  const current = parseInt((await kv.get(key)) || "0", 10) || 0;
  if (current >= limit) return false;
  await kv.put(key, String(current + 1), { expirationTtl: Math.max(120, ttlSeconds) });
  return true;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });

    if (url.pathname === "/" || url.pathname === "/health") {
      const configured = Boolean((env.ARC_CLIENT_TOKEN || "").trim() && (env.NVIDIA_API_KEY || "").trim());
      return json({ ok: true, service: "arc-relay", upstream: "nvidia-nim", configured });
    }

    const expected = (env.ARC_CLIENT_TOKEN || "").trim();
    const upstreamKey = (env.NVIDIA_API_KEY || "").trim();
    if (!expected || !upstreamKey) {
      return error("the relay is not configured on the server", 503, "relay_not_configured");
    }

    const auth = request.headers.get("authorization") || "";
    const presented = auth.toLowerCase().startsWith("bearer ")
      ? auth.slice(7).trim()
      : (request.headers.get("x-arc-token") || "").trim();
    if (!safeEqual(presented, expected)) return error("invalid relay token", 401, "auth_error");

    if (!url.pathname.startsWith("/v1/")) return error("not found", 404, "not_found");

    const ip = request.headers.get("cf-connecting-ip") || "unknown";
    const minute = Math.floor(Date.now() / 60000);
    const day = new Date().toISOString().slice(0, 10);
    const perMin = intVar(env, "RATE_PER_MIN", 20);
    const perIpDay = intVar(env, "DAILY_PER_IP", 200);
    const globalDay = intVar(env, "DAILY_GLOBAL", 2000);
    const kv = env.ARC_KV;
    if (kv) {
      if (!(await underLimit(kv, `g:${day}`, 172800, globalDay))) {
        return error("the shared relay has reached its daily budget — try again tomorrow", 429, "rate_limit_exceeded", { "retry-after": "3600" });
      }
      if (!(await underLimit(kv, `d:${day}:${ip}`, 172800, perIpDay))) {
        return error("daily limit reached for this address — try again tomorrow", 429, "rate_limit_exceeded", { "retry-after": "3600" });
      }
      if (!(await underLimit(kv, `m:${minute}:${ip}`, 180, perMin))) {
        return error("too many requests from this address — slow down and try again shortly", 429, "rate_limit_exceeded", { "retry-after": "60" });
      }
    }

    const upstreamBase = (env.UPSTREAM || DEFAULT_UPSTREAM).replace(/\/+$/, "");
    const target = upstreamBase + url.pathname.replace(/^\/v1/, "") + url.search;
    const headers = new Headers();
    headers.set("authorization", `Bearer ${upstreamKey}`);
    headers.set("content-type", request.headers.get("content-type") || "application/json");
    headers.set("accept", request.headers.get("accept") || "*/*");
    headers.set("user-agent", "ARC-relay/0.11");

    let upstream;
    try {
      upstream = await fetch(target, {
        method: request.method,
        headers,
        body: request.method === "POST" ? request.body : undefined,
      });
    } catch {
      return error("upstream request failed", 502, "upstream_unavailable");
    }

    const contentType = upstream.headers.get("content-type") || "application/json";
    const outHeaders = new Headers();
    outHeaders.set("content-type", contentType);
    outHeaders.set("cache-control", "no-cache");
    for (const [key, value] of Object.entries(CORS)) outHeaders.set(key, value);
    if (contentType.includes("text/event-stream")) outHeaders.set("x-accel-buffering", "no");

    return new Response(upstream.body, { status: upstream.status, headers: outHeaders });
  },
};
