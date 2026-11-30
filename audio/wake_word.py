"""
Always-on wake-word detector using openwakeword.
Runs inference on mic audio frames in a background daemon thread.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

import numpy as np

from config.settings import get_settings
from config.constants import SAMPLE_RATE, WAKE_WORD_THRESHOLD

logger = logging.getLogger("yui.audio")

# openwakeword expects 16-bit PCM at 16 kHz in chunks of 1280 samples (80 ms)
_OWW_CHUNK_SAMPLES = 1280


class WakeWordDetector:
    """Lightweight wake-word detector running in a daemon thread.

    Feed it float32 audio frames via `feed(frame)`.  When the wake word is
    detected with confidence > threshold, *callback* is invoked (once per
    activation — it auto-resets).
    """

    def __init__(self, callback: Callable[[], None]) -> None:
        self._callback = callback
        self._settings = get_settings()
        self._model = None
        self._buffer = np.array([], dtype=np.float32)
        self._lock = threading.Lock()
        self._active = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._frame_queue: list[np.ndarray] = []
        self._queue_event = threading.Event()

    # ── Public API ──────────────────────────────────────

    def start(self) -> None:
        """Load model and begin background processing thread."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._load_model()
        self._active.set()
        self._thread = threading.Thread(target=self._run, daemon=True, name="wake-word")
        self._thread.start()
        logger.info("Wake-word detector started (word=%s, threshold=%.2f)",
                     self._settings.yui_wake_word, WAKE_WORD_THRESHOLD)

    def stop(self) -> None:
        """Signal the background thread to exit."""
        self._active.clear()
        self._queue_event.set()  # unblock the thread
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        logger.info("Wake-word detector stopped")

    def feed(self, frame: np.ndarray) -> None:
        """Enqueue a float32 audio frame for processing.

        Parameters
        ----------
        frame : np.ndarray
            Audio samples as float32 at 16 kHz mono.
        """
        with self._lock:
            self._frame_queue.append(frame)
        self._queue_event.set()

    # ── Internals ───────────────────────────────────────

    def _load_model(self) -> None:
        if self._model is not None:
            return
        from openwakeword.model import Model as OWWModel  # heavy import — deferred
        self._model = OWWModel(
            wakeword_models=[self._settings.yui_wake_word],
            inference_framework="onnx",
        )
        logger.debug("openwakeword model loaded")

    def _run(self) -> None:
        """Background loop: drain queue → buffer → run inference."""
        while self._active.is_set():
            self._queue_event.wait(timeout=0.5)
            self._queue_event.clear()

            # Drain queue into local buffer
            with self._lock:
                frames = self._frame_queue
                self._frame_queue = []

            if not frames:
                continue

            chunk = np.concatenate(frames)
            self._buffer = np.concatenate([self._buffer, chunk])

            # Process in _OWW_CHUNK_SAMPLES windows
            while len(self._buffer) >= _OWW_CHUNK_SAMPLES:
                window = self._buffer[:_OWW_CHUNK_SAMPLES]
                self._buffer = self._buffer[_OWW_CHUNK_SAMPLES:]

                # openwakeword expects int16 input
                pcm_int16 = (window * 32767).astype(np.int16)
                prediction = self._model.predict(pcm_int16)

                for word, confidence in prediction.items():
                    if confidence > WAKE_WORD_THRESHOLD:
                        logger.info("Wake word '%s' detected (conf=%.3f)", word, confidence)
                        self._model.reset()
                        try:
                            self._callback()
                        except Exception:
                            logger.exception("Wake-word callback error")
                        # Clear buffer to avoid re-triggering on the same audio
                        self._buffer = np.array([], dtype=np.float32)
                        break
