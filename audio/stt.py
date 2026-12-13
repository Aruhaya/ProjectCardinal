"""
Speech-to-text via faster-whisper with VAD-based endpoint detection.
Model is loaded lazily as a singleton.
"""

from __future__ import annotations

import io
import logging
import struct
import threading
from typing import Optional

import numpy as np
import webrtcvad

from config.settings import get_settings
from config.constants import (
    SAMPLE_RATE,
    VAD_FRAME_MS,
    SILENCE_THRESHOLD_MS,
)

logger = logging.getLogger("yui.audio")

# ── Singleton whisper model ─────────────────────────────
_model = None
_model_lock = threading.Lock()


def _get_model():
    """Lazy-load faster-whisper model (thread-safe singleton)."""
    global _model
    if _model is not None:
        return _model
    with _model_lock:
        if _model is not None:
            return _model
        from faster_whisper import WhisperModel
        settings = get_settings()
        logger.info(
            "Loading faster-whisper model=%s device=%s compute=%s",
            settings.yui_stt_model,
            settings.yui_stt_device,
            settings.yui_stt_compute,
        )
        try:
            _model = WhisperModel(
                settings.yui_stt_model,
                device=settings.yui_stt_device,
                compute_type=settings.yui_stt_compute,
            )
        except Exception as exc:
            if settings.yui_stt_device != "cpu":
                logger.warning(
                    "faster-whisper failed on device=%s (%s); falling back to cpu/int8",
                    settings.yui_stt_device,
                    exc,
                )
                _model = WhisperModel(
                    settings.yui_stt_model,
                    device="cpu",
                    compute_type="int8",
                )
            else:
                raise
        logger.info("faster-whisper model loaded")
        return _model


# ── VAD endpoint detector ──────────────────────────────

class VADEndpointer:
    """Accumulate float32 audio frames and detect speech / silence boundaries.

    Call `feed(frame)` with 16 kHz float32 mono frames.  When a full utterance
    is detected (speech followed by >= SILENCE_THRESHOLD_MS of silence), the
    buffered audio is returned by `get_utterance()`.
    """

    def __init__(self, silence_threshold_ms: int = 1500) -> None:
        self._vad = webrtcvad.Vad(2)  # aggressiveness 0-3
        self._frame_bytes = int(SAMPLE_RATE * VAD_FRAME_MS / 1000) * 2  # int16 bytes
        self._frame_samples = int(SAMPLE_RATE * VAD_FRAME_MS / 1000)
        self._silence_frames_needed = max(1, int(silence_threshold_ms / VAD_FRAME_MS))

        self._buffer: list[np.ndarray] = []
        self._raw_buf = np.array([], dtype=np.float32)
        self._speech_started = False
        self._silence_count = 0

    def reset(self) -> None:
        self._buffer.clear()
        self._raw_buf = np.array([], dtype=np.float32)
        self._speech_started = False
        self._silence_count = 0

    def feed(self, frame: np.ndarray) -> Optional[np.ndarray]:
        """Feed float32 audio and return a complete utterance (or None).

        Returns
        -------
        np.ndarray or None
            The full utterance as float32 at 16 kHz if endpoint detected, else None.
        """
        self._raw_buf = np.concatenate([self._raw_buf, frame])

        result = None
        while len(self._raw_buf) >= self._frame_samples:
            chunk = self._raw_buf[: self._frame_samples]
            self._raw_buf = self._raw_buf[self._frame_samples:]

            # Convert to int16 for webrtcvad with safe [-1.0, 1.0] clipping
            rms = float(np.sqrt(np.mean(chunk * chunk))) if len(chunk) > 0 else 0.0
            pcm_int16 = (np.clip(chunk, -1.0, 1.0) * 32767.0).astype(np.int16)
            raw_bytes = pcm_int16.tobytes()

            is_speech = (rms >= 0.004) and bool(self._vad.is_speech(raw_bytes, SAMPLE_RATE))

            if is_speech:
                self._speech_started = True
                self._silence_count = 0
                self._buffer.append(chunk)
            elif self._speech_started:
                self._silence_count += 1
                self._buffer.append(chunk)  # keep trailing silence for context

                if self._silence_count >= self._silence_frames_needed:
                    # Endpoint reached — return the utterance
                    result = np.concatenate(self._buffer)
                    self.reset()
                    break  # return one utterance at a time

        return result

    def flush(self) -> Optional[np.ndarray]:
        """Force-return any accumulated speech buffer (used on manual mic_stop)."""
        if not self._buffer:
            self.reset()
            return None
        result = np.concatenate(self._buffer)
        self.reset()
        return result

    @property
    def has_speech(self) -> bool:
        """True if speech has been detected in the current segment."""
        return self._speech_started


# ── Public transcribe API ──────────────────────────────

def transcribe(audio: np.ndarray) -> str:
    """Transcribe a float32 16 kHz mono utterance to text.

    Parameters
    ----------
    audio : np.ndarray
        Audio waveform, float32, 16 kHz mono.

    Returns
    -------
    str
        Transcribed text (stripped).
    """
    model = _get_model()

    segments, info = model.transcribe(
        audio,
        language="en",
        beam_size=5,
        vad_filter=True,
        vad_parameters=dict(
            min_silence_duration_ms=500,
        ),
    )

    text = " ".join(seg.text.strip() for seg in segments).strip()
    logger.debug("STT result (%0.1fs audio): %s", len(audio) / SAMPLE_RATE, text)
    return text
