import { DurableObject } from "cloudflare:workers";

const CHUNK = 192 * 1024;

function b64encode(bytes) {
  let s = "";
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    s += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
  }
  return btoa(s);
}

function b64decode(str) {
  const bin = atob(str);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export default {
  async fetch(request, env) {
    const id = env.TUNNEL.idFromName("arc");
    return env.TUNNEL.get(id).fetch(request);
  },
};

export class Tunnel extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.conn = null;
    this.pending = new Map();
    this.nextId = 1;
  }

  send(msg) {
    if (this.conn && this.conn.readyState === 1) this.conn.send(JSON.stringify(msg));
  }

  async fetch(request) {
    const url = new URL(request.url);
    if (url.pathname === "/__tunnel/connect") {
      const key = request.headers.get("x-tunnel-key") || "";
      if (!this.env.TUNNEL_KEY || key !== this.env.TUNNEL_KEY) {
        return new Response("forbidden", { status: 403 });
      }
      if ((request.headers.get("Upgrade") || "").toLowerCase() !== "websocket") {
        return new Response("upgrade required", { status: 426 });
      }
      const pair = new WebSocketPair();
      const [client, server] = Object.values(pair);
      server.accept();
      if (this.conn && this.conn !== server) {
        try {
          this.conn.close(1012, "replaced");
        } catch {}
      }
      this.conn = server;
      this.failAll("connector reconnected");
      server.addEventListener("message", (ev) => {
        try {
          this.onMessage(ev.data);
        } catch {}
      });
      server.addEventListener("close", () => {
        if (this.conn === server) {
          this.conn = null;
          this.failAll("connector disconnected");
        }
      });
      server.addEventListener("error", () => {
        if (this.conn === server) {
          this.conn = null;
          this.failAll("connector error");
        }
      });
      return new Response(null, { status: 101, webSocket: client });
    }
    if (!this.conn) {
      return new Response("A.R.C tunnel connector is offline", {
        status: 503,
        headers: { "content-type": "text/plain; charset=utf-8" },
      });
    }
    if ((request.headers.get("Upgrade") || "").toLowerCase() === "websocket") {
      return this.proxyWebSocket(request);
    }
    return this.proxyHttp(request);
  }

  failAll(reason) {
    for (const [id, p] of [...this.pending.entries()]) {
      if (p.kind === "http") {
        if (!p.resolved) {
          p.resolved = true;
          try {
            p.resolve({ error: reason });
          } catch {}
        } else {
          try {
            p.controller.error(new Error(reason));
          } catch {}
        }
      } else if (p.kind === "ws") {
        try {
          p.server.close(1011, reason.slice(0, 100));
        } catch {}
      }
      this.pending.delete(id);
    }
  }

  onMessage(raw) {
    let m;
    try {
      m = JSON.parse(raw);
    } catch {
      return;
    }
    if (m.t === "ping") {
      this.send({ t: "pong" });
      return;
    }
    if (m.t === "pong" || m.t === "hello") return;
    const p = this.pending.get(m.id);
    if (!p) return;
    if (p.kind === "http") {
      if (m.t === "res") {
        p.resolved = true;
        p.resolve({ status: m.status, headers: m.headers });
      } else if (m.t === "chunk") {
        try {
          p.controller.enqueue(b64decode(m.data));
        } catch {}
      } else if (m.t === "end") {
        try {
          p.controller.close();
        } catch {}
        this.pending.delete(m.id);
      } else if (m.t === "abort") {
        if (!p.resolved) {
          p.resolved = true;
          p.resolve({ error: m.message || "origin error" });
        } else {
          try {
            p.controller.error(new Error(m.message || "origin error"));
          } catch {}
        }
        this.pending.delete(m.id);
      }
    } else if (p.kind === "ws") {
      if (m.t === "wsopen") {
        p.resolve(m);
        if (!m.ok) {
          try {
            p.server.close(1008, (m.message || "denied").slice(0, 120));
          } catch {}
          this.pending.delete(m.id);
        }
      } else if (m.t === "wsmsg") {
        try {
          p.server.send(m.data);
        } catch {}
      } else if (m.t === "wsbin") {
        try {
          p.server.send(b64decode(m.data));
        } catch {}
      } else if (m.t === "wsclose") {
        try {
          p.server.close(m.code || 1000, (m.reason || "").slice(0, 120));
        } catch {}
        this.pending.delete(m.id);
      }
    }
  }

  async proxyHttp(request) {
    const id = this.nextId++;
    const url = new URL(request.url);
    const headers = [];
    for (const [k, v] of request.headers) headers.push([k, v]);
    const body = new Uint8Array(await request.arrayBuffer());
    let controller;
    const stream = new ReadableStream({
      start(c) {
        controller = c;
      },
      cancel: () => {
        this.send({ t: "abort", id });
        this.pending.delete(id);
      },
    });
    let resolveHead;
    const head = new Promise((r) => {
      resolveHead = r;
    });
    this.pending.set(id, { kind: "http", resolve: resolveHead, controller, resolved: false });
    this.send({ t: "req", id, method: request.method, path: url.pathname + url.search, headers });
    for (let off = 0; off < body.length; off += CHUNK) {
      this.send({ t: "reqbody", id, data: b64encode(body.subarray(off, off + CHUNK)) });
    }
    this.send({ t: "reqend", id });
    const result = await head;
    if (result.error) {
      this.pending.delete(id);
      return new Response(result.error, {
        status: 502,
        headers: { "content-type": "text/plain; charset=utf-8" },
      });
    }
    const out = new Headers();
    for (const [k, v] of result.headers) {
      const lk = k.toLowerCase();
      if (["connection", "keep-alive", "transfer-encoding", "content-length"].includes(lk)) continue;
      try {
        out.append(k, v);
      } catch {}
    }
    if (request.method === "HEAD" || [204, 205, 304].includes(result.status)) {
      this.pending.delete(id);
      return new Response(null, { status: result.status, headers: out });
    }
    return new Response(stream, { status: result.status, headers: out });
  }

  async proxyWebSocket(request) {
    const id = this.nextId++;
    const url = new URL(request.url);
    const headers = [];
    for (const [k, v] of request.headers) headers.push([k, v]);
    const pair = new WebSocketPair();
    const [client, server] = Object.values(pair);
    server.accept();
    let resolveOpen;
    const opened = new Promise((r) => {
      resolveOpen = r;
    });
    this.pending.set(id, { kind: "ws", server, resolve: resolveOpen });
    this.send({ t: "wsopen", id, path: url.pathname + url.search, headers });
    server.addEventListener("message", (ev) => {
      if (typeof ev.data === "string") {
        this.send({ t: "wsmsg", id, data: ev.data });
      } else {
        const bytes = new Uint8Array(ev.data);
        for (let off = 0; off < bytes.length; off += CHUNK) {
          this.send({ t: "wsbin", id, data: b64encode(bytes.subarray(off, off + CHUNK)) });
        }
      }
    });
    server.addEventListener("close", (ev) => {
      this.send({ t: "wsclose", id, code: ev.code || 1000, reason: ev.reason || "" });
      this.pending.delete(id);
    });
    server.addEventListener("error", () => {
      this.send({ t: "wsclose", id, code: 1011, reason: "client error" });
      this.pending.delete(id);
    });
    this.ctx.waitUntil(opened);
    return new Response(null, { status: 101, webSocket: client });
  }
}
