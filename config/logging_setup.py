"""Persistent rotating logging + global crash hooks for Project Yui."""

from __future__ import annotations

import asyncio
import faulthandler
import logging
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from config.settings import PROJECT_ROOT, get_settings

LOG_DIR = PROJECT_ROOT / "logs"
YUI_LOG_PATH = LOG_DIR / "yui.log"
CRASH_LOG_PATH = LOG_DIR / "crashes.log"

_FAULT_FILE = None
_HOOKS_INSTALLED = False


def ensure_stdio_for_pythonw() -> None:
    """Redirect None stdout/stderr (pythonw.exe) to logs/yui.log safely."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None:
        sys.stdout = open(YUI_LOG_PATH, "a", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = open(CRASH_LOG_PATH, "a", encoding="utf-8", buffering=1)


def setup_logging() -> logging.Logger:
    """Configure rotating yui.log (INFO+) and crashes.log (ERROR+) + crash hooks."""
    global _FAULT_FILE, _HOOKS_INSTALLED
    ensure_stdio_for_pythonw()

    settings = get_settings()
    level = getattr(logging, settings.yui_log_level.upper(), logging.INFO)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("yui")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    logger.propagate = False

    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)-24s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # 1. Main operational log (INFO+)
    yui_handler = RotatingFileHandler(
        YUI_LOG_PATH,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    yui_handler.setLevel(level)
    yui_handler.setFormatter(fmt)
    logger.addHandler(yui_handler)

    # 2. Dedicated crash log (ERROR+)
    crash_handler = RotatingFileHandler(
        CRASH_LOG_PATH,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    crash_handler.setLevel(logging.ERROR)
    crash_handler.setFormatter(fmt)
    logger.addHandler(crash_handler)

    # 3. Console handler (safe even when redirected under pythonw.exe)
    if sys.stderr is not None:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setLevel(level)
        stream_handler.setFormatter(fmt)
        logger.addHandler(stream_handler)

    # 4. Global crash hooks (install once)
    if not _HOOKS_INSTALLED:
        _HOOKS_INSTALLED = True

        try:
            _FAULT_FILE = open(CRASH_LOG_PATH, "a", encoding="utf-8")
            faulthandler.enable(file=_FAULT_FILE, all_threads=True)
        except Exception:
            pass

        def _sys_excepthook(exc_type, exc_value, exc_tb):
            if issubclass(exc_type, KeyboardInterrupt):
                sys.__excepthook__(exc_type, exc_value, exc_tb)
                return
            logger.critical(
                "Uncaught main-thread exception",
                exc_info=(exc_type, exc_value, exc_tb),
            )

        def _thread_excepthook(args: threading.ExceptHookArgs):
            logger.critical(
                "Uncaught exception in thread '%s'",
                args.thread.name if args.thread else "unknown",
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )

        sys.excepthook = _sys_excepthook
        threading.excepthook = _thread_excepthook

    logger.info("Yui logging initialized (level=%s)", settings.yui_log_level)
    return logger


def install_asyncio_exception_handler(loop: asyncio.AbstractEventLoop | None = None) -> None:
    """Route unhandled asyncio task exceptions to logs/crashes.log."""
    target = loop or asyncio.get_running_loop()
    logger = logging.getLogger("yui.asyncio")

    def _handler(_loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        exc = context.get("exception")
        msg = context.get("message", "Unhandled asyncio exception")
        if exc is not None:
            logger.error("%s", msg, exc_info=(type(exc), exc, exc.__traceback__))
        else:
            logger.error("%s | context=%s", msg, context)

    target.set_exception_handler(_handler)


def get_uvicorn_log_config() -> dict[str, Any]:
    """Return a pythonw-safe Uvicorn log config with colors disabled."""
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "default": {
                "format": "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            },
        },
        "handlers": {
            "file": {
                "class": "logging.handlers.RotatingFileHandler",
                "filename": str(YUI_LOG_PATH),
                "maxBytes": 5 * 1024 * 1024,
                "backupCount": 3,
                "encoding": "utf-8",
                "formatter": "default",
            },
        },
        "loggers": {
            "uvicorn": {"handlers": ["file"], "level": "INFO", "propagate": False},
            "uvicorn.error": {"handlers": ["file"], "level": "INFO", "propagate": False},
            "uvicorn.access": {"handlers": ["file"], "level": "INFO", "propagate": False},
        },
    }
