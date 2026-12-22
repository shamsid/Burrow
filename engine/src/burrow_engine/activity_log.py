"""The activity log: what the engine did, in ``<data_dir>/logs/burrow.log``.

Every part of the engine logs under ``burrow_engine``: imports, downloads,
model servers starting and stopping, searches, chat answers, settings
changes and every request from the app. Each line has a time, a level and
the part that wrote it::

    2026-12-18 13:30:01.123 INFO    burrow_engine.chat.service: Answered in 4210 ms ...

The file rolls over at 5 MB and the last five are kept (burrow.log.1 to
burrow.log.5), so it never grows past about 30 MB.

What it leaves out, because the documents are private: the text of questions,
answers and passages, search words, and the app's token. File names and model
names are logged, because without them the log can't say what happened.

Set ``BURROW_LOG_LEVEL=DEBUG`` to also log every read request (the app polls
for progress, so these are left out by default).

Each model server keeps its own output in ``<role>-server.log`` beside it.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_FILE = "burrow.log"
MAX_BYTES = 5 * 1024 * 1024
BACKUPS = 5
FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-7s %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
# Loggers whose lines go to the file: the engine's own (some parts use
# "burrow.*") and the web server's errors.
LOGGERS = ("burrow_engine", "burrow", "uvicorn.error")

request_log = logging.getLogger("burrow_engine.requests")


class _Ours:
    """Marks the handlers this module added, so set-up can run twice safely."""


def setup(log_dir: Path, level: str | int | None = None, console: bool = True) -> Path:
    """Send the engine's log lines to the activity log (and warnings to stderr)."""
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / LOG_FILE
    level = level or os.environ.get("BURROW_LOG_LEVEL") or "INFO"
    if isinstance(level, str):
        level = logging.getLevelName(level.upper())
        if not isinstance(level, int):
            level = logging.INFO

    formatter = logging.Formatter(FORMAT, DATE_FORMAT)
    file_handler = RotatingFileHandler(
        path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler._burrow = _Ours  # type: ignore[attr-defined]
    handlers: list[logging.Handler] = [file_handler]
    if console:
        stream = logging.StreamHandler(sys.stderr)
        stream.setLevel(logging.WARNING)
        stream.setFormatter(formatter)
        stream._burrow = _Ours  # type: ignore[attr-defined]
        handlers.append(stream)

    for name in LOGGERS:
        logger = logging.getLogger(name)
        for old in [h for h in logger.handlers if getattr(h, "_burrow", None) is _Ours]:
            logger.removeHandler(old)
            old.close()
        for handler in handlers:
            logger.addHandler(handler)
        logger.setLevel(level)
        logger.propagate = False

    _log_crashes()
    return path


def _log_crashes() -> None:
    """Errors nothing caught, in the main thread or a worker, go in the log too."""
    crash_log = logging.getLogger("burrow_engine.crash")
    previous = sys.excepthook

    def on_crash(kind, value, tb):
        if not issubclass(kind, KeyboardInterrupt):
            crash_log.critical("The engine stopped on an error", exc_info=(kind, value, tb))
        previous(kind, value, tb)

    def on_thread_crash(args):
        if args.exc_type is not SystemExit:
            name = args.thread.name if args.thread else "a worker"
            crash_log.error(
                "%s stopped on an error",
                name,
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )

    if getattr(sys.excepthook, "_burrow", None) is None:
        on_crash._burrow = True  # type: ignore[attr-defined]
        sys.excepthook = on_crash
    if getattr(threading.excepthook, "_burrow", None) is None:
        on_thread_crash._burrow = True  # type: ignore[attr-defined]
        threading.excepthook = on_thread_crash


class RequestLog:
    """Logs each request from the app: method, path, status and time taken.

    Only the path is logged, never the query string or body, so search words
    and questions stay out of the log. Read requests are logged at DEBUG
    because the app polls for progress; changes and errors are logged at INFO
    or above.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.monotonic()
        status = {"code": 500}

        async def sending(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        method, path = scope["method"], scope["path"]
        try:
            await self.app(scope, receive, sending)
        except Exception:
            request_log.exception("%s %s failed", method, path)
            raise
        code = status["code"]
        ms = int((time.monotonic() - started) * 1000)
        if code >= 500:
            level = logging.ERROR
        elif code >= 400:
            level = logging.WARNING
        elif method in ("GET", "HEAD", "OPTIONS"):
            level = logging.DEBUG
        else:
            level = logging.INFO
        request_log.log(level, "%s %s -> %d in %d ms", method, path, code, ms)
