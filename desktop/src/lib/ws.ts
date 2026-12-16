/** WebSocket client with reconnect, backoff and last-sequence replay. */

import { WS_URL } from "./api";
import { applyEvent, setConnection } from "./store";
import type { StreamEvent } from "./types";

let socket: WebSocket | null = null;
let attempts = 0;
let closedByUser = false;
let reconnectTimer: number | undefined;
let lastSeq = 0;
let pingTimer: number | undefined;

const MAX_BACKOFF = 15_000;
const PING_INTERVAL = 20_000;

function url(): string {
  // Ask the server to replay recent events so a reconnect does not lose the tail.
  return `${WS_URL}?after=${lastSeq}`;
}

export function connect() {
  closedByUser = false;
  open();
}

function open() {
  if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) return;
  setConnection("connecting");
  try {
    socket = new WebSocket(url());
  } catch {
    scheduleReconnect();
    return;
  }

  socket.onopen = () => {
    attempts = 0;
    setConnection("open");
    window.clearInterval(pingTimer);
    pingTimer = window.setInterval(() => {
      if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "ping", ts: Date.now() }));
    }, PING_INTERVAL);
  };

  socket.onmessage = (message: MessageEvent<string>) => {
    let payload: any;
    try {
      payload = JSON.parse(message.data);
    } catch {
      return;
    }
    // Control frames carry a `kind` without a sequence number.
    const kind = payload.kind ?? payload.type;
    if (!kind) return;
    if (typeof payload.seq === "number") {
      if (payload.seq <= lastSeq && payload.seq !== 0) {
        // Replayed duplicate after a reconnect: still safe to apply for chat/turn
        // events, but skip pure stream noise.
        if (!["token", "tool.started", "tool.finished"].includes(payload.kind)) return;
      }
      lastSeq = Math.max(lastSeq, payload.seq);
    }
    if (["pong", "approval.ack", "mission.cancel.ack"].includes(kind)) return;
    if (kind === "error" && payload.data?.message === "invalid JSON") return;
    applyEvent(payload as StreamEvent);
  };

  socket.onclose = () => {
    window.clearInterval(pingTimer);
    setConnection("closed");
    if (!closedByUser) scheduleReconnect();
  };

  socket.onerror = () => {
    socket?.close();
  };
}

function scheduleReconnect() {
  window.clearTimeout(reconnectTimer);
  attempts += 1;
  const delay = Math.min(MAX_BACKOFF, 600 * 2 ** Math.min(attempts, 5)) + Math.random() * 400;
  reconnectTimer = window.setTimeout(open, delay);
}

export function disconnect() {
  closedByUser = true;
  window.clearTimeout(reconnectTimer);
  window.clearInterval(pingTimer);
  socket?.close();
  socket = null;
}

export function send(message: Record<string, unknown>): boolean {
  if (socket?.readyState !== WebSocket.OPEN) return false;
  socket.send(JSON.stringify(message));
  return true;
}

export function decideApproval(id: string, granted: boolean, reason = "") {
  if (!send({ type: "approval.decision", id, granted, reason })) return false;
  return true;
}