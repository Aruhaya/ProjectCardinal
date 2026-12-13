"""Cycle 11 tests: Workspace Modes, Focus Guard, Live Co-Pilot TPM frame diff, and audio arbitration."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
from PIL import Image

from audio import audio_manager as am_mod
from brain.live_copilot import LiveCopilotSession, compute_screen_thumbnail, should_send_screen_frame
from tools import workspace_modes


@pytest.mark.asyncio
async def test_activate_mechanics_study_mode_and_educational_whitelist(tmp_path, monkeypatch):
    modes_file = tmp_path / "workspace_modes.json"
    monkeypatch.setattr(workspace_modes, "MODES_PATH", modes_file)
    workspace_modes.get_focus_guard().stop()

    with patch("tools.tier1_tools.open_url", AsyncMock(return_value={"site_title": "your Student Planner"})) as mock_url:
        with patch("tools.os_control.set_volume", AsyncMock(return_value={"volume": 35})) as mock_vol:
            with patch(
                "tools.planner_tools.get_planner_deadlines",
                AsyncMock(return_value={"deadlines": [{"title": "SP MSE 2", "due": "2026-12-03", "type": "EXAM", "status": "ACTIVE"}]}),
            ):
                res = await workspace_modes.activate_workspace_mode("mechanics_study")
                assert res["mode"] == "mechanics_study"
                assert res["volume"] == 35
                assert res["nearest_deadline"]["title"] == "SP MSE 2"
                assert res["focus_guard"]["active"] is True
                mock_url.assert_awaited_once_with("https://project-yui.vercel.app")
                mock_vol.assert_awaited_once_with(35)

    fg = workspace_modes.get_focus_guard()
    # Educational YouTube video must be whitelisted (NOT a distraction)
    assert fg.is_distraction_title("Engineering Mechanics Lecture 4 - NPTEL - YouTube - Brave") is None
    # Gaming/Entertainment YouTube video IS a distraction
    assert fg.is_distraction_title("Top 10 Funny Cat Fails - YouTube - Brave") == "youtube"
    assert fg.is_distraction_title("VALORANT") == "valorant"
    fg.stop()


def test_focus_guard_two_consecutive_hits_and_cooldown():
    fg = workspace_modes.FocusGuardState(cooldown_s=180.0)
    fg.start(duration_minutes=60, mode="mechanics_study")

    # 1st hit at t=100 -> streak_1 (no roast yet)
    r1 = fg.check_window_title("Instagram - Brave", now=100.0)
    assert r1["trigger"] is False
    assert r1["reason"] == "streak_1"

    # 2nd consecutive hit at t=120 -> TRIGGER!
    r2 = fg.check_window_title("Instagram - Brave", now=120.0)
    assert r2["trigger"] is True
    assert r2["keyword"] == "instagram"

    # 3rd & 4th hits within 180s cooldown -> suppressed by cooldown
    r3 = fg.check_window_title("Instagram - Brave", now=140.0)
    r4 = fg.check_window_title("Instagram - Brave", now=160.0)
    assert r3["trigger"] is False
    assert r4["trigger"] is False
    assert r4["reason"] == "cooldown"

    # Clean window resets streak
    r5 = fg.check_window_title("Visual Studio Code", now=310.0)
    assert r5["trigger"] is False
    assert r5["reason"] == "clean"
    assert fg.consecutive_hits == 0


def test_live_copilot_screen_frame_diff_gate_tpm_protection():
    img1 = Image.new("RGB", (640, 360), color=(30, 40, 50))
    t1 = compute_screen_thumbnail(img1)

    send1, _ = should_send_screen_frame(t1, None, 0.0, 1.0)
    assert send1 is True

    # Identical frame 2.5s later (<12s max idle) -> SKIPPED to save tokens
    img2 = Image.new("RGB", (640, 360), color=(30, 40, 50))
    t2 = compute_screen_thumbnail(img2)
    send2, diff2 = should_send_screen_frame(t2, t1, 1.0, 3.5)
    assert diff2 < 2.5
    assert send2 is False

    # Same static frame after 12.5s (>= max idle) -> heartbeat frame SENT
    send3, _ = should_send_screen_frame(t2, t1, 1.0, 13.5)
    assert send3 is True

    # Changed screen content 2.5s later -> SENT immediately
    img4 = Image.new("RGB", (640, 360), color=(210, 220, 230))
    t4 = compute_screen_thumbnail(img4)
    send4, diff4 = should_send_screen_frame(t4, t1, 13.5, 16.0)
    assert diff4 >= 2.5
    assert send4 is True


@pytest.mark.asyncio
async def test_live_copilot_audio_arbitration_handshake(tmp_path, monkeypatch):
    monkeypatch.setattr(am_mod, "_PREFS_PATH", tmp_path / "user_prefs.json")
    fake_stream = MagicMock()
    fake_stream.active = True

    with patch("audio.audio_manager.sd.InputStream", return_value=fake_stream):
        with patch("audio.audio_manager.select_best_input_device", return_value=(15, "USB Mic", 48000)):
            am = am_mod.AudioManager()
            am._loop = pytest.importorskip("asyncio").get_running_loop()
            am._wake_word.start()
            am.pause_for_external_audio(timeout_s=0.2)
            assert am._wake_word._paused.is_set() is True
            assert am._mic_stream is None

            lc = LiveCopilotSession(audio_manager=am)
            with patch.object(lc, "_run_session", AsyncMock()):
                with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}):
                    monkeypatch.setattr(
                        "brain.live_copilot.get_settings",
                        lambda: MagicMock(gemini_api_key="test-key", gemini_live_model="gemini-3.8-live"),
                    )
                    st = await lc.start(share_screen=True)
                    assert st["active"] is True
                    st_stop = await lc.stop()
                    assert st_stop["active"] is False

            assert am._wake_word._paused.is_set() is False
            am._wake_word.stop()
