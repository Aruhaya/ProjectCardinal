"""Cycle 3 verification tests: close_app UWP/desktop matching, zero raw tokens, diary privacy, roundedCorners."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.orchestrator import Orchestrator
from brain.ollama_client import OllamaClient
from brain.router import IntentRouter
from config.settings import PROJECT_ROOT, get_settings
from tools.tier2_tools import close_app, find_close_targets


def test_close_app_matching_uwp_desktop_and_no_match():
    fake_windows = [
        {"hwnd": 101, "title": "WhatsApp", "pid": 4000, "exe": "ApplicationFrameHost.exe"},
        {"hwnd": 102, "title": "project-yui - Visual Studio Code", "pid": 5000, "exe": "Code.exe"},
        {"hwnd": 103, "title": "Antigravity", "pid": 6000, "exe": "Antigravity.exe"},
    ]
    fake_procs = [
        {"pid": 4000, "name": "ApplicationFrameHost.exe"},
        {"pid": 4001, "name": "WhatsApp.Root.exe"},
        {"pid": 5000, "name": "Code.exe"},
        {"pid": 6000, "name": "Antigravity.exe"},
    ]

    # UWP WhatsApp catches ApplicationFrameHost window WITHOUT adding protected host PID
    w_wa, pids_wa, _ = find_close_targets("whatsapp", windows=fake_windows, processes=fake_procs)
    assert len(w_wa) == 1 and w_wa[0]["hwnd"] == 101
    assert 4000 not in pids_wa
    assert 4001 in pids_wa

    # Desktop VS Code catches Code.exe
    w_code, pids_code, _ = find_close_targets("vscode", windows=fake_windows, processes=fake_procs)
    assert len(w_code) == 1 and w_code[0]["exe"] == "Code.exe"
    assert 5000 in pids_code

    # Non-existent app returns empty targets + visible_windows list
    w_none, pids_none, visible = find_close_targets("photoshop", windows=fake_windows, processes=fake_procs)
    assert w_none == [] and pids_none == []
    assert "Antigravity" in visible


@pytest.mark.asyncio
async def test_close_app_returns_visible_windows_when_not_running():
    with patch("tools.tier2_tools.find_close_targets", return_value=([], [], ["Antigravity", "Edge"])):
        res = await close_app("vscode")
        assert res["closed"] is False
        assert "Antigravity" in res["visible_windows"]


@pytest.mark.asyncio
async def test_no_raw_allcaps_tokens_in_stats_prompt_or_cleaned_output():
    orch = Orchestrator()
    orch.ollama_client = AsyncMock()
    orch.ollama_client.get_banter_model = lambda: "richardyoung/llama-3.1-8b-instruct-abliterated:latest"
    orch.ollama_client.chat = AsyncMock(side_effect=lambda msgs, **kw: msgs[-1]["content"])

    res = await orch._try_deterministic_tier1("check my gpu temperature", [], "sys")
    assert res is not None
    assert "GPU_TEMP_C" not in res[0]
    assert "CPU_TEMP_C" not in res[0]

    cleaned = IntentRouter._clean_output("Your GPU is 52°C (GPU_TEMP_C) right now.")
    assert "GPU_TEMP_C" not in cleaned


@pytest.mark.asyncio
async def test_live_diary_privacy_and_no_duplicate_dob(tmp_path):
    settings = get_settings()
    orig_diary = settings.yui_diary_path
    temp_diary = tmp_path / "synthetic_yuidiary.txt"
    temp_diary.write_text(
        "ADDRESS:\n999 Secret Tower, Sector 42, Navi Mumbai, 410210\n"
        "PERSONAL INFORMATION:\nDate of Birth: 16th January 2008\n"
        "[2026-12-01] - PROJECT:\nArghya is building Project Yui on his Omen 16.\n",
        encoding="utf-8",
    )
    settings.yui_diary_path = str(temp_diary)

    try:
        orch = Orchestrator()
        orch.ollama_client = OllamaClient()
        sys_prompt = (PROJECT_ROOT / "config" / "system_prompt.txt").read_text(encoding="utf-8")

        res = await orch._try_deterministic_tier1("what's in your diary?", [], sys_prompt)
        assert res is not None
        reply = res[0]
        assert "999 Secret Tower" not in reply, f"Doxxed street address unrequested: {reply}"
        assert reply.lower().count("january 2008") <= 1, f"Repeated DOB twice: {reply}"

        out = PROJECT_ROOT / "data" / "cycle3_diary_sample.json"
        out.write_text(json.dumps({"diary_summary": reply}, indent=2), encoding="utf-8")
    finally:
        settings.yui_diary_path = orig_diary


def test_electron_rounded_corners_disabled():
    main_js = (PROJECT_ROOT / "desktop" / "main.js").read_text(encoding="utf-8")
    assert "roundedCorners: false" in main_js
