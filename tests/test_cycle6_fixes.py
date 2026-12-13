"""Cycle 6 tests: flexible Yui wake-word, stage-direction stripper, site titles, and WhatsApp pre-router."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from audio.prosody import parse_prosody_segments, sanitize_urls_for_speech
from audio.wake_word import parse_wake_phrase
from backend.orchestrator import Orchestrator
from brain.router import extract_and_strip_actions
from tools import planner_tools
from tools.tier1_tools import open_url


def test_parse_wake_phrase_gate_rules():
    # 0 words before Yui -> IGNORE
    res_zero = parse_wake_phrase("Yui")
    assert res_zero["triggered"] is False
    assert res_zero["words_before"] == 0

    # >3 words before Yui -> IGNORE
    res_many = parse_wake_phrase("I was talking about Yui yesterday")
    assert res_many["triggered"] is False
    assert res_many["words_before"] == 4

    # 1-3 words before Yui -> TRIGGERED
    for phrase in (
        "Hey Yui",
        "Oi Yui",
        "Abe Yui",
        "Good morning Yui",
        "Good evening Yui",
        "Darling Yui",
    ):
        res = parse_wake_phrase(phrase)
        assert res["triggered"] is True, f"Expected trigger for {phrase!r}"
        assert 1 <= res["words_before"] <= 3
        assert res["greeting_only"] is True

    # Trailing command extraction
    res_cmd = parse_wake_phrase("Oi Yui open notepad")
    assert res_cmd["triggered"] is True
    assert res_cmd["command"] == "open notepad"
    assert res_cmd["greeting_only"] is False


def test_extract_and_strip_actions_and_prosody_preservation():
    cleaned1, expr1 = extract_and_strip_actions("*rolls eyes* You think *I* am the problem?")
    assert "*rolls eyes*" not in cleaned1
    assert "rolls eyes" not in cleaned1.lower()
    assert "*I*" in cleaned1
    assert expr1 == "eye_roll"

    cleaned2, expr2 = extract_and_strip_actions("rolls eyes Whatever you say, Arghya.")
    assert not cleaned2.lower().startswith("rolls eyes")
    assert expr2 == "eye_roll"

    cleaned3, expr3 = extract_and_strip_actions("*sighs heavily* Fine, let's fix it.")
    assert "*sighs heavily*" not in cleaned3
    assert expr3 == "sigh"

    # TTS prosody parser preserves *I* vocal stress while stripping *rolls eyes*
    segs = parse_prosody_segments("*rolls eyes* You think *I* am the problem?")
    assert any(s.is_stressed and s.text == "I" for s in segs)
    assert all("rolls eyes" not in s.text.lower() for s in segs)


@pytest.mark.asyncio
async def test_open_url_resolves_site_title_and_tts_url_guard():
    fake_proc = SimpleNamespace(pid=9001)
    with patch("tools.tier1_tools._find_brave_executable", return_value=r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"):
        with patch("tools.tier1_tools.subprocess.Popen", return_value=fake_proc):
            res = await open_url("github.com")
            assert res["site_title"] == "GitHub"

    orch = Orchestrator()
    reply, source = await orch._try_deterministic_tier1("open github.com in brave", [], "sys")  # type: ignore[misc]
    assert source == "local"
    assert "GitHub" in reply
    assert "https://" not in reply

    spoken = sanitize_urls_for_speech("Check https://www.github.com/trending for updates.")
    assert "https://" not in spoken
    assert "github.com" in spoken


@pytest.mark.asyncio
async def test_whatsapp_prerouter_and_akshada_announcement_extraction(tmp_path, monkeypatch):
    temp_mirror = tmp_path / "planner_mirror.json"
    monkeypatch.setattr(planner_tools, "MIRROR_PATH", temp_mirror)
    monkeypatch.setattr(
        planner_tools,
        "get_settings",
        lambda: SimpleNamespace(
            yui_site_url="https://project-yui.vercel.app",
            yui_site_secret="test-secret-hex",
            gemini_api_key="",
            gemini_lite_model="gemini-3.5-flash-lite",
        ),
    )

    akshada_msg = (
        "Tomorrow's SP MSE 2 (20 Marks)\n"
        "Time Duration: 1 Hour [3:45 PM - 4:45 PM]\n"
        "Also ECOM ESE tomorrow morning."
    )
    mock_chats = {
        "status": "ok",
        "chats": [{"chat_name": "FE - EXCS Announcements"}],
    }
    mock_messages = {
        "status": "ok",
        "chat_name": "FE - EXCS Announcements",
        "messages": [{"sender": "Akshada", "timestamp": "8:30 PM", "body": akshada_msg}],
    }
    extracted_items = [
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
    ]

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            return SimpleNamespace(status_code=200, text='{"ok":true}')

    orch = Orchestrator()
    orch.ollama_client = MagicMock()
    orch.ollama_client.get_banter_model.return_value = "test-model"
    orch.ollama_client.chat = AsyncMock(
        return_value="Synced your WhatsApp deadlines: SP MSE 2 and ECOM ESE are both added for 2026-12-03."
    )

    with patch("tools.whatsapp_reader.list_whatsapp_chats", AsyncMock(return_value=mock_chats)):
        with patch("tools.whatsapp_reader.read_whatsapp_chat", AsyncMock(return_value=mock_messages)):
            with patch("tools.planner_tools._extract_deadlines_with_llm", AsyncMock(return_value=extracted_items)):
                with patch("tools.planner_tools.httpx.AsyncClient", FakeAsyncClient):
                    res = await orch._try_deterministic_tier1(
                        "check my college WhatsApp groups for upcoming deadlines and update my website",
                        [],
                        "sys",
                    )

    assert res is not None
    reply_text, source = res
    assert source == "local"
    assert "SP MSE 2" in reply_text
    assert "ECOM ESE" in reply_text
