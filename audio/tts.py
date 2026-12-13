"""
Text-to-speech via kokoro_onnx — expressive prosody + clause streaming at 24 kHz.
Supports dynamic voice listing from voices-v1.0.bin and persisted user prefs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from pathlib import Path
from typing import AsyncGenerator

import numpy as np

from audio.prosody import (
    SmartClauseChunker,
    parse_prosody_segments,
    pause_ms_for_punctuation,
    stitch_audio_segments,
    trim_edge_silence,
)
from audio.text_normalizer import normalize_for_speech
from config.settings import PROJECT_ROOT, get_settings

logger = logging.getLogger("yui.audio")

_kokoro = None
_kokoro_lock = threading.Lock()

TTS_SAMPLE_RATE = 24000
DEFAULT_VOICE = "af_heart"
FALLBACK_VOICE = "af_bella"
DEFAULT_SPEED = 1.05
_PREFS_PATH = PROJECT_ROOT / "data" / "user_prefs.json"


def _get_kokoro():
    """Load kokoro_onnx model (thread-safe, lazy)."""
    global _kokoro
    if _kokoro is not None:
        return _kokoro
    with _kokoro_lock:
        if _kokoro is not None:
            return _kokoro
        from kokoro_onnx import Kokoro
        settings = get_settings()
        model_path = settings.yui_kokoro_model_path
        voices_path = settings.yui_kokoro_voices_path
        logger.info("Loading kokoro_onnx model (%s, %s)", model_path, voices_path)
        _kokoro = Kokoro(model_path, voices_path)
        logger.info("kokoro_onnx model loaded")
        return _kokoro


def get_available_voices() -> list[str]:
    """Read all available voice names dynamically from voices-v1.0.bin."""
    settings = get_settings()
    voices_path = Path(settings.yui_kokoro_voices_path)
    if _kokoro is not None and hasattr(_kokoro, "get_voices"):
        try:
            return sorted(list(_kokoro.get_voices()))
        except Exception:
            pass
    if voices_path.exists():
        try:
            with np.load(str(voices_path), allow_pickle=False) as data:
                return sorted(list(data.files))
        except Exception as exc:
            logger.warning("Failed to read voices archive: %s", exc)
    return [DEFAULT_VOICE, FALLBACK_VOICE]


def get_voice_prefs() -> dict[str, object]:
    """Load persisted voice & speed from data/user_prefs.json."""
    voices = get_available_voices()
    default_voice = DEFAULT_VOICE if DEFAULT_VOICE in voices else (
        FALLBACK_VOICE if FALLBACK_VOICE in voices else (voices[0] if voices else DEFAULT_VOICE)
    )
    prefs: dict[str, object] = {"voice": default_voice, "speed": DEFAULT_SPEED}
    if _PREFS_PATH.exists():
        try:
            raw = json.loads(_PREFS_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                v = str(raw.get("voice", default_voice))
                if not voices or v in voices:
                    prefs["voice"] = v
                sp = float(raw.get("speed", DEFAULT_SPEED))
                prefs["speed"] = round(max(0.85, min(1.25, sp)), 2)
        except Exception:
            pass
    return prefs


def set_voice_prefs(voice: str | None = None, speed: float | None = None) -> dict[str, object]:
    """Persist voice and/or speed into data/user_prefs.json."""
    current = get_voice_prefs()
    voices = get_available_voices()
    if voice is not None:
        v = voice.strip()
        if voices and v not in voices:
            raise ValueError(f"Unknown voice '{v}'. Available: {', '.join(voices[:10])}")
        current["voice"] = v
    if speed is not None:
        current["speed"] = round(max(0.85, min(1.25, float(speed))), 2)

    _PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    existing: dict = {}
    if _PREFS_PATH.exists():
        try:
            existing = json.loads(_PREFS_PATH.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
    existing.update(current)
    _PREFS_PATH.write_text(json.dumps(existing, indent=2), encoding="utf-8")
    return current


def _sanitize_for_speech(text: str) -> str:
    cleaned = re.sub(r"\(\s*[A-Z0-9_]{3,}\s*\)", "", text)
    cleaned = re.sub(r"\b(?:GPU_TEMP_C|CPU_TEMP_C|gpu_temp_c|cpu_temp_c)\b", "", cleaned)
    return cleaned.strip()


def synthesize_clause_sync(
    clause: str,
    voice: str | None = None,
    speed: float | None = None,
    include_pause: bool = True,
) -> bytes:
    """Synchronously synthesize one prosody-parsed clause to 24 kHz mono PCM int16."""
    clean_clause = _sanitize_for_speech(clause)
    if not clean_clause:
        return b""

    kokoro = _get_kokoro()
    prefs = get_voice_prefs()
    active_voice = voice or str(prefs["voice"])
    base_speed = float(speed if speed is not None else prefs["speed"])

    segments = parse_prosody_segments(clean_clause, base_speed=base_speed)
    if not segments:
        return b""

    rendered: list[tuple[np.ndarray, int]] = []
    for seg in segments:
        if not seg.text.strip():
            continue
        try:
            samples, _sr = kokoro.create(seg.text, voice=active_voice, speed=seg.speed, trim=True)
        except TypeError:
            samples, _sr = kokoro.create(seg.text, voice=active_voice, speed=seg.speed)
        arr = trim_edge_silence(
            samples.astype(np.float32, copy=False),
            sample_rate=TTS_SAMPLE_RATE,
            threshold=0.004,
            pad_ms=12,
        )
        if len(arr) == 0:
            continue
        if seg.gain_db != 0.0:
            arr = arr * float(10.0 ** (seg.gain_db / 20.0))
        rendered.append((arr, seg.pre_pause_ms if seg.is_stressed else 0))

    stitched = stitch_audio_segments(rendered, sample_rate=TTS_SAMPLE_RATE, crossfade_ms=12.0)
    if len(stitched) == 0:
        return b""

    if include_pause:
        tail_ms = pause_ms_for_punctuation(clean_clause)
        tail = np.zeros(int(TTS_SAMPLE_RATE * tail_ms / 1000.0), dtype=np.float32)
        stitched = np.concatenate([stitched, tail])

    pcm_int16 = (stitched * 32767).clip(-32768, 32767).astype(np.int16)
    return pcm_int16.tobytes()


async def synthesize(
    text: str,
    voice: str | None = None,
    speed: float | None = None,
) -> AsyncGenerator[bytes, None]:
    """Stream expressive TTS output clause-by-clause as 24 kHz mono PCM int16."""
    normalized = normalize_for_speech(text)
    chunker = SmartClauseChunker()
    clauses = chunker.feed(normalized) + chunker.flush()
    for clause in clauses:
        try:
            pcm = await asyncio.to_thread(synthesize_clause_sync, clause, voice, speed, True)
            if pcm:
                yield pcm
        except Exception:
            logger.exception("TTS synthesis failed for clause: %s", clause[:60])
            continue
