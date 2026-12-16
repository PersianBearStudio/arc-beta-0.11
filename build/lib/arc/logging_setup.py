"""Logging: rich console output plus a rotating file handler.

Blocking tool code and Win32 callbacks log from threads, so the console handler is
kept simple and the file handler is append-only. JSON mode exists for the report
viewer and for bug reports.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_CONFIGURED = False

_RESERVED = {
    "name", "msg", "args", "levelname", "levelno", "pathname", "filename", "module",
    "exc_info", "exc_text", "stack_info", "lineno", "funcName", "created", "msecs",
    "relativeCreated", "thread", "threadName", "processName", "process", "taskName",
    "message", "asctime",
}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                try:
                    json.dumps(value)
                    payload[key] = value
                except (TypeError, ValueError):
                    payload[key] = repr(value)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class _RichHandler(logging.Handler):
    """Console output that uses rich when present, plain text otherwise."""

    def __init__(self, level: int = logging.INFO) -> None:
        super().__init__(level)
        self._console = None
        try:
            from rich.console import Console

            self._console = Console(stderr=True, soft_wrap=True, highlight=False)
        except Exception:  # pragma: no cover - rich is a hard dep, but stay safe
            self._console = None

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = self.format(record)
            if self._console is not None:
                colour = {
                    logging.DEBUG: "dim",
                    logging.INFO: "cyan",
                    logging.WARNING: "yellow",
                    logging.ERROR: "red",
                    logging.CRITICAL: "bold red",
                }.get(record.levelno, "white")
                self._console.print(text, style=colour, markup=False, highlight=False)
            else:
                sys.stderr.write(text + "\n")
        except Exception:  # pragma: no cover
            self.handleError(record)


def setup_logging(
    level: str | int = "INFO",
    *,
    log_dir: Path | None = None,
    json_mode: bool = False,
    quiet_console: bool = False,
) -> Path | None:
    """Configure the root logger once. Returns the log file path, if any."""
    global _CONFIGURED
    root = logging.getLogger()
    if _CONFIGURED:
        root.setLevel(level if isinstance(level, int) else logging.getLevelName(level.upper()))
        return None

    numeric = level if isinstance(level, int) else logging.getLevelName(str(level).upper())
    if not isinstance(numeric, int):
        numeric = logging.INFO
    root.setLevel(numeric)

    for handler in list(root.handlers):
        root.removeHandler(handler)

    console = _RichHandler(numeric)
    console.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(name)-28s %(message)s", "%H:%M:%S")
    )
    if not quiet_console:
        root.addHandler(console)

    log_path: Path | None = None
    if log_dir is not None:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / "arc.log"
            file_handler = logging.handlers.RotatingFileHandler(
                log_path, maxBytes=8 * 1024 * 1024, backupCount=5, encoding="utf-8"
            )
            file_handler.setFormatter(
                JsonFormatter() if json_mode else logging.Formatter(
                    "%(asctime)s %(levelname)-7s %(name)-28s %(message)s"
                )
            )
            root.addHandler(file_handler)
        except OSError:
            log_path = None

    # Third-party noise control.
    for name in ("httpx", "httpcore", "uvicorn.access", "watchfiles", "asyncio", "comtypes"):
        logging.getLogger(name).setLevel(max(numeric, logging.WARNING))
    logging.getLogger("uvicorn.error").setLevel(numeric)

    _CONFIGURED = True
    return log_path


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
