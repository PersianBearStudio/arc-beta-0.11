"""WebSocket: the live channel between the kernel and the UI.

One subscription per client. Events are forwarded as JSON. The client may send
control messages back on the same socket:

* ``{"type": "approval.decision", "id": "...", "granted": true, "reason": "..."}``
* ``{"type": "mission.cancel", "mission_id": "..."}``
* ``{"type": "ping"}``
* ``{"type": "replay", "limit": 200}``

The socket is the only place a human can answer an approval prompt, so closing it
implicitly withdraws the ability to approve anything — the broker detects the drop
in subscriber count and stops waiting.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from arc.events import EventBus, Subscription
from arc.logging_setup import get_logger
from arc.types import EventKind

log = get_logger(__name__)

PING_INTERVAL_S = 25.0


class Connection:
    def __init__(self, websocket: WebSocket, bus: EventBus, kernel: Any) -> None:
        self.websocket = websocket
        self.bus = bus
        self.kernel = kernel
        self.subscription: Subscription | None = None
        self._closed = False

    async def run(self, *, replay: int = 80) -> None:
        await self.websocket.accept()
        self.subscription = self.bus.subscribe(replay=replay)
        log.debug("websocket connected (subscribers=%s)", self.bus.subscriber_count)
        try:
            await asyncio.gather(self._pump_events(), self._pump_inbound())
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # noqa: BLE001
            log.debug("websocket closed with error: %s", exc)
        finally:
            await self.close()

    async def _pump_events(self) -> None:
        assert self.subscription is not None
        heartbeat = asyncio.create_task(self._heartbeat())
        try:
            async for event in self.subscription:
                if self._closed:
                    break
                await self._send(event.to_dict())
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await heartbeat

    async def _pump_inbound(self) -> None:
        while not self._closed:
            try:
                raw = await self.websocket.receive_text()
            except WebSocketDisconnect:
                return
            except RuntimeError:
                return
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                await self._send({"kind": "error", "data": {"message": "invalid JSON"}})
                continue
            await self._handle(message)

    async def _handle(self, message: dict[str, Any]) -> None:
        kind = str(message.get("type") or message.get("kind") or "")
        if kind == "ping":
            await self._send({"kind": "pong", "data": {"ts": message.get("ts")}})
            return
        if kind == "replay":
            limit = int(message.get("limit") or 100)
            for event in self.bus.recent(max(1, min(limit, 400))):
                await self._send(event.to_dict())
            return
        if kind == "approval.decision":
            approval_id = str(message.get("id") or "")
            if not approval_id:
                await self._send({"kind": "error", "data": {"message": "approval id is required"}})
                return
            decision = await self.kernel.approvals.decide(
                approval_id,
                bool(message.get("granted")),
                reason=str(message.get("reason") or ""),
                by=str(message.get("by") or "ui"),
            )
            await self._send({"kind": "approval.ack", "data": decision.to_dict()})
            return
        if kind == "mission.cancel":
            mission_id = str(message.get("mission_id") or "")
            interrupted = self.kernel.cancel(mission_id)
            await self.kernel.approvals.cancel_mission(mission_id)
            await self._send(
                {"kind": "mission.cancel.ack", "data": {"mission_id": mission_id, "interrupted": interrupted}}
            )
            return
        await self._send({"kind": "error", "data": {"message": f"unknown message type: {kind}"}})

    async def _heartbeat(self) -> None:
        while not self._closed:
            await asyncio.sleep(PING_INTERVAL_S)
            await self._send({"kind": EventKind.LOG.value, "data": {"level": "debug", "message": "ping"}})

    async def _send(self, payload: dict[str, Any]) -> None:
        if self._closed:
            return
        try:
            await self.websocket.send_text(json.dumps(payload, ensure_ascii=False, default=str))
        except Exception:  # noqa: BLE001 - a dead socket is not an error worth raising
            self._closed = True

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.subscription is not None:
            self.bus.unsubscribe(self.subscription)
        with contextlib.suppress(Exception):
            await self.websocket.close()


def register(app: Any, bus: EventBus, kernel: Any) -> None:
    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        app_obj = websocket.scope.get("app")
        token = getattr(getattr(app_obj, "state", None), "access_token", "")
        host = (websocket.headers.get("host") or "").split(":")[0].strip("[]").lower()
        if token and host not in {"127.0.0.1", "localhost", "::1"}:
            supplied = (
                websocket.cookies.get("arc_token")
                or websocket.query_params.get("token")
                or websocket.headers.get("x-arc-token")
                or ""
            )
            if supplied != token:
                await websocket.close(code=4401)
                return
        connection = Connection(websocket, bus, kernel)
        await connection.run()