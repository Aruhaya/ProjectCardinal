"""Backwards-compatible logging entry point delegating to config.logging_setup."""

from config.logging_setup import (
    CRASH_LOG_PATH,
    YUI_LOG_PATH,
    install_asyncio_exception_handler,
    setup_logging,
)

__all__ = [
    "setup_logging",
    "install_asyncio_exception_handler",
    "YUI_LOG_PATH",
    "CRASH_LOG_PATH",
]
