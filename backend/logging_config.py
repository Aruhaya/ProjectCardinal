"""
Structured logging — Rich console + rotating file output.
"""

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from rich.console import Console
from rich.logging import RichHandler

from config.settings import get_settings, PROJECT_ROOT


def setup_logging() -> logging.Logger:
    """Configure and return the root 'yui' logger."""
    settings = get_settings()
    level = getattr(logging, settings.yui_log_level.upper(), logging.INFO)

    # Create logs directory
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    log_file = log_dir / "yui.log"

    # Root logger for the app
    logger = logging.getLogger("yui")
    logger.setLevel(level)
    logger.handlers.clear()

    # ── Rich console handler ────────────────────────
    console = Console(stderr=True)
    console_handler = RichHandler(
        console=console,
        show_time=True,
        show_path=False,
        markup=True,
        rich_tracebacks=True,
        tracebacks_show_locals=True,
    )
    console_handler.setLevel(level)
    console_fmt = logging.Formatter("%(message)s", datefmt="[%X]")
    console_handler.setFormatter(console_fmt)
    logger.addHandler(console_handler)

    # ── Rotating file handler ───────────────────────
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=5 * 1024 * 1024,   # 5 MB
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)  # Always capture debug to file
    file_fmt = logging.Formatter(
        "%(asctime)s │ %(levelname)-8s │ %(name)-20s │ %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler.setFormatter(file_fmt)
    logger.addHandler(file_handler)

    logger.info(f"[bold green]✦ Yui logging initialized[/bold green] (level={settings.yui_log_level})")
    return logger
