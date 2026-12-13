"""Cycle 2 verification tests: real stats/temps, app resolver, voice switcher, and unfiltered persona."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from audio.tts import get_available_voices, get_voice_prefs, set_voice_prefs
from backend.main import app
from backend.orchestrator import Orchestrator
from brain.budget_tracker import BudgetTracker
from brain.gemini_client import GeminiClient
from brain.ollama_client import OllamaClient
from brain.router import IntentRouter
from config.settings import PROJECT_ROOT
from tools.tier1_tools import get_system_stats
from tools.tier2_tools import resolve_windows_app


@pytest.mark.asyncio
async def test_live_system_stats_and_temps_no_fake_numbers():
    stats = await get_system_stats()
    assert 0.0 <= stats["cpu_percent"] <= 100.0
    assert stats["ram_total_gb"] > 0
    assert "disks" in stats and "C" in stats["disks"]
    assert stats["uptime_hours"] >= 0
    # RTX 5060 GPU temp should be present (or None if nvidia-smi absent, never fabricated)
    if stats.get("gpu_name"):
        assert isinstance(stats["gpu_temp_c"], (int, float))
        assert 15 <= stats["gpu_temp_c"] <= 110
    # CPU temp must either be a valid real reading or None with explicit note
    if stats["cpu_temp_c"] is None:
        assert "Unavailable" in stats.get("cpu_temp_note", "")
    else:
        assert 20.0 <= stats["cpu_temp_c"] <= 115.0


@pytest.mark.asyncio
async def test_prerouter_triggers_on_usage_and_temperature():
    orch = Orchestrator()
    orch.ollama_client = AsyncMock()
    orch.ollama_client.get_banter_model = lambda: "richardyoung/llama-3.1-8b-instruct-abliterated:latest"
    orch.ollama_client.chat = AsyncMock(side_effect=lambda msgs, **kw: msgs[-1]["content"])

    for phrase in ("whats my system usage", "whats my pc temperature"):
        res = await orch._try_deterministic_tier1(phrase, [], "sys")
        assert res is not None, f"Pre-router did not trigger for: {phrase}"
        assert "CPU Usage:" in res[0]
        assert "GPU_TEMP_C" not in res[0]


def test_open_application_resolver_desktop_and_uwp():
    res_notepad = resolve_windows_app("notepad")
    assert res_notepad["method"] == "executable"
    assert "notepad" in res_notepad["target"].lower()

    # Mock Get-StartApps for UWP WhatsApp resolution without launching any GUI
    fake_apps = [{"name": "WhatsApp", "app_id": "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"}]
    with patch("tools.tier2_tools._get_start_apps", return_value=fake_apps):
        res_wa = resolve_windows_app("whatsapp")
        assert res_wa["method"] == "uwp"
        assert "shell:AppsFolder\\5319275A.WhatsAppDesktop" in res_wa["target"]


def test_voices_api_lists_and_persists():
    orig_prefs = get_voice_prefs()
    voices = get_available_voices()
    assert len(voices) > 5

    try:
        with TestClient(app) as client:
            r_list = client.get("/api/voices")
            assert r_list.status_code == 200
            data = r_list.json()
            assert len(data["voices"]) > 5
            assert data["voice"] in data["voices"]

            target_voice = "af_bella" if "af_bella" in voices else voices[0]
            r_set = client.post(
                "/api/voice",
                json={"voice": target_voice, "speed": 1.1, "preview": False},
            )
            assert r_set.status_code == 200
            assert r_set.json()["voice"] == target_voice
            assert r_set.json()["speed"] == 1.1
    finally:
        set_voice_prefs(voice=str(orig_prefs["voice"]), speed=float(orig_prefs["speed"]))


@pytest.mark.asyncio
async def test_live_unfiltered_persona_banter_and_affection(tmp_path):
    tracker = BudgetTracker(db_path=tmp_path / "p_budget.db")
    ollama = OllamaClient()
    gemini = GeminiClient(api_key="")
    router = IntentRouter(ollama=ollama, gemini=gemini, budget=tracker)

    r_banter = await router.get_response("fuck you", conversation_history=[])
    assert r_banter.source == "local"
    assert len(r_banter.text) > 0
    for banned in ("as an ai", "rough day", "take it personally", "language model"):
        assert banned not in r_banter.text.lower()

    r_love = await router.get_response("I love you", conversation_history=[])
    assert r_love.source == "local"
    assert len(r_love.text) > 0
    assert "love you" in r_love.text.lower()

    samples_path = PROJECT_ROOT / "data" / "cycle2_persona_samples.json"
    samples_path.write_text(
        json.dumps({"fuck_you": r_banter.text, "i_love_you": r_love.text}, indent=2),
        encoding="utf-8",
    )
