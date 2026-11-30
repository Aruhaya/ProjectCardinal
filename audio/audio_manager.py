"""
AudioManager — orchestrates mic input, wake-word detection, STT, TTS, and
barge-in for the Yui voice assistant.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Callable, Coroutine, Optional

import numpy as np
import sounddevice as sd

from config.settings import get_settings
from config.constants import (
    SAMPLE_RATE,
    CHANNELS,
    STATE_IDLE,
    STATE_LISTENING,
    STATE_THINKING,
    STATE_SPEAKING,
)

from audio.hotkey_listener import HotkeyListener
from audio.wake_word import WakeWordDetector
from audio.stt import VADEndpointer, transcribe
from audio.tts import synthesize
from audio.player import AudioPlayer

logger = logging.getLogger("yui.audio")

# How many samples per mic callback (~30 ms at 16 kHz)
_MIC_BLOCK_SIZE = int(SAMPLE_RATE * 0.03)


class AudioManager:
    """Central orchestrator for the Yui audio pipeline.

    Manages:
    - Microphone input stream (sounddevice)
    - Wake-word detection (always running)
    - VAD + STT transcription
    - TTS playback with barge-in

    Usage::

        mgr = AudioManager()
        mgr.on_utterance(my_callback)   # callback(text: str) -> Coroutine
        await mgr.start()
        ...
        await mgr.stop()
    """

    def __init__(self) -> None:
        self._settings = get_settings()

        # State
        self._state: str = STATE_IDLE
        self._state_lock = threading.Lock()
        self._utterance_callback: Optional[Callable[[str], Coroutine]] = None

        # Components
        self._player = AudioPlayer()
        self._vad = VADEndpointer()
        self._wake_word = WakeWordDetector(callback=self._on_wake)
        self._hotkey = HotkeyListener(callback=self._on_hotkey_toggle)

        # Mic stream
        self._mic_stream: Optional[sd.InputStream] = None

        # Listening gate: set when user has been activated (wake word / hotkey)
        self._listening = threading.Event()

        # Event loop reference for scheduling coroutines from sync callbacks
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    # ── Properties ──────────────────────────────────────

    @property
    def state(self) -> str:
        """Current pipeline state: idle / listening / processing / speaking."""
        return self._state

    # ── Public API ──────────────────────────────────────

    def on_utterance(self, callback: Callable[[str], Coroutine]) -> None:
        """Register a callback invoked with the transcribed utterance text.

        The callback should be an async function (coroutine function).
        """
        self._utterance_callback = callback

    async def start(self) -> None:
        """Start all audio subsystems."""
        self._loop = asyncio.get_running_loop()

        # Start wake-word detector (always listening)
        self._wake_word.start()

        # Start hotkey listener
        self._hotkey.start()

        # Open mic input stream
        self._mic_stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            blocksize=_MIC_BLOCK_SIZE,
            callback=self._mic_callback,
        )
        self._mic_stream.start()

        self._set_state(STATE_IDLE)
        logger.info("AudioManager started")

    async def stop(self) -> None:
        """Shut down all audio subsystems gracefully."""
        # Stop mic
        if self._mic_stream is not None:
            self._mic_stream.stop()
            self._mic_stream.close()
            self._mic_stream = None

        # Stop components
        self._hotkey.stop()
        self._wake_word.stop()
        self._player.stop()

        self._set_state(STATE_IDLE)
        logger.info("AudioManager stopped")

    async def speak(self, text: str) -> None:
        """Synthesise and play text via TTS.

        Can be interrupted by barge-in (user starts speaking).
        """
        self._set_state(STATE_SPEAKING)
        try:
            await self._player.play(synthesize(text))
        finally:
            if self._state == STATE_SPEAKING:
                self._set_state(STATE_IDLE)

    # ── State management ────────────────────────────────

    def _set_state(self, new_state: str) -> None:
        with self._state_lock:
            old = self._state
            self._state = new_state
        if old != new_state:
            logger.info("State: %s → %s", old, new_state)

    # ── Mic callback (runs in audio thread) ─────────────

    def _mic_callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        """Called by sounddevice for each mic block."""
        if status:
            logger.warning("Mic status: %s", status)

        # Copy the frame (indata is a view that may be reused)
        frame = indata[:, 0].copy()  # mono float32

        # Always feed wake-word detector
        self._wake_word.feed(frame)

        # If actively listening, also feed VAD/STT pipeline
        if self._listening.is_set():
            # Barge-in: if TTS is playing and speech is detected, stop playback
            if self._player.is_playing:
                # Quick VAD check on this frame
                utterance = self._vad.feed(frame)
                if self._vad.has_speech:
                    logger.info("Barge-in detected — stopping TTS")
                    self._player.stop()
                    # Keep the VAD running so the utterance is captured
                if utterance is not None:
                    self._handle_utterance(utterance)
            else:
                utterance = self._vad.feed(frame)
                if utterance is not None:
                    self._handle_utterance(utterance)

    # ── Wake / Hotkey triggers ──────────────────────────

    def _on_wake(self) -> None:
        """Called by wake-word detector when the wake word is heard."""
        logger.info("Wake word activated")
        self._activate_listening()

    def _on_hotkey_toggle(self) -> None:
        """Called by hotkey listener on Ctrl+Shift+Y."""
        if self._listening.is_set():
            logger.info("Hotkey: deactivating listening")
            self._listening.clear()
            self._vad.reset()
            self._set_state(STATE_IDLE)
        else:
            logger.info("Hotkey: activating listening")
            self._activate_listening()

    def _activate_listening(self) -> None:
        """Switch to active listening mode."""
        self._listening.set()
        self._vad.reset()
        self._set_state(STATE_LISTENING)

    # ── Utterance handling ──────────────────────────────

    def _handle_utterance(self, audio: np.ndarray) -> None:
        """Transcribe and dispatch an utterance (called from audio thread)."""
        self._set_state(STATE_THINKING)
        # Deactivate listening while processing
        self._listening.clear()

        # Run transcription in a thread to avoid blocking the audio callback
        threading.Thread(
            target=self._transcribe_and_dispatch,
            args=(audio,),
            daemon=True,
            name="stt-dispatch",
        ).start()

    def _transcribe_and_dispatch(self, audio: np.ndarray) -> None:
        """Transcribe audio and invoke the utterance callback."""
        try:
            text = transcribe(audio)
            if not text:
                logger.debug("Empty transcription, returning to idle")
                self._set_state(STATE_IDLE)
                return

            logger.info("Transcribed: %s", text[:100])

            if self._utterance_callback is not None and self._loop is not None:
                future = asyncio.run_coroutine_threadsafe(
                    self._utterance_callback(text), self._loop
                )
                # Don't block waiting for the callback — it may trigger speak()
        except Exception:
            logger.exception("Transcription / dispatch error")
        finally:
            # Re-activate listening after processing unless we're speaking
            if self._state != STATE_SPEAKING:
                self._activate_listening()
