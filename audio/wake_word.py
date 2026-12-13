"""
VAD-gated flexible greeting + "Yui" wake-word detector.

Monitors 16 kHz mono float32 audio frames using a low-CPU RMS/webrtcvad speech
gate, transcribes short speech bursts with faster-whisper (tiny, int8 on CPU),
and applies a strict 1-to-3-words-before-Yui gate via `parse_wake_phrase()`.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Callable, Optional

import numpy as np

from config.constants import SAMPLE_RATE

logger = logging.getLogger("yui.audio")

_WAKE_INITIAL_PROMPT = (
    "Hey Yui, Oi Yui, Abe Yui, Good morning Yui, Good evening Yui, "
    "Darling Yui, Yo Yui, Yui"
)
_SINGLE_NAME_VARIANTS = {
    "yui", "ui", "youy", "yooie", "yooi", "yoo-ee", "you-ee",
    "yuri", "huey", "ue", "ewey", "yuvi", "jui", "yoo",
}
_TWO_WORD_VARIANTS = {("you", "e"), ("you", "ee"), ("yoo", "ee")}

_MAX_BURST_SAMPLES = int(SAMPLE_RATE * 3.5)   # 3.5s cap per wake burst
_MIN_BURST_SAMPLES = int(SAMPLE_RATE * 0.35)  # ignore tiny clicks < 350ms
_SILENCE_HANG_SEC = 0.45
_SPEECH_RMS_THRESHOLD = 0.004


def _get_wake_model():
    """Reuse the already-loaded faster-whisper small/int8 CPU model (zero extra RAM)."""
    from audio.stt import _get_model
    return _get_model()


def parse_wake_phrase(transcript: str) -> dict[str, Any]:
    """Check whether *transcript* matches a 1-to-3-word greeting before 'Yui'.

    Rules:
    - 0 words before Yui (e.g. just "Yui") -> IGNORE
    - >3 words before Yui (e.g. "I was talking about Yui yesterday") -> IGNORE
    - 1 to 3 words before Yui -> TRIGGERED, extracting any trailing command.
    """
    raw = (transcript or "").strip()
    if not raw:
        return {"triggered": False, "reason": "empty", "words_before": 0, "transcript": raw}

    # Tokenize keeping word spans in the original string so trailing command keeps punctuation
    tokens = [(m.group(0).lower(), m.start(), m.end()) for m in re.finditer(r"[a-zA-Z0-9'-]+", raw)]
    if not tokens:
        return {"triggered": False, "reason": "no_words", "words_before": 0, "transcript": raw}

    match_idx: int | None = None
    match_end_char: int = 0
    for idx, (word, _s, e) in enumerate(tokens):
        if word in _SINGLE_NAME_VARIANTS:
            match_idx = idx
            match_end_char = e
            break
        if idx + 1 < len(tokens) and (word, tokens[idx + 1][0]) in _TWO_WORD_VARIANTS:
            match_idx = idx
            match_end_char = tokens[idx + 1][2]
            break

    if match_idx is None:
        return {"triggered": False, "reason": "no_wake_name", "words_before": 0, "transcript": raw}

    words_before = match_idx
    if words_before == 0:
        return {
            "triggered": False,
            "reason": "zero_prefix_words",
            "words_before": 0,
            "transcript": raw,
        }
    if words_before > 3:
        return {
            "triggered": False,
            "reason": "too_many_prefix_words",
            "words_before": words_before,
            "transcript": raw,
        }

    trailing = raw[match_end_char:].lstrip(" ,.!?:;-—")
    prefix_words = [t[0] for t in tokens[:match_idx]]
    return {
        "triggered": True,
        "reason": "matched",
        "words_before": words_before,
        "prefix_words": prefix_words,
        "command": trailing.strip(),
        "greeting_only": not bool(trailing.strip()),
        "transcript": raw,
    }


class WakeWordDetector:
    """VAD-gated flexible 'Yui' wake-word detector running in a daemon thread."""

    def __init__(self, callback: Callable[[dict[str, Any]], None]) -> None:
        self._callback = callback
        self._lock = threading.Lock()
        self._active = threading.Event()
        self._paused = threading.Event()
        self._enabled = True
        self._thread: Optional[threading.Thread] = None
        self._frame_queue: list[np.ndarray] = []
        self._queue_event = threading.Event()

        self._speech_buf: list[np.ndarray] = []
        self._speech_samples = 0
        self._in_speech = False
        self._last_speech_ts = 0.0
        self.last_wake_heard: str = ""

        try:
            import webrtcvad
            self._vad = webrtcvad.Vad(2)
        except Exception:
            self._vad = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self._reset_burst()
        logger.info("Wake-word detection %s", "enabled" if self._enabled else "disabled")

    def pause(self) -> None:
        """Pause wake-word processing (e.g. during manual mic capture)."""
        self._paused.set()
        self._reset_burst()

    def resume(self) -> None:
        """Resume wake-word processing after manual capture."""
        self._reset_burst()
        self._paused.clear()

    def start(self) -> None:
        """Begin background wake-word monitoring thread and pre-warm model."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._active.set()
        threading.Thread(target=_get_wake_model, daemon=True, name="wake-model-prewarm").start()
        self._thread = threading.Thread(target=self._run, daemon=True, name="wake-word")
        self._thread.start()
        logger.info("Flexible 'Yui' wake-word detector started (1-3 prefix words gate)")

    def stop(self) -> None:
        """Signal the background thread to exit."""
        self._active.clear()
        self._queue_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self._reset_burst()
        logger.info("Wake-word detector stopped")

    def feed(self, frame: np.ndarray) -> None:
        """Enqueue a float32 audio frame (16 kHz mono) for wake-word monitoring."""
        if not self._enabled or self._paused.is_set() or not self._active.is_set():
            return
        with self._lock:
            self._frame_queue.append(frame)
        self._queue_event.set()

    def predict(self, pcm_int16: np.ndarray) -> dict[str, float]:
        """Headless speech-gate check on a 16 kHz int16 frame."""
        if pcm_int16 is None or len(pcm_int16) == 0:
            return {"yui_vad": 0.0}
        f32 = pcm_int16.astype(np.float32) / 32768.0
        return {"yui_vad": 1.0 if self._is_speech(f32) else 0.0}

    def _reset_burst(self) -> None:
        with self._lock:
            self._frame_queue.clear()
        self._speech_buf.clear()
        self._speech_samples = 0
        self._in_speech = False
        self._last_speech_ts = 0.0

    def _is_speech(self, frame: np.ndarray) -> bool:
        if len(frame) == 0:
            return False
        rms = float(np.sqrt(np.mean(frame * frame)))
        if rms < _SPEECH_RMS_THRESHOLD:
            return False
        if self._vad is not None and len(frame) >= 480:
            try:
                pcm16 = (np.clip(frame[:480], -1.0, 1.0) * 32767).astype(np.int16).tobytes()
                return bool(self._vad.is_speech(pcm16, SAMPLE_RATE))
            except Exception:
                pass
        return True

    def _transcribe_burst(self, audio: np.ndarray) -> str:
        model = _get_wake_model()
        segments, _ = model.transcribe(
            audio,
            language="en",
            beam_size=1,
            best_of=1,
            initial_prompt=_WAKE_INITIAL_PROMPT,
            vad_filter=False,
        )
        return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()

    def _process_burst(self, audio: np.ndarray) -> None:
        if len(audio) < _MIN_BURST_SAMPLES:
            return
        try:
            transcript = self._transcribe_burst(audio)
        except Exception:
            logger.debug("Wake burst transcription failed", exc_info=True)
            return

        if not transcript:
            return

        parsed = parse_wake_phrase(transcript)
        if parsed["triggered"]:
            self.last_wake_heard = f"{transcript} -> TRIGGERED"
            logger.info(
                "Wake heard: %r -> TRIGGERED (prefix=%s, cmd=%r)",
                transcript,
                parsed["prefix_words"],
                parsed["command"],
            )
            try:
                self._callback(parsed)
            except Exception:
                logger.exception("Wake-word callback error")
        else:
            self.last_wake_heard = f"{transcript} -> IGNORED ({parsed['reason']})"
            logger.info("Wake heard: %r -> IGNORED (%s)", transcript, parsed["reason"])

    def _run(self) -> None:
        while self._active.is_set():
            self._queue_event.wait(timeout=0.25)
            self._queue_event.clear()

            if not self._enabled or self._paused.is_set():
                continue

            with self._lock:
                frames = self._frame_queue
                self._frame_queue = []

            now = time.monotonic()
            for frame in frames:
                speech = self._is_speech(frame)
                if speech:
                    self._in_speech = True
                    self._last_speech_ts = now
                    self._speech_buf.append(frame)
                    self._speech_samples += len(frame)
                    if self._speech_samples >= _MAX_BURST_SAMPLES:
                        burst = np.concatenate(self._speech_buf)
                        self._speech_buf.clear()
                        self._speech_samples = 0
                        self._in_speech = False
                        self._process_burst(burst)
                elif self._in_speech:
                    self._speech_buf.append(frame)
                    self._speech_samples += len(frame)
                    if (now - self._last_speech_ts) >= _SILENCE_HANG_SEC:
                        burst = np.concatenate(self._speech_buf)
                        self._speech_buf.clear()
                        self._speech_samples = 0
                        self._in_speech = False
                        self._process_burst(burst)
