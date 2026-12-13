"""Phase 2: Headless voice pipeline round-trip (TTS -> WAV -> STT) & barge-in tests."""

from __future__ import annotations

import asyncio
import inspect
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from audio.player import AudioPlayer
from audio.stt import transcribe
from audio.tts import TTS_SAMPLE_RATE, synthesize
from config.constants import SAMPLE_RATE


@pytest.mark.asyncio
async def test_tts_to_wav_to_stt_roundtrip(tmp_path):
    phrase = "Project Yui systems are online and ready."
    wav_path = tmp_path / "tts_roundtrip.wav"

    try:
        # Synthesize sentence-by-sentence via kokoro-onnx
        pcm_chunks: list[bytes] = []
        async for chunk in synthesize(phrase):
            pcm_chunks.append(chunk)

        assert len(pcm_chunks) > 0, "TTS produced no audio chunks"
        raw_pcm = b"".join(pcm_chunks)

        # Write temporary 24 kHz mono WAV file
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)  # int16
            wf.setframerate(TTS_SAMPLE_RATE)
            wf.writeframes(raw_pcm)

        assert wav_path.exists() and wav_path.stat().st_size > 1000

        # Read WAV back and resample 24 kHz -> 16 kHz float32 for faster-whisper
        with wave.open(str(wav_path), "rb") as wf:
            frames = wf.readframes(wf.getnframes())
            sr = wf.getframerate()

        samples_24k = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        target_len = int(len(samples_24k) * SAMPLE_RATE / sr)
        samples_16k = np.interp(
            np.linspace(0, len(samples_24k) - 1, target_len),
            np.arange(len(samples_24k)),
            samples_24k,
        ).astype(np.float32)

        text = transcribe(samples_16k).lower()
        assert any(w in text for w in ("online", "ready", "system", "systems")), (
            f"Unexpected STT transcription: {text!r}"
        )
    finally:
        if wav_path.exists():
            wav_path.unlink()


@pytest.mark.asyncio
async def test_audio_player_barge_in():
    player = AudioPlayer()
    consumed = 0

    async def fake_chunks():
        nonlocal consumed
        for _ in range(10):
            consumed += 1
            yield (np.zeros(2400, dtype=np.int16)).tobytes()
            await asyncio.sleep(0.02)

    mock_stream = MagicMock()
    with patch("audio.player.sd.OutputStream", return_value=mock_stream):
        play_task = asyncio.create_task(player.play(fake_chunks()))
        await asyncio.sleep(0.05)
        player.stop()
        await play_task

    assert player.is_playing is False
    assert consumed < 10, "Barge-in stop() should interrupt chunk playback early"


def test_wake_word_onnx_headless_predict():
    from audio.wake_word import WakeWordDetector

    triggered = []
    detector = WakeWordDetector(callback=lambda: triggered.append(True))
    silent_frame = np.zeros(1280, dtype=np.int16)
    scores = detector.predict(silent_frame)
    assert isinstance(scores, dict)
    assert len(scores) >= 1
    assert all(0.0 <= float(v) <= 1.0 for v in scores.values())
    assert triggered == []
