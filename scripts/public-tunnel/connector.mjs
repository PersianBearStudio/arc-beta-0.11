import http from "node:http";
import WebSocket from "ws";

const WORKER_URL = process.env.ARC_TUNNEL_URL || "";
const KEY = process.env.ARC_TUNNEL_KEY || "";
const LOCAL_HOST = "127.0.0.1";
const LOCAL_PORT = Number(process.env.ARC_LOCAL_PORT || 8760);
const CHUNK = 192 * 1024;

if (!WORKER_URL || !KEY) {
  console.error("ARC_TUNNEL_URL and ARC_TUNNEL_KEY are required");
  process.exit(1);
}

const HOP_REQUEST = new Set([
  "connection", "keep-alive", "transfer-encoding", "content-length", "accept-encoding",
  "upgrade", "sec-websocket-key", "sec-websocket-version", "sec-websocket-extensions",
  "sec-websocket-protocol", "cf-connecting-ip", "cf-ipcountry", "cf-ray", "cf-visitor",
  "cdn-loop",
]);

const HOP_RESPONSE = new Set(["connection", "keep-alive", "transfer-encoding", "content-length"]);

let control = null;
let pingTimer = null;
let reconnectDelay = 1000;
const httpPending = new Map();
const wsPending = new Map();

function log(...args) {
  console.log(new Date().toISOString(), ...args);
}

function send(msg) {
  if (control && control.readyState === WebSocket.OPEN) {
    control.send(JSON.stringify(msg));
  }
}

function forwardHeaders(pairs, extraSkip) {
  const out = {};
  for (const [k, v] of pairs) {
    const lk = k.toLowerCase();
    if (HOP_REQUEST.has(lk) || (extraSkip && extraSkip.has(lk))) continue;
    out[k] = v;
  }
  return out;
}

function startHttp(id, entry) {
  const body = Buffer.concat(entry.chunks);
  const headers = forwardHeaders(entry.headers, new Set(["host"]));
  const host = entry.headers.find(([k]) => k.toLowerCase() === "host")?.[1];
  if (host) headers["Host"] = host;
  headers["accept-encoding"] = "identity";
  if (body.length || !["GET", "HEAD"].includes(entry.method)) {
    headers["content-length"] = String(body.length);
  }
  const req = http.request(
    { host: LOCAL_HOST, port: LOCAL_PORT, method: entry.method, path: entry.path, headers, setHost: false },
    (res) => {
      const outHeaders = [];
      for (let i = 0; i < res.rawHeaders.length; i += 2) {
        const k = res.rawHeaders[i];
        const v = res.rawHeaders[i + 1];
        if (HOP_RESPONSE.has(k.toLowerCase())) continue;
        outHeaders.push([k, v]);
      }
      send({ t: "res", id, status: res.statusCode, headers: outHeaders });
      res.on("data", (chunk) => {
        for (let off = 0; off < chunk.length; off += CHUNK) {
          send({ t: "chunk", id, data: chunk.subarray(off, off + CHUNK).toString("base64") });
        }
      });
      res.on("end", () => {
        send({ t: "end", id });
      });
      res.on("error", (err) => {
        send({ t: "abort", id, message: err.message });
      });
    },
  );
  entry.req = req;
  req.on("error", (err) => {
    send({ t: "abort", id, message: err.message });
  });
  if (body.length) req.write(body);
  req.end();
}

