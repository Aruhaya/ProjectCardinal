"""Cycle 4 verification: expressive Kokoro prosody, smart clause chunker, pipelined TTS, and live persona."""

from __future__ import annotations

import asyncio
import json
import time
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from audio.audio_manager import AudioManager
from audio.prosody import (
    SmartClauseChunker,
    parse_prosody_segments,
    pause_ms_for_punctuation,
)
from audio.tts import TTS_SAMPLE_RATE, synthesize_clause_sync
from brain.budget_tracker import BudgetTracker
from brain.gemini_client import GeminiClient
from brain.ollama_client import OllamaClient
from brain.router import IntentRouter
from config.settings import PROJECT_ROOT


def test_prosody_parser_stretches_stress_and_roleplay_filter():
    # Roleplay action verbs stripped, vocal stress italics preserved
    cleaned = IntentRouter._clean_output("*sighs heavily* You think *I* am the problem? *chuckles*")
    assert "sighs" not in cleaned.lower()
    assert "chuckles" not in cleaned.lower()
    assert "*I*" in cleaned

    segs = parse_prosody_segments(
        "Let's seeeeee... You think *I* am the problem? Yoooooo, that's actually insane!",
        base_speed=1.0,
    )
    assert any(s.is_stretched and s.text.lower().startswith("see") and 0.68 <= s.speed <= 0.80 for s in segs)
    assert any(s.is_stressed and s.text == "I" and s.pre_pause_ms == 45 and s.gain_db >= 2.5 for s in segs)
    assert any(s.is_stretched and s.text.lower().startswith("yo") for s in segs)
    assert all("*" not in s.text for s in segs)


def test_kokoro_dry_run_prosody_synthesis():
    phrase = "Let's seeeeee... You think *I* am the problem? Yoooooo, that's actually insane!"
    pcm = synthesize_clause_sync(phrase, voice="af_heart", speed=1.05, include_pause=True)
    assert len(pcm) > TTS_SAMPLE_RATE  # > 0.5s of int16 audio
    arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    assert not np.isnan(arr).any()
    assert np.max(np.abs(arr)) <= 0.99

    # Stretched clause should be measurably longer than unstretched baseline
    pcm_stretched = synthesize_clause_sync("seeeeee", voice="af_heart", speed=1.0, include_pause=False)
    pcm_normal = synthesize_clause_sync("see", voice="af_heart", speed=1.0, include_pause=False)
    assert len(pcm_stretched) > len(pcm_normal)


@pytest.mark.asyncio
async def test_smart_clause_chunker_and_pipelined_overlap():
    chunker = SmartClauseChunker()
    tokens = ["Uhh... ", "we ", "got ", "a ", "problem, ", "and ", "it's ", "not ", "small! ", "Wait— ", "hold ", "on."]
    clauses: list[str] = []
    for tok in tokens:
        clauses.extend(chunker.feed(tok))
    clauses.extend(chunker.flush())

    assert clauses[0] == "Uhh..."
    assert pause_ms_for_punctuation("Uhh...") == 280
    assert pause_ms_for_punctuation("hello,") == 110
    assert pause_ms_for_punctuation("what?") == 200
    assert pause_ms_for_punctuation("wait—") == 150
    assert pause_ms_for_punctuation("done.") == 220

    # Verify producer-consumer pipeline overlaps synthesis and playback
    def fake_synth(clause: str) -> bytes:
        time.sleep(0.15)
        return np.zeros(2400, dtype=np.int16).tobytes()

    async def fake_play(chunks):
        async for _c in chunks:
            await asyncio.sleep(0.15)

    mgr = AudioManager()
    mgr._player.play = fake_play
    q: asyncio.Queue[str | None] = asyncio.Queue()
    for c in ("Clause one.", "Clause two.", "Clause three."):
        await q.put(c)
    await q.put(None)

    t0 = time.perf_counter()
    with patch("audio.audio_manager.synthesize_clause_sync", side_effect=fake_synth):
        await mgr.speak_stream(q)
    elapsed = time.perf_counter() - t0
    # Sequential would be 3*(0.15+0.15) = 0.90s; overlapped should be ~0.60s
    assert elapsed < 0.78, f"Pipeline did not overlap effectively: {elapsed:.2f}s"


@pytest.mark.asyncio
async def test_live_cycle4_persona_prompts(tmp_path):
    tracker = BudgetTracker(db_path=tmp_path / "c4_budget.db")
    ollama = OllamaClient()
    gemini = GeminiClient(api_key="")
    router = IntentRouter(ollama=ollama, gemini=gemini, budget=tracker)

    prompts = {
        "greeting": "hi",
        "thinking": "what should we work on tonight?",
        "teasing": "you think you're smarter than me?",
    }
    samples: dict[str, str] = {}
    for key, p in prompts.items():
        r = await router.get_response(p, conversation_history=[])
        assert r.source == "local"
        assert len(r.text) > 0
        for banned in ("as an ai", "language model", "how can i help", "rough day"):
            assert banned not in r.text.lower()
        samples[key] = r.text

    out = PROJECT_ROOT / "data" / "cycle4_persona_samples.json"
    out.write_text(json.dumps(samples, indent=2), encoding="utf-8")
