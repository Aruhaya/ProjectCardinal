"""Cycle 10 tests: YouTube 'k' pause, WhatsApp open vs read, no name-dropping, strict text vs voice mode, and speech normalization."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest

from audio.prosody import SmartClauseChunker, trim_edge_silence
from audio.text_normalizer import normalize_for_speech
from backend.orchestrator import Orchestrator
from tools import os_control, whatsapp_reader


@pytest.mark.asyncio
async def test_media_control_youtube_k_vs_system_media():
    # YouTube video present in Brave -> sends 'k'
    with patch("tools.os_control._find_brave_youtube_window", return_value=(1234, "Lofi Beats - YouTube - Brave")):
        with patch("tools.os_control._focus_and_send_youtube_k", return_value=True) as mock_k:
            res = await os_control.media_control("play_pause", target="youtube")
            assert res["status"] == "ok"
            assert res["method"] == "brave_youtube_k"
            assert "YouTube" in res["target"]
            mock_k.assert_called_once()

    # Explicitly asks for video when no Brave YouTube window exists -> honest not_found
    with patch("tools.os_control._find_brave_youtube_window", return_value=(None, "")):
        res_missing = await os_control.media_control("play_pause", target="youtube")
        assert res_missing["status"] == "not_found"
        assert res_missing["method"] == "none"

    # Background music / Spotify / YT Music -> hardware VK_MEDIA_PLAY_PAUSE
    with patch("tools.os_control._find_brave_youtube_window", return_value=(None, "")):
        with patch("tools.os_control._tap_vk") as mock_vk:
            res_music = await os_control.media_control("play_pause", target="auto")
            assert res_music["status"] == "ok"
            assert res_music["method"] == "media_key"
            mock_vk.assert_called_once_with(os_control._VK_MEDIA_PLAY_PAUSE)


@pytest.mark.asyncio
async def test_whatsapp_open_vs_read_routing_and_autolaunch():
    orch = Orchestrator()
    with patch("tools.tier2_tools.launch_app", AsyncMock(return_value={"launched": "WhatsApp"})) as mock_launch:
        with patch("tools.whatsapp_reader.read_whatsapp_messages", AsyncMock()) as mock_read:
            reply, src = await orch._try_deterministic_tier1("open WhatsApp application", [], "sys")  # type: ignore[misc]
            assert src == "local"
            assert "WhatsApp" in reply
            mock_launch.assert_awaited_once_with("whatsapp")
            mock_read.assert_not_awaited()

    # _ensure_whatsapp_hwnd_open auto-launches WhatsApp when HWND initially absent
    hwnd_seq = iter([None, None, 98765])
    with patch("tools.whatsapp_reader._find_whatsapp_hwnd", side_effect=lambda: next(hwnd_seq, 98765)):
        with patch("tools.tier2_tools.launch_app", AsyncMock(return_value={"launched": "WhatsApp"})) as mock_launch2:
            with patch("asyncio.sleep", AsyncMock()):
                hwnd = await whatsapp_reader._ensure_whatsapp_hwnd_open(timeout_s=4.0)
                assert hwnd == 98765
                mock_launch2.assert_awaited_once_with("whatsapp")


@pytest.mark.asyncio
async def test_text_mode_silent_vs_voice_mode_and_followup():
    assert Orchestrator.expects_voice_followup("Want me to open it?") is True
    assert Orchestrator.expects_voice_followup("Which one should I run?") is True
    assert Orchestrator.expects_voice_followup("Opened YouTube in Brave.") is False
    assert Orchestrator.expects_voice_followup("Volume set to 40%.") is False

    orch = Orchestrator()
    orch.tts_muted = False
    orch.audio_manager = MagicMock()
    orch.audio_manager.wake_word_enabled = True
    orch.audio_manager.speak = AsyncMock()
    orch.audio_manager.stop_speaking = MagicMock()
    orch.audio_manager.start_followup_listening = MagicMock()

    with patch.object(orch, "_try_deterministic_tier1", AsyncMock(return_value=("Want me to open it?", "local"))):
        # Text mode: ZERO TTS and ZERO follow-up mic
        res_text = await orch.process_message("hello", ws_clients=[object()], input_mode="text")
        assert res_text.text == "Want me to open it?"
        orch.audio_manager.speak.assert_not_awaited()
        orch.audio_manager.start_followup_listening.assert_not_called()

        # Voice mode with question: speaks aloud AND opens follow-up mic
        res_voice = await orch.process_message("hello", ws_clients=[object()], input_mode="voice")
        assert res_voice.text == "Want me to open it?"
        if orch._speak_task:
            await orch._speak_task
        orch.audio_manager.speak.assert_awaited_once_with("Want me to open it?")
        orch.audio_manager.start_followup_listening.assert_called_once_with(timeout_s=6.0)

        # Voice mode with closed statement: speaks aloud, NO follow-up mic
        orch.audio_manager.speak.reset_mock()
        orch.audio_manager.start_followup_listening.reset_mock()
        with patch.object(orch, "_try_deterministic_tier1", AsyncMock(return_value=("Opened YouTube in Brave.", "local"))):
            await orch.process_message("open youtube", ws_clients=[object()], input_mode="voice")
            if orch._speak_task:
                await orch._speak_task
            orch.audio_manager.speak.assert_awaited_once()
            orch.audio_manager.start_followup_listening.assert_not_called()


def test_normalize_for_speech_rules():
    s1 = normalize_for_speech("$200/mo")
    assert "200 dollars per month" in s1
    assert "slash" not in s1
    assert "$" not in s1

    s2 = normalize_for_speech("- First item\n- Second item")
    assert "hyphen" not in s2.lower()
    assert not s2.startswith("-")
    assert "First item" in s2 and "Second item" in s2

    s3 = normalize_for_speech("3:45-4:45 PM at 51°C (50% / 100 tok/s)")
    assert "3:45 to 4:45" in s3
    assert "51 degrees Celsius" in s3
    assert "50 percent" in s3
    assert "100 tokens per second" in s3
    assert "°" not in s3 and "%" not in s3 and "/" not in s3


def test_smart_chunker_fluid_22_words_and_trim_edge_silence():
    chunker = SmartClauseChunker()
    sentence_22 = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty twentyone twentytwo"
    mid = chunker.feed(sentence_22)
    assert mid == []
    end = chunker.flush()
    assert len(end) == 1
    assert end[0] == sentence_22

    # 200ms leading silence + 100ms tone + 200ms trailing silence @ 24kHz
    sr = 24000
    tone = np.full(int(sr * 0.1), 0.25, dtype=np.float32)
    padded = np.concatenate([np.zeros(int(sr * 0.2), dtype=np.float32), tone, np.zeros(int(sr * 0.2), dtype=np.float32)])
    trimmed = trim_edge_silence(padded, sample_rate=sr, threshold=0.004, pad_ms=12)
    expected_max = int(sr * 0.1) + 2 * int(sr * 0.012) + 8
    assert len(trimmed) <= expected_max
    assert len(trimmed) >= len(tone)
