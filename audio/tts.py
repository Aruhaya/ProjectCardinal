"""
Text-to-speech via kokoro_onnx — streams sentence-by-sentence.
Model is loaded lazily.
"""

from __future__ import annotations

import logging
import re
import threading
from typing import AsyncGenerator

import numpy as np

from config.constants import *

logger = logging.getLogger("yui.audio")

# ── Lazy singleton ──────────────────────────────────────
_kokoro = None
_kokoro_lock = threading.Lock()

# TTS output sample rate
TTS_SAMPLE_RATE = 24000
# Default voice preset
TTS_VOICE = "af_heart"

# Model asset filenames (expected in project root or a models/ dir)
_MODEL_FILE = "kokoro-v1.0.onnx"
_VOICES_FILE = "voices-v1.0.bin"


def _get_kokoro():
    """Load kokoro_onnx model (thread-safe, lazy)."""
    global _kokoro
    if _kokoro is not None:
        return _kokoro
    with _kokoro_lock:
        if _kokoro is not None:
            return _kokoro
        from kokoro_onnx import Kokoro
        logger.info("Loading kokoro_onnx model (%s)", _MODEL_FILE)
        _kokoro = Kokoro(_MODEL_FILE, _VOICES_FILE)
        logger.info("kokoro_onnx model loaded")
        return _kokoro


def _split_sentences(text: str) -> list[str]:
    """Split text into sentences on `.`, `!`, `?` boundaries.

    Keeps the delimiter attached to the preceding sentence.
    Strips whitespace and drops empty fragments.
    """
    parts = re.split(r"(?<=[.!?])\s+", text)
    return [p.strip() for p in parts if p.strip()]


async def synthesize(text: str, voice: str = TTS_VOICE) -> AsyncGenerator[bytes, None]:
    """Stream TTS output sentence-by-sentence.

    Yields raw PCM int16 bytes at 24 000 Hz mono for each sentence.

    Parameters
    ----------
    text : str
        Full text to speak.
    voice : str
        Kokoro voice preset name.

    Yields
    ------
    bytes
        Raw PCM int16 audio for one sentence.
    """
    kokoro = _get_kokoro()
    sentences = _split_sentences(text)

    if not sentences:
        return

    for sentence in sentences:
        logger.debug("TTS synthesising: %s", sentence[:60])
        try:
            # kokoro_onnx.Kokoro.create returns (samples_float32, sample_rate)
            samples, _sr = await kokoro.create(sentence, voice=voice, speed=1.0)

            # Convert float32 → int16 PCM bytes
            pcm_int16 = (samples * 32767).clip(-32768, 32767).astype(np.int16)
            yield pcm_int16.tobytes()
        except Exception:
            logger.exception("TTS synthesis failed for sentence: %s", sentence[:60])
            continue
