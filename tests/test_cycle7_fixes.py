"""Cycle 7 tests: mic arbitration, audio device REST APIs, and WhatsApp Vision fallback."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
from fastapi.testclient import TestClient

from audio import audio_manager as am_mod
from backend.main import app
from tools import planner_tools, whatsapp_reader


def test_audio_manager_manual_mic_interrupts_wake_word_under_200ms(tmp_path, monkeypatch):
    prefs_file = tmp_path / "user_prefs.json"
    monkeypatch.setattr(am_mod, "_PREFS_PATH", prefs_file)

    fake_stream = MagicMock()
    fake_stream.active = True

    with patch("audio.audio_manager.sd.InputStream", return_value=fake_stream):
        with patch("audio.audio_manager.select_best_input_device", return_value=(1, "Test Mic", 16000)):
            am = am_mod.AudioManager()
            am._wake_word.start()
            assert am._wake_word.enabled is True

            t0 = time.perf_counter()
            am.start_manual_listening()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            assert elapsed_ms < 200.0
            assert am.is_listening is True
            assert am._wake_word._paused.is_set() is True

            am.stop_manual_listening()
            assert am.is_listening is False
            assert am._wake_word._paused.is_set() is False
            am._wake_word.stop()


def test_audio_devices_and_prefs_endpoints(tmp_path, monkeypatch):
    prefs_file = tmp_path / "user_prefs.json"
    prefs_file.write_text(json.dumps({"voice": "af_heart", "speed": 1.05}), encoding="utf-8")
    monkeypatch.setattr(am_mod, "_PREFS_PATH", prefs_file)

    fake_devices = [
        {"index": 2, "name": "Microphone Array (Intel)", "channels": 4, "default_samplerate": 48000, "hostapi": "Windows WASAPI", "is_virtual": False},
        {"index": 16, "name": "Stereo Mix", "channels": 2, "default_samplerate": 48000, "hostapi": "Windows WDM-KS", "is_virtual": True},
    ]

    with patch("audio.audio_manager.list_input_devices", return_value=fake_devices):
        with patch("audio.audio_manager.select_best_input_device", return_value=(2, "Microphone Array (Intel)", 48000)):
            with TestClient(app) as client:
                r1 = client.get("/api/audio/devices")
                assert r1.status_code == 200
                data1 = r1.json()
                assert len(data1["devices"]) == 2
                assert data1["active_index"] == 2

                r2 = client.post("/api/audio/input_device", json={"device_index": 2})
                assert r2.status_code == 200
                assert r2.json()["index"] == 2

                r3 = client.post("/api/audio/wake_word", json={"enabled": False})
                assert r3.status_code == 200
                assert r3.json()["wake_word_enabled"] is False

                saved = json.loads(prefs_file.read_text(encoding="utf-8"))
                assert saved["input_device_index"] == 2
                assert saved["wake_word_enabled"] is False
                assert saved["voice"] == "af_heart"


@pytest.mark.asyncio
async def test_whatsapp_vision_fallback_when_uia_returns_zero(tmp_path, monkeypatch):
    temp_mirror = tmp_path / "planner_mirror.json"
    monkeypatch.setattr(planner_tools, "MIRROR_PATH", temp_mirror)
    monkeypatch.setattr(
        planner_tools,
        "get_settings",
        lambda: SimpleNamespace(
            yui_site_url="https://project-yui.vercel.app",
            yui_site_secret="test-secret-hex",
            gemini_api_key="fake-key",
            gemini_lite_model="gemini-3.5-flash-lite",
        ),
    )

    vision_payload = {
        "status": "ok",
        "chat_name": "FE - EXCS Announcements",
        "messages": [
            {
                "sender": "Akshada",
                "timestamp": "8:30 PM",
                "body": "Tomorrow's SP MSE 2 (20 Marks) 3:45 PM - 4:45 PM and ECOM ESE tomorrow.",
            }
        ],
        "deadlines": [
            {
                "subject": "Structured Programming",
                "title": "SP MSE 2",
                "due_date": "2026-12-03",
                "category": "exam",
                "notes": "20 Marks, 3:45 PM - 4:45 PM",
            },
            {
                "subject": "Effective Communication",
                "title": "ECOM ESE",
                "due_date": "2026-12-03",
                "category": "exam",
                "notes": "Morning exam",
            },
        ],
        "vision_fallback_used": True,
    }

    captured_posts: list[dict] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            captured_posts.append({"url": url, "headers": headers, "json": json})
            return SimpleNamespace(status_code=200, text='{"ok":true}')

    # Simulate WebView2 WhatsApp returning 0 UIA messages -> automatic Vision fallback
    with patch("tools.whatsapp_reader.list_whatsapp_chats", AsyncMock(return_value={"status": "empty", "chats": []})):
        with patch("tools.whatsapp_reader.read_active_whatsapp_chat", AsyncMock(return_value={"status": "empty", "messages": []})):
            with patch("tools.whatsapp_reader._read_whatsapp_window_via_vision", AsyncMock(return_value=vision_payload)):
                with patch("tools.planner_tools.httpx.AsyncClient", FakeAsyncClient):
                    res = await planner_tools.sync_whatsapp_deadlines()

    assert res["status"] == "ok"
    assert res["uia_messages_count"] == 0
    assert res["vision_fallback_used"] is True
    assert res["added"] == 2
    assert res["cloud_synced"] is True
    assert len(captured_posts) == 1
    items = captured_posts[0]["json"]["items"]
    assert items[0]["subjectId"] == "vsec01t"
    assert items[0]["title"] == "SP MSE 2"
    assert items[1]["subjectId"] == "aec01t"
    assert items[1]["title"] == "ECOM ESE"
