"""Event bus — the spine of live observability.

Every meaningful thing the kernel does is published as an :class:`Event`. The
WebSocket layer subscribes and fans out to the UI; subsystems subscribe for
decoupled coordination. A bounded ring buffer lets a late subscriber (a UI that
just connected) catch up without a database round-trip.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from arc.types import EventKind


@dataclass(slots=True)
class Event:
    kind: EventKind
    data: dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)
    seq: int = 0
    session_id: str | None = None
    mission_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "kind": self.kind.value,
            "ts": self.ts,
            "session_id": self.session_id,
            "mission_id": self.mission_id,
            "data": self.data,
        }


class Subscription:
    """An async iterator over events, with a bounded backlog."""

    __slots__ = ("_queue", "_closed", "_filter")

    def __init__(self, maxsize: int = 512, kinds: set[EventKind] | None = None) -> None:
        self._queue: asyncio.Queue[Event | None] = asyncio.Queue(maxsize=maxsize)
        self._closed = False
        self._filter = kinds

    @property
    def wants(self) -> set[EventKind] | None:
        return self._filter

    def _offer(self, event: Event) -> None:
        if self._closed:
            return
        if self._filter is not None and event.kind not in self._filter:
            return
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            # Drop the oldest event: a lagging consumer should see recent truth,
            # never block the publisher.
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                self._queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._queue.put_nowait(None)
        except asyncio.QueueFull:
            pass

    def __aiter__(self) -> AsyncIterator[Event]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[Event]:
        while True:
            item = await self._queue.get()
            if item is None:
                return
            yield item

    async def get(self, timeout: float | None = None) -> Event | None:
        """Await a single event. Returns ``None`` on timeout or close."""
        try:
            if timeout is None:
                item = await self._queue.get()
            else:
                item = await asyncio.wait_for(self._queue.get(), timeout=timeout)
        except (TimeoutError, asyncio.CancelledError):
            return None
        return item


class EventBus:
    """Fan-out publisher with a replay buffer.

    Safety notes:
    * ``publish`` may be called from any async task.
    * ``publish_threadsafe`` exists for worker threads (blocking tools).
    """

    def __init__(self, replay: int = 400) -> None:
        self._subscribers: set[Subscription] = set()
        self._replay: deque[Event] = deque(maxlen=replay)
        self._seq = 0
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    # -- lifecycle ---------------------------------------------------------

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Remember the loop that owns this bus, enabling thread-safe publishing."""
        self._loop = loop

    # -- subscription ------------------------------------------------------

    def subscribe(self, *, kinds: set[EventKind] | None = None, replay: int = 0) -> Subscription:
        sub = Subscription(kinds=kinds)
        with self._lock:
            self._subscribers.add(sub)
            backlog = list(self._replay)[-replay:] if replay else []
        for event in backlog:
            sub._offer(event)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            self._subscribers.discard(sub)
        sub.close()

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def recent(self, limit: int = 100) -> list[Event]:
        with self._lock:
            return list(self._replay)[-limit:]

    # -- publishing --------------------------------------------------------

    def publish(
        self,
        kind: EventKind,
        data: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
        mission_id: str | None = None,
    ) -> Event:
        with self._lock:
            self._seq += 1
            event = Event(
                kind=kind,
                data=data or {},
                seq=self._seq,
                session_id=session_id,
                mission_id=mission_id,
            )
            self._replay.append(event)
            subscribers = list(self._subscribers)
        for sub in subscribers:
            sub._offer(event)
        return event

    def publish_threadsafe(
        self,
        kind: EventKind,
        data: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
        mission_id: str | None = None,
    ) -> None:
        """Publish from a non-async thread (blocking tool workers, SAPI callbacks)."""
        loop = self._loop
        if loop is None or loop.is_closed():
            self.publish(kind, data, session_id=session_id, mission_id=mission_id)
            return
        try:
            loop.call_soon_threadsafe(
                self.publish, kind, data, session_id=session_id, mission_id=mission_id
            )
        except RuntimeError:
            pass

    # -- convenience -------------------------------------------------------

    def log(self, level: str, message: str, **extra: Any) -> Event:
        return self.publish(EventKind.LOG, {"level": level, "message": message, **extra})

    def error(self, message: str, **extra: Any) -> Event:
        return self.publish(EventKind.ERROR, {"message": message, **extra})


_global_bus: EventBus | None = None


def get_event_bus() -> EventBus:
    """Process-wide bus. Subsystems share one so the UI sees the whole system."""
    global _global_bus
    if _global_bus is None:
        _global_bus = EventBus()
    return _global_bus


def set_event_bus(bus: EventBus | None) -> None:
    global _global_bus
    _global_bus = bus
