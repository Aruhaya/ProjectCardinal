"""
Audio output player — plays PCM chunks from TTS via sounddevice.
Supports automatic sample-rate resampling, live RMS callbacks, and barge-in interruption.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import AsyncGenerator, Callable, Optional

import numpy as np
import sounddevice as sd

from config.constants import CHANNELS

logger = logging.getLogger("yui.audio")

_TTS_RATE = 24000
_BLOCK_SIZE = 2400  # 100 ms at 24 kHz


def resample_float32(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Linearly resample a 1-D float32 array from *src_rate* to *dst_rate*."""
    if src_rate == dst_rate or len(samples) == 0:
        return samples.astype(np.float32, copy=False)
    dst_len = max(1, int(round(len(samples) * dst_rate / src_rate)))
    x_old = np.linspace(0.0, 1.0, len(samples), endpoint=False)
    x_new = np.linspace(0.0, 1.0, dst_len, endpoint=False)
    return np.interp(x_new, x_old, samples).astype(np.float32)


class AudioPlayer:
    """Plays PCM int16 chunks from an async generator via sounddevice."""

    def __init__(self) -> None:
        self._stream: Optional[sd.OutputStream] = None
        self._playing = threading.Event()
        self._stop_flag = threading.Event()
        self._lock = threading.Lock()
        self._level_callback: Optional[Callable[[float], None]] = None

    def on_level(self, callback: Optional[Callable[[float], None]]) -> None:
        self._level_callback = callback

    @property
    def is_playing(self) -> bool:
        return self._playing.is_set()

    @staticmethod
    def _pick_output_rate() -> int:
        try:
            dev = sd.query_devices(kind="output")
            native = int(dev.get("default_samplerate", _TTS_RATE))
            logger.info("Output device: %s (native_rate=%d)", dev.get("name"), native)
            # Prefer 24 kHz if supported, otherwise native rate
            try:
                sd.check_output_settings(samplerate=_TTS_RATE, channels=CHANNELS, dtype="float32")
                return _TTS_RATE
            except Exception:
                return native
        except Exception:
            return _TTS_RATE

    async def play(self, chunks: AsyncGenerator[bytes, None]) -> None:
        self._stop_flag.clear()
        self._playing.set()
        play_rate = self._pick_output_rate()
        block_samples = max(256, int(play_rate * 0.1))

        logger.debug("Playback started (rate=%d)", play_rate)
        try:
            stream = sd.OutputStream(
                samplerate=play_rate,
                channels=CHANNELS,
                dtype="float32",
                blocksize=block_samples,
            )
            with self._lock:
                self._stream = stream

            stream.start()

            async for chunk in chunks:
                if self._stop_flag.is_set():
                    logger.debug("Playback interrupted (barge-in)")
                    break

                samples = np.frombuffer(chunk, dtype=np.int16).astype(np.float32) / 32768.0
                if play_rate != _TTS_RATE:
                    samples = resample_float32(samples, _TTS_RATE, play_rate)

                offset = 0
                while offset < len(samples):
                    if self._stop_flag.is_set():
                        break
                    end = min(offset + block_samples, len(samples))
                    block = samples[offset:end]
                    if self._level_callback is not None and len(block) > 0:
                        rms = float(np.sqrt(np.mean(block * block)))
                        self._level_callback(min(1.0, rms * 4.0))
                    await asyncio.to_thread(stream.write, block.reshape(-1, 1))
                    offset = end

        except sd.PortAudioError:
            logger.exception("Audio playback device error")
        except Exception:
            logger.exception("Playback error")
        finally:
            if self._level_callback is not None:
                self._level_callback(0.0)
            with self._lock:
                if self._stream is not None:
                    try:
                        self._stream.stop()
                        self._stream.close()
                    except Exception:
                        pass
                    self._stream = None
            self._playing.clear()
            logger.debug("Playback finished")

    def stop(self) -> None:
        self._stop_flag.set()
        with self._lock:
            if self._stream is not None:
                try:
                    self._stream.abort()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
        self._playing.clear()
        logger.debug("Player stopped (barge-in)")
