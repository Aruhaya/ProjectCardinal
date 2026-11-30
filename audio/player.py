"""
Audio output player — plays PCM chunks from TTS via sounddevice.
Supports barge-in interruption.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections import deque
from typing import AsyncGenerator, Optional

import numpy as np
import sounddevice as sd

from config.constants import *

logger = logging.getLogger("yui.audio")

# TTS outputs int16 at 24 kHz
_PLAYBACK_RATE = 24000
_PLAYBACK_DTYPE = "int16"
_BLOCK_SIZE = 2400  # 100 ms at 24 kHz


class AudioPlayer:
    """Plays PCM int16 chunks from an async generator via sounddevice.

    Supports barge-in by calling `stop()` to immediately halt playback.
    """

    def __init__(self) -> None:
        self._stream: Optional[sd.OutputStream] = None
        self._playing = threading.Event()
        self._stop_flag = threading.Event()
        self._lock = threading.Lock()
        self._playback_task: Optional[asyncio.Task] = None

    @property
    def is_playing(self) -> bool:
        """True while audio is actively being played."""
        return self._playing.is_set()

    async def play(self, chunks: AsyncGenerator[bytes, None]) -> None:
        """Play audio chunks from an async generator.

        Each chunk is raw PCM int16 bytes at 24 kHz mono.
        Blocks until all chunks are played or `stop()` is called.

        Parameters
        ----------
        chunks : AsyncGenerator[bytes, None]
            Async generator yielding PCM int16 byte chunks.
        """
        self._stop_flag.clear()
        self._playing.set()

        logger.debug("Playback started")
        try:
            stream = sd.OutputStream(
                samplerate=_PLAYBACK_RATE,
                channels=CHANNELS,
                dtype=_PLAYBACK_DTYPE,
                blocksize=_BLOCK_SIZE,
            )
            with self._lock:
                self._stream = stream

            stream.start()

            async for chunk in chunks:
                if self._stop_flag.is_set():
                    logger.debug("Playback interrupted (barge-in)")
                    break

                # Convert bytes → numpy int16 array and write to stream
                audio = np.frombuffer(chunk, dtype=np.int16)

                # Write in blocks to allow checking stop_flag between writes
                offset = 0
                while offset < len(audio):
                    if self._stop_flag.is_set():
                        break
                    end = min(offset + _BLOCK_SIZE, len(audio))
                    block = audio[offset:end]
                    # Reshape for mono channel
                    stream.write(block.reshape(-1, 1))
                    offset = end
                    # Yield control so stop() can be processed
                    await asyncio.sleep(0)

        except sd.PortAudioError:
            logger.exception("Audio playback device error")
        except Exception:
            logger.exception("Playback error")
        finally:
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
        """Immediately stop playback (barge-in support)."""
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
