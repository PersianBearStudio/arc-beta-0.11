"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from arc.config import Settings, get_settings
from arc.core.kernel import Kernel
from arc.events import EventBus, get_event_bus
from arc.logging_setup import get_logger, setup_logging
from arc.server import ws as ws_module
from arc.server.routes import (
    artifacts,
    chat,
    cursor,
    memory,
    missions,
    ops,
    providers,
    schedules,
    system,
)
from arc.server.routes import voice as voice_routes

log = get_logger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    kernel: Kernel | None = None,
    bus: EventBus | None = None,
    enable_voice: bool | None = None,
) -> FastAPI:
    resolved = settings or get_settings()
    resolved.ensure_dirs()
    event_bus = bus or get_event_bus()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        setup_logging(
            resolved.log_level,
            log_dir=resolved.logs_dir,
            json_mode=resolved.log_json,
        )
        _install_asyncio_quietening()
        app.state.kernel = kernel or Kernel(resolved, bus=event_bus)
        app.state.turns = {}
        awaiting = getattr(app.state.kernel, "_started", False)
        if not awaiting:
            await app.state.kernel.start()

        should_voice = resolved.voice.enabled if enable_voice is None else enable_voice
        if should_voice:
            try:
                from arc.voice import VoiceSession

                app.state.voice = VoiceSession(app.state.kernel, resolved, bus=event_bus)
                log.info("voice session initialised")
            except Exception as exc:  # noqa: BLE001
                log.warning("voice could not start: %s", exc)
                app.state.voice = None
        else:
            app.state.voice = None

        log.info("A.R.C server ready on http://%s:%s", resolved.host, resolved.port)

        # Load the local speech model in the background so the first spoken sentence
        # does not wait for a model download. Skipped when voice is explicitly
        # disabled for this app instance (tests do that), and cancelled on shutdown.
        if resolved.voice.stt_warmup and enable_voice is not False:
            app.state.warmup_task = asyncio.create_task(_warmup_speech(resolved))
        else:
            app.state.warmup_task = None

        try:
            yield
        finally:
            voice_session = getattr(app.state, "voice", None)
            if voice_session is not None:
                with contextlib.suppress(Exception):
                    await voice_session.aclose()
            voice_task = getattr(app.state, "voice_task", None)
            if voice_task is not None:
                voice_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await voice_task
            warmup_task = getattr(app.state, "warmup_task", None)
            if warmup_task is not None and not warmup_task.done():
                warmup_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await warmup_task
            with contextlib.suppress(Exception):
                await app.state.kernel.shutdown()

    app = FastAPI(
        title=f"{resolved.app_name} API",
        version=resolved.version,
        description=(
            "Local control surface for A.R.C — the autonomous reasoning core. "
            "Everything here runs on this machine."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved.allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    access_token = (resolved.access_token or "").strip()
    app.state.access_token = access_token
    if access_token:

        @app.middleware("http")
        async def _require_access_token(request: Request, call_next: Any) -> Any:
            path = request.url.path
            if path == "/api/health":
                return await call_next(request)
            # Requests that arrive directly on the loopback interface are the
            # local UI and CLI; only forwarded (tunnelled) traffic needs the token.
            host = (request.headers.get("host") or "").split(":")[0].strip("[]").lower()
            if host in {"127.0.0.1", "localhost", "::1"}:
                return await call_next(request)
            supplied = (
                request.cookies.get("arc_token")
                or request.query_params.get("token")
                or request.headers.get("x-arc-token")
                or ""
            )
            authorization = request.headers.get("authorization", "")
            if not supplied and authorization.lower().startswith("bearer "):
                supplied = authorization[7:].strip()
            if supplied != access_token:
                return JSONResponse({"detail": "access token required"}, status_code=401)
            response = await call_next(request)
            if request.query_params.get("token") == access_token:
                response.set_cookie(
                    "arc_token",
                    access_token,
                    httponly=True,
                    samesite="lax",
                    max_age=7 * 24 * 3600,
                )
            return response

    api_prefix = "/api"
    for router in (
        system.router,
        chat.router,
        missions.router,
        memory.router,
        ops.router,
        providers.router,
        schedules.router,
        artifacts.router,
        voice_routes.router,
        cursor.router,
    ):
        app.include_router(router, prefix=api_prefix)

    ws_module.register(app, event_bus, kernel if kernel is not None else _LateKernel(app))

    @app.get("/")
    async def root() -> Any:
        try:
            return RedirectResponse("/ui/")
        except Exception:  # noqa: BLE001
            return JSONResponse(
                {
                    "app": resolved.app_name,
                    "version": resolved.version,
                    "docs": "/docs",
                    "api": api_prefix,
                }
            )

    _mount_ui(app, resolved)
    return app


async def _warmup_speech(settings: Settings) -> None:
    """Prepare the speech-to-text engine without blocking startup."""
    try:
        from arc.voice.stt import available_engines, make_stt

        if not available_engines(settings).get("local"):
            return
        engine = make_stt(settings)
        if hasattr(engine, "warmup"):
            info = await engine.warmup()
            log.info("speech model ready: %s", info)
    except Exception as exc:  # noqa: BLE001 - warmup is best effort
        log.warning("speech warmup skipped: %s", exc)


def _install_asyncio_quietening() -> None:
    """Stop Windows from logging a stack trace whenever a browser tab closes.

    ``ProactorEventLoop`` reports ``WinError 10054`` (connection reset) through the
    loop's exception handler when a WebSocket client goes away abruptly — which is
    every page reload. It is not an application error and it pollutes the log.
    """
    loop = asyncio.get_running_loop()
    default_handler = loop.get_exception_handler()

    def handler(event_loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        exception = context.get("exception")
        if isinstance(exception, ConnectionResetError):
            return
        if isinstance(exception, OSError) and getattr(exception, "winerror", None) == 10054:
            return
        if default_handler is not None:
            default_handler(event_loop, context)
        else:
            event_loop.default_exception_handler(context)

    loop.set_exception_handler(handler)


def _mount_ui(app: FastAPI, settings: Settings) -> None:
    """Serve the built desktop UI if it exists, so `arc serve` is usable alone."""
    from pathlib import Path

    candidates = [
        Path(__file__).resolve().parent.parent.parent / "desktop" / "dist",
        Path.cwd() / "desktop" / "dist",
    ]
    for candidate in candidates:
        if candidate.is_dir() and (candidate / "index.html").exists():
            app.mount("/ui", StaticFiles(directory=str(candidate), html=True), name="ui")
            log.info("serving the built UI from %s", candidate)
            return


class _LateKernel:
    """Proxy that resolves the kernel from app.state at call time.

    The WebSocket handler is registered before the lifespan runs, so it cannot
    capture the kernel object directly.
    """

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def __getattr__(self, item: str) -> Any:
        return getattr(self._app.state.kernel, item)


app = create_app()


__all__ = ["create_app", "app"]