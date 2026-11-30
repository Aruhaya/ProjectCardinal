"""
Global hotkey listener — Ctrl+Shift+Y toggles voice activation.
Uses pynput for system-wide keyboard hook on Windows.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

from pynput import keyboard

from config.constants import *

logger = logging.getLogger("yui.audio")


class HotkeyListener:
    """Registers a global Ctrl+Shift+Y hotkey that calls *callback* on toggle."""

    HOTKEY_COMBO = {keyboard.Key.ctrl_l, keyboard.Key.shift, keyboard.KeyCode.from_char("y")}

    def __init__(self, callback: Callable[[], None]) -> None:
        self._callback = callback
        self._pressed: set = set()
        self._listener: Optional[keyboard.Listener] = None
        self._lock = threading.Lock()

    # ── Public API ──────────────────────────────────────

    def start(self) -> None:
        """Begin listening for the global hotkey in a daemon thread."""
        if self._listener is not None:
            return
        self._listener = keyboard.Listener(
            on_press=self._on_press,
            on_release=self._on_release,
            daemon=True,
        )
        self._listener.start()
        logger.info("Hotkey listener started (Ctrl+Shift+Y)")

    def stop(self) -> None:
        """Stop the hotkey listener."""
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
            logger.info("Hotkey listener stopped")

    # ── Internal ────────────────────────────────────────

    def _normalise(self, key) -> keyboard.Key | keyboard.KeyCode:
        """Normalise left/right modifier variants."""
        if key in (keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
            return keyboard.Key.ctrl_l
        if key in (keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r):
            return keyboard.Key.shift
        return key

    def _on_press(self, key) -> None:
        normalised = self._normalise(key)
        with self._lock:
            self._pressed.add(normalised)
            if self.HOTKEY_COMBO.issubset(self._pressed):
                self._pressed.clear()
                logger.debug("Hotkey triggered")
                try:
                    self._callback()
                except Exception:
                    logger.exception("Hotkey callback error")

    def _on_release(self, key) -> None:
        normalised = self._normalise(key)
        with self._lock:
            self._pressed.discard(normalised)
