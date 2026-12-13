"""Cycle 5 tests: auto-approved app/Brave tools, read-only WhatsApp reader, and survival-hud planner sync."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from config.constants import TIER_AUTO, TIER_CONFIRM
from tools.registry import ToolRegistry
from tools.tier1_tools import open_url, register_tier1_tools, search_brave
from tools.tier2_tools import register_tier2_tools
from tools import planner_tools, whatsapp_reader


@pytest.mark.asyncio
async def test_tool_permission_audit_open_vs_close():
    registry = ToolRegistry()
    register_tier1_tools(registry)
    register_tier2_tools(registry)

    assert registry.get_by_name("open_application").tier == TIER_AUTO
    assert registry.get_by_name("launch_app").tier == TIER_AUTO
    assert registry.get_by_name("open_url").tier == TIER_AUTO
    assert registry.get_by_name("search_brave").tier == TIER_AUTO
    assert registry.get_by_name("list_whatsapp_chats").tier == TIER_AUTO
    assert registry.get_by_name("read_whatsapp_chat").tier == TIER_AUTO
    assert registry.get_by_name("sync_whatsapp_deadlines").tier == TIER_AUTO

    delete_tool = registry.get_by_name("delete_file")
    assert delete_tool is not None
    assert delete_tool.tier == TIER_CONFIRM

    res = await registry.execute("delete_file", {"path": "tmp_unused.txt"}, confirmed=False)
    assert res.needs_confirmation is True
    assert res.success is False


@pytest.mark.asyncio
async def test_open_url_and_search_brave_normalization_and_popen():
    fake_proc = SimpleNamespace(pid=4242)
    with patch("tools.tier1_tools._find_brave_executable", return_value=r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"):
        with patch("tools.tier1_tools.subprocess.Popen", return_value=fake_proc) as mock_popen:
            res1 = await open_url("github.com")
            assert res1["opened"] == "https://github.com"
            assert res1["browser"] == "brave"
            assert res1["pid"] == 4242
            mock_popen.assert_called_once()
            args = mock_popen.call_args[0][0]
            assert args[0].endswith("brave.exe")
            assert args[1] == "https://github.com"

            mock_popen.reset_mock()
            res2 = await search_brave("python asyncio queue")
            assert res2["engine"] == "google"
            assert res2["url"] == "https://www.google.com/search?q=python+asyncio+queue"
            args2 = mock_popen.call_args[0][0]
            assert args2[1] == "https://www.google.com/search?q=python+asyncio+queue"

            mock_popen.reset_mock()
            res3 = await search_brave("vite proxy", engine="brave")
            assert res3["engine"] == "brave"
            assert res3["url"] == "https://search.brave.com/search?q=vite+proxy"


def test_whatsapp_ui_parsing_and_watchlist_filtering(tmp_path):
    # Mock UIA row parsing
    chat_row = whatsapp_reader.parse_chat_row_texts(
        "FE - EXCS Official Notices",
        ["FE - EXCS Official Notices", "10:42 AM", "2 unread", "Physics lab journal due Friday"],
    )
    assert chat_row["chat_name"] == "FE - EXCS Official Notices"
    assert chat_row["unread_count"] == 2
    assert chat_row["timestamp"] == "10:42 AM"
    assert "Physics lab journal" in chat_row["preview"]

    msg_row = whatsapp_reader.parse_message_row_texts(
        "",
        ["Prof. AP", "Digital Logic assignment 3 due 2026-12-08", "11:05 AM", "Read"],
    )
    assert msg_row is not None
    assert msg_row["sender"] == "Prof. AP"
    assert msg_row["timestamp"] == "11:05 AM"
    assert "Digital Logic assignment 3" in msg_row["body"]

    # Watchlist filtering
    chats = [
        {"chat_name": "FE - EXCS Official Notices"},
        {"chat_name": "VIT Freshers 2026"},
        {"chat_name": "Weekend Gaming Squad"},
    ]
    wl_file = tmp_path / "watchlist.json"
    saved = whatsapp_reader.save_watchlist(["EXCS", "VIT"], path=wl_file)
    loaded = whatsapp_reader.load_watchlist(path=wl_file)
    assert loaded == saved == ["EXCS", "VIT"]
    filtered = whatsapp_reader.filter_chats_by_watchlist(chats, patterns=loaded)
    assert [c["chat_name"] for c in filtered] == ["FE - EXCS Official Notices", "VIT Freshers 2026"]


@pytest.mark.asyncio
async def test_sync_whatsapp_deadlines_e2e_and_dedup(tmp_path, monkeypatch):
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

    mock_chats = {
        "status": "ok",
        "chats": [
            {"chat_name": "FE - EXCS Announcements"},
            {"chat_name": "Random Memes"},
        ],
    }
    mock_messages = {
        "status": "ok",
        "chat_name": "FE - EXCS Announcements",
        "messages": [
            {"sender": "CR", "timestamp": "10:00 AM", "body": "Reminder: Engineering Physics Lab Optics Journal submission due 2026-12-05"},
            {"sender": "MemeGuy", "timestamp": "10:02 AM", "body": "lmaooo check out this meme"},
            {"sender": "Prof AP", "timestamp": "10:15 AM", "body": "Digital Logic Circuits Tutorial 4 due 2026-12-09"},
            {"sender": "Student", "timestamp": "10:20 AM", "body": "anyone down for chai after 4?"},
        ],
    }

    extracted_by_llm = [
        {
            "subject": "Engineering Physics Lab",
            "title": "Optics Journal Submission",
            "due_date": "2026-12-05",
            "category": "lab",
            "notes": "From FE - EXCS Announcements",
        },
        {
            "subject": "Digital Logic Circuits",
            "title": "DLC Tutorial 4",
            "due_date": "2026-12-09",
            "category": "assignment",
            "notes": "From FE - EXCS Announcements",
        },
    ]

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

    with patch("tools.whatsapp_reader.list_whatsapp_chats", AsyncMock(return_value=mock_chats)):
        with patch("tools.whatsapp_reader.read_whatsapp_chat", AsyncMock(return_value=mock_messages)):
            with patch("tools.planner_tools._extract_deadlines_with_llm", AsyncMock(return_value=extracted_by_llm)):
                with patch("tools.planner_tools.httpx.AsyncClient", FakeAsyncClient):
                    res1 = await planner_tools.sync_whatsapp_deadlines()
                    assert res1["chats_scanned"] == 1
                    assert res1["extracted"] == 2
                    assert res1["added"] == 2
                    assert res1["skipped_duplicates"] == 0
                    assert res1["cloud_synced"] is True

                    # Verify payload matches survival-hud quests schema
                    assert len(captured_posts) == 1
                    post_call = captured_posts[0]
                    assert post_call["url"] == "https://project-yui.vercel.app/api/planner"
                    assert post_call["headers"]["X-Yui-Key"] == "test-secret-hex"
                    payload = post_call["json"]
                    assert payload["action"] == "upsert_deadlines"
                    items = payload["items"]
                    assert len(items) == 2
                    assert items[0]["subjectId"] == "bsc10p"
                    assert items[0]["type"] == "PRACTICAL"
                    assert items[0]["due"] == "2026-12-05"
                    assert items[0]["status"] == "ACTIVE"
                    assert items[1]["subjectId"] == "esc03t"
                    assert items[1]["type"] == "SIDE"
                    assert items[1]["due"] == "2026-12-09"

                    # Second run must deduplicate both items locally
                    res2 = await planner_tools.sync_whatsapp_deadlines()
                    assert res2["added"] == 0
                    assert res2["skipped_duplicates"] == 2