function openLocalWs(m) {
  const id = m.id;
  const headers = forwardHeaders(m.headers, new Set(["host"]));
  const host = m.headers.find(([k]) => k.toLowerCase() === "host")?.[1];
  headers["Host"] = host || `${LOCAL_HOST}:${LOCAL_PORT}`;
  const local = new WebSocket(`ws://${LOCAL_HOST}:${LOCAL_PORT}${m.path}`, {
    headers,
    handshakeTimeout: 15000,
  });
  wsPending.set(id, local);
  local.on("open", () => send({ t: "wsopen", id, ok: true }));
  local.on("message", (data, isBinary) => {
    if (isBinary) {
      const buf = Buffer.isBuffer(data) ? data : Buffer.from(data);
      for (let off = 0; off < buf.length; off += CHUNK) {
        send({ t: "wsbin", id, data: buf.subarray(off, off + CHUNK).toString("base64") });
      }
    } else {
      send({ t: "wsmsg", id, data: data.toString() });
    }
  });
  local.on("close", (code, reason) => {
    wsPending.delete(id);
    send({ t: "wsclose", id, code: code || 1000, reason: reason ? reason.toString() : "" });
  });
  local.on("error", (err) => {
    wsPending.delete(id);
    send({ t: "wsopen", id, ok: false, message: err.message });
  });
  local.on("unexpected-response", (req, res) => {
    wsPending.delete(id);
    req.destroy();
    send({ t: "wsopen", id, ok: false, message: `HTTP ${res.statusCode}` });
  });
}

function handle(m) {
  switch (m.t) {
    case "ping":
      send({ t: "pong" });
      break;
    case "req":
      httpPending.set(m.id, { method: m.method, path: m.path, headers: m.headers, chunks: [] });
      break;
    case "reqbody": {
      const entry = httpPending.get(m.id);
      if (entry) entry.chunks.push(Buffer.from(m.data, "base64"));
      break;
    }
    case "reqend": {
      const entry = httpPending.get(m.id);
      if (entry) startHttp(m.id, entry);
      break;
    }
    case "abort": {
      const entry = httpPending.get(m.id);
      if (entry?.req) entry.req.destroy();
      httpPending.delete(m.id);
      break;
    }
    case "wsopen":
      openLocalWs(m);
      break;
    case "wsmsg": {
      const ws = wsPending.get(m.id);
      if (ws && ws.readyState === WebSocket.OPEN) ws.send(m.data);
      break;
    }
    case "wsbin": {
      const ws = wsPending.get(m.id);
      if (ws && ws.readyState === WebSocket.OPEN) ws.send(Buffer.from(m.data, "base64"));
      break;
    }
    case "wsclose": {
      const ws = wsPending.get(m.id);
      if (ws) {
        wsPending.delete(m.id);
        try {
          ws.close(m.code || 1000, (m.reason || "").slice(0, 120));
        } catch {}
      }
      break;
    }
    default:
      break;
  }
}

function cleanup() {
  for (const [id, entry] of [...httpPending.entries()]) {
    if (entry.req) entry.req.destroy();
    httpPending.delete(id);
  }
  for (const [id, ws] of [...wsPending.entries()]) {
    wsPending.delete(id);
    try {
      ws.terminate();
    } catch {}
  }
}

function connect() {
  const ws = new WebSocket(WORKER_URL, {
    headers: { "x-tunnel-key": KEY },
    handshakeTimeout: 20000,
  });
  control = ws;
  ws.on("open", () => {
    reconnectDelay = 1000;
    log("tunnel connected", WORKER_URL);
    ws.send(JSON.stringify({ t: "hello" }));
    clearInterval(pingTimer);
    pingTimer = setInterval(() => send({ t: "ping" }), 25000);
  });
  ws.on("message", (data, isBinary) => {
    if (isBinary) return;
    let m;
    try {
      m = JSON.parse(data.toString());
    } catch {
      return;
    }
    handle(m);
  });
  ws.on("close", () => {
    clearInterval(pingTimer);
    if (control === ws) control = null;
    cleanup();
    log("tunnel disconnected, retrying in", reconnectDelay, "ms");
    setTimeout(connect, reconnectDelay);
    reconnectDelay = Math.min(Math.round(reconnectDelay * 1.6), 15000);
  });
  ws.on("error", (err) => {
    log("tunnel error:", err.message);
  });
}

process.on("SIGINT", () => process.exit(0));
process.on("SIGTERM", () => process.exit(0));

connect();
