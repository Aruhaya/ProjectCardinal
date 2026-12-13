"""Cycle 8 tests: WASAPI preference, stereo-to-mono downmix, my website alias, split WhatsApp intents, and Vision error propagation."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest

from audio import audio_manager as am_mod
from audio.wake_word import parse_wake_phrase
from backend.orchestrator import Orchestrator
from config.constants import STATE_IDLE, STATE_SPEAKING
from tools import planner_tools
from tools.tier1_tools import open_url


def test_wasapi_preference_and_stereo_mono_downmix(tmp_path, monkeypatch):
    monkeypatch.setattr(am_mod, "_PREFS_PATH", tmp_path / "user_prefs.json")

    fake_devices = [
        {"index": 1, "name": "Microphone (USB Advanced Audio ", "channels": 2, "default_samplerate": 44100, "hostapi": "MME", "short_hostapi": "MME", "is_virtual": False},
        {"index": 15, "name": "Microphone (USB Advanced Audio Device)", "channels": 2, "default_samplerate": 48000, "hostapi": "Windows WASAPI", "short_hostapi": "WASAPI", "is_virtual": False},
    ]
    fake_default = SimpleNamespace(device=(1, 4))

    with patch("audio.audio_manager.list_input_devices", return_value=fake_devices):
        with patch("audio.audio_manager.sd.default", fake_default):
            idx, name, rate = am_mod.select_best_input_device()
            assert idx == 15
            assert "USB Advanced Audio Device" in name
            assert rate == 48000

    # Verify stereo-to-mono downmix and int16 clipping safety
    am = am_mod.AudioManager()
    am._input_rate = 16000
    captured: list[np.ndarray] = []
    am._test_samples = captured
    am._wake_word.feed = MagicMock()
    stereo = np.column_stack([np.full(480, 0.2, dtype=np.float32), np.full(480, 0.6, dtype=np.float32)])
    am._mic_callback(stereo, 480, None, None)
    assert len(captured) == 1
    assert np.allclose(captured[0], 0.4, atol=1e-4)

    # Verify TTS auto-pause
    am._wake_word.pause = MagicMock()
    am._set_state(STATE_SPEAKING)
    am._wake_word.pause.assert_called_once()
    am._set_state(STATE_IDLE)


@pytest.mark.asyncio
async def test_open_my_website_on_brave_maps_to_student_planner():
    fake_proc = SimpleNamespace(pid=7777)
    with patch("tools.tier1_tools._find_brave_executable", return_value=r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"):
        with patch("tools.tier1_tools.subprocess.Popen", return_value=fake_proc) as mock_popen:
            res = await open_url("my website")
            assert res["opened"] == "https://project-yui.vercel.app"
            assert res["site_title"] == "your Student Planner"
            assert mock_popen.call_args[0][0][1] == "https://project-yui.vercel.app"

            orch = Orchestrator()
            reply, source = await orch._try_deterministic_tier1("open my website on brave", [], "sys")  # type: ignore[misc]
            assert source == "local"
            assert "your Student Planner" in reply
            assert "Brave" in reply


@pytest.mark.asyncio
async def test_whatsapp_read_messages_vs_deadline_sync_routing(tmp_path, monkeypatch):
    monkeypatch.setattr(planner_tools, "MIRROR_PATH", tmp_path / "planner_mirror.json")
    orch = Orchestrator()
    orch.ollama_client = MagicMock()
    orch.ollama_client.get_banter_model.return_value = "test-model"
    orch.ollama_client.chat = AsyncMock(return_value="Here are the last 5 messages from Announcements.")

    mock_read_res = {
        "status": "ok",
        "active_chat": "FE EXCS Announcements",
        "count": 2,
        "messages": [
            {"sender": "CR", "time": "10:00 AM", "text": "Old notice 1"},
            {"sender": "CR", "time": "10:05 AM", "text": "Old notice 2"},
        ],
    }

    with patch("tools.whatsapp_reader.read_whatsapp_messages", AsyncMock(return_value=mock_read_res)) as mock_read:
        reply, source = await orch._try_deterministic_tier1(
            "read last 5 old messages from announcements", [], "sys"
        )  # type: ignore[misc]
        assert source == "local"
        mock_read.assert_awaited_once()
        assert mock_read.call_args.kwargs["limit"] == 5
        assert "announcements" in mock_read.call_args.kwargs["chat_name"].lower()

    # Vision error propagation (never swallowed into "No new messages found")
    with patch("tools.whatsapp_reader.list_whatsapp_chats", AsyncMock(return_value={"status": "empty", "chats": []})):
        with patch("tools.whatsapp_reader.read_active_whatsapp_chat", AsyncMock(return_value={"status": "empty", "messages": []})):
            with patch(
                "tools.whatsapp_reader._read_whatsapp_window_via_vision",
                AsyncMock(return_value={"status": "error", "error": "Gemini Vision quota exceeded"}),
            ):
                res = await planner_tools.sync_whatsapp_deadlines()
                assert res["status"] == "error"
                assert "Gemini Vision quota exceeded" in res["error"]


def test_wake_phrase_phonetic_variants():
    for phrase in ("Hey youy", "Oi yoo-ee", "Abe yuvi", "Good morning you e", "Yo yooi"):
        res = parse_wake_phrase(phrase)
        assert res["triggered"] is True, f"Expected trigger for {phrase!r}"
    assert parse_wake_phrase("yooi")["triggered"] is False
    assert parse_wake_phrase("I was telling my friend about yoo-ee yesterday")["triggered"] is False


def test_tray_quit_kills_electron_tree_and_main_js_has_watchdog():
    from pathlib import Path
    from scripts.yui_tray import YuiTrayDaemon

    daemon = YuiTrayDaemon()
    fake_electron = MagicMock()
    fake_electron.pid = 999999
    daemon.electron_proc = fake_electron
    fake_backend = MagicMock()
    fake_backend.poll.return_value = None
    daemon.backend_proc = fake_backend
    daemon.icon = MagicMock()

    with patch("scripts.yui_tray.subprocess.run") as mock_run:
        daemon.quit_yui()
        mock_run.assert_called_once()
        cmd = mock_run.call_args[0][0]
        assert cmd[:4] == ["taskkill", "/PID", "999999", "/T"]
        fake_backend.terminate.assert_called_once()
        assert daemon.backend_proc is None
        assert daemon.electron_proc is None
        daemon.icon.stop.assert_called_once()

    main_js = Path(r"D:\Ollama\project-yui\desktop\main.js").read_text(encoding="utf-8")
    assert "startBackendHealthWatchdog" in main_js
    assert 'ipcMain.on("overlay:quit"' in main_js
    assert "app.quit()" in main_js
