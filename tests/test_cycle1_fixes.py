"""Cycle 1 verification tests: deterministic Tier 1 pre-router, audio resampling, and Electron overlay."""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import AsyncMock

import numpy as np
import pytest

from audio.player import resample_float32
from audio.tts import synthesize
from backend.orchestrator import Orchestrator
from config.settings import PROJECT_ROOT, get_settings


@pytest.mark.asyncio
async def test_deterministic_tier1_stats_and_diary_fast(tmp_path):
    settings = get_settings()
    orig_diary = settings.yui_diary_path
    temp_diary = tmp_path / "cycle1_diary.txt"
    temp_diary.write_text("", encoding="utf-8")
    settings.yui_diary_path = str(temp_diary)

    try:
        orch = Orchestrator()
        # Mock ollama_client so we measure pure deterministic tool execution (<500ms)
        orch.ollama_client = AsyncMock()
        orch.ollama_client.get_banter_model = lambda: "richardyoung/llama-3.1-8b-instruct-abliterated:latest"
        orch.ollama_client.chat = AsyncMock(side_effect=lambda msgs, **kw: msgs[-1]["content"])

        t0 = time.perf_counter()
        res_stats = await orch._try_deterministic_tier1("check my system stats and cpu", [], "sys")
        dt_stats = time.perf_counter() - t0
        assert res_stats is not None
        assert "CPU Usage:" in res_stats[0]
        assert dt_stats < 4.0  # psutil + nvidia-smi + WMI thermal check

        t1 = time.perf_counter()
        res_empty = await orch._try_deterministic_tier1("read your diary", [], "sys")
        assert (time.perf_counter() - t1) < 0.5
        assert res_empty is not None
        assert "currently empty" in res_empty[0].lower()

        t2 = time.perf_counter()
        res_write = await orch._try_deterministic_tier1(
            "write in diary that Cycle 1 deterministic test passed", [], "sys"
        )
        assert (time.perf_counter() - t2) < 0.5
        assert res_write is not None
        assert "Cycle 1 deterministic test passed" in temp_diary.read_text(encoding="utf-8")
    finally:
        settings.yui_diary_path = orig_diary


@pytest.mark.asyncio
async def test_audio_resample_48k_to_16k_and_kokoro_synth():
    # 0.1s sine wave at 48 kHz -> 1600 samples at 16 kHz
    t = np.linspace(0, 0.1, 4800, endpoint=False, dtype=np.float32)
    sig_48k = np.sin(2 * np.pi * 440.0 * t).astype(np.float32)
    sig_16k = resample_float32(sig_48k, 48000, 16000)
    assert len(sig_16k) == 1600
    assert sig_16k.dtype == np.float32

    chunks = []
    async for ch in synthesize("Voice output check."):
        chunks.append(ch)
    assert len(chunks) > 0
    assert len(b"".join(chunks)) > 1000


def test_electron_main_js_no_ghost_titlebar_and_fixed_bounds():
    main_js = (PROJECT_ROOT / "desktop" / "main.js").read_text(encoding="utf-8")
    assert 'title: ""' in main_js
    assert "resizable: false" in main_js
    assert "transparent: true" in main_js
    assert "frame: false" in main_js
    assert "Menu.setApplicationMenu(null)" in main_js
    assert "setIgnoreMouseEvents(true, { forward: true })" in main_js
    assert "setSize(" not in main_js
    assert "setBounds(" in main_js  # Cycle 15.6 resizes programmatically between orb and panel
