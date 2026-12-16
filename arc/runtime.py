"""Async runtime helpers: a bounded thread pool for blocking Win32 work.

Screen capture, UI Automation, clipboard and WinRT OCR are all blocking COM /
Win32 calls. Running them on the event loop would stall streaming tokens, so they
go through :class:`BlockingRunner` with a hard timeout.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import platform
import sys
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

from arc.logging_setup import get_logger

T = TypeVar("T")
log = get_logger(__name__)

IS_WINDOWS = sys.platform == "win32"


class BlockingRunner:
    """Run blocking callables off the event loop, with cancellation-safe timeouts."""

    #: A slow watchdog: log when a task occupies a worker far longer than expected.
    #: It never cancels — Python cannot pre-empt a thread — but a stuck sound card or
    #: COM call becomes visible instead of silently starving the pool.
    SLOW_WARN_S = 60.0

    def __init__(self, max_workers: int = 12, prefix: str = "arc-block") -> None:
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix=prefix)
        self._closed = False
        self._active = 0
        self._lock = threading.Lock()

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def active(self) -> int:
        with self._lock:
            return self._active

    async def run(
        self,
        fn: Callable[..., T],
        *args: Any,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> T:
        if self._closed:
            raise RuntimeError("BlockingRunner has been shut down")
        loop = asyncio.get_running_loop()
        name = getattr(fn, "__name__", repr(fn))
        with self._lock:
            self._active += 1

        def invoke() -> T:
            try:
                return fn(*args, **kwargs)
            finally:
                with self._lock:
                    self._active -= 1

        future = loop.run_in_executor(self._pool, invoke)

        async def _warn_if_slow() -> None:
            await asyncio.sleep(self.SLOW_WARN_S)
            log.warning(
                "blocking call %s has held a worker for %.0fs (active=%s)",
                name,
                self.SLOW_WARN_S,
                self.active,
            )

        watchdog = asyncio.create_task(_warn_if_slow())
        try:
            if timeout is None:
                return await future
            try:
                return await asyncio.wait_for(future, timeout=timeout)
            except TimeoutError:
                # The thread keeps running — Python cannot pre-empt it. Callers that
                # can leave durable side effects must be reversible or idempotent.
                log.warning("blocking call %s exceeded %.1fs", name, timeout)
                raise
        finally:
            watchdog.cancel()

    def shutdown(self, wait: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        self._pool.shutdown(wait=wait, cancel_futures=True)


_runner: BlockingRunner | None = None


def get_blocking_runner() -> BlockingRunner:
    global _runner
    if _runner is None or _runner.closed:
        _runner = BlockingRunner()
    return _runner


def shutdown_blocking_runner() -> None:
    global _runner
    if _runner is not None:
        _runner.shutdown(wait=False)
        _runner = None


async def run_blocking(fn: Callable[..., T], *args: Any, timeout: float | None = None, **kwargs: Any) -> T:
    return await get_blocking_runner().run(fn, *args, timeout=timeout, **kwargs)


# ---------------------------------------------------------------------------
# optional dependency probing
# ---------------------------------------------------------------------------


def module_available(name: str) -> bool:
    """True when an importable module exists, without importing it."""
    if name in sys.modules:
        return True
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        return False


def try_import(name: str) -> Any | None:
    """Import a module, returning ``None`` when it is unavailable or broken."""
    try:
        return importlib.import_module(name)
    except Exception as exc:  # noqa: BLE001 - any failure means "unavailable"
        log.debug("optional import %s failed: %s", name, exc)
        return None


def require_module(name: str, capability: str, hint: str = "") -> Any:
    """Import or raise :class:`~arc.errors.CapabilityMissing` with an actionable hint."""
    module = try_import(name)
    if module is None:
        from arc.errors import CapabilityMissing

        raise CapabilityMissing(capability, hint or f"install the '{name}' package")
    return module


def platform_info() -> dict[str, Any]:
    return {
        "os": platform.system(),
        "release": platform.release(),
        "version": platform.version(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "is_windows": IS_WINDOWS,
        "is_windows_11": IS_WINDOWS and platform.version().startswith("10.0.2"),
    }
