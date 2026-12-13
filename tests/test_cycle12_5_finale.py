"""Cycle 12.5 Finale tests covering all 6 phases."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.orchestrator import Orchestrator
from backend.routes.api import router as api_router
from brain.live_copilot import LiveCopilotSession
from config.constants import TIER_CONFIRM
from memory.chat_store import ChatStore
from memory.session_continuity import get_continuity_context, summarize_session
from tools import ghost_hands, planner_tools, summon_tools, tier1_tools, tier2_tools
from tools.registry import ToolRegistry


# ── Phase 1: Website Planner Sync & Zero Silent Failures ───────────────

@pytest.mark.asyncio
async def test_phase1_survival_hud_planner_schema_and_zero_silent_failures(tmp_path, monkeypatch):
    api_ts = Path(r"D:\Programming\ClgTr\survival-hud\api\planner.ts").read_text(encoding="utf-8")
    assert "UPSTASH_REDIS_REST_URL" in api_ts
    assert "KV_REST_API_URL" in api_ts
    assert "UPSTASH_REDIS_REST_TOKEN" in api_ts
    assert "KV_REST_API_TOKEN" in api_ts
    assert "deletedQuestIds" in api_ts
    assert "no-store" in api_ts
    for action in ("sync_state", "add_quest", "update_quest", "complete_quest", "delete_deadline", "update_attendance", "update_winter_arc"):
        assert action in api_ts

    mirror_file = tmp_path / "planner_mirror.json"
    monkeypatch.setattr(planner_tools, "MIRROR_PATH", mirror_file)
    monkeypatch.setattr(
        planner_tools,
        "get_settings",
        lambda: SimpleNamespace(yui_site_url="https://project-yui.vercel.app", yui_site_secret="test-sec"),
    )

    posts: list[dict] = []

    class FakeClient404:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            posts.append(json)
            return SimpleNamespace(status_code=404, text="NOT_FOUND")

        async def get(self, url, headers=None):
            return SimpleNamespace(status_code=404, text="NOT_FOUND")

    with patch("tools.planner_tools.httpx.AsyncClient", FakeClient404):
        add_res = await planner_tools.add_planner_deadline("Engineering Physics", "Lab Report 2", "2026-12-12", category="lab")
        assert add_res["local_mirror_saved"] is True
        assert add_res["cloud_synced"] is False
        assert add_res["http_status"] == 404
        assert "404" in (add_res["error"] or "")

        cmp_res = await planner_tools.complete_planner_deadline("Lab Report 2")
        assert cmp_res["completed_local"] == 1
        assert cmp_res["cloud_synced"] is False
        assert cmp_res["http_status"] == 404

        att_res = await planner_tools.update_planner_attendance("physics", attended=9, total=10)
        assert att_res["subject"]["id"] == "bsc10t"
        assert att_res["subject"]["attended"] == 9
        assert att_res["local_mirror_saved"] is True

        del_res = await planner_tools.delete_planner_deadline("Lab Report 2")
        assert del_res["removed_local"] == 1
        assert len(json.loads(mirror_file.read_text(encoding="utf-8")).get("deletedQuestIds", [])) == 1

    assert [p["action"] for p in posts] == ["upsert_deadlines", "complete_quest", "update_attendance", "delete_deadline"]


# ── Phase 2: Continuous Cross-Session Memory & New Chat ────────────────

@pytest.mark.asyncio
async def test_phase2_cross_session_memory_and_new_chat_rotation(tmp_path, monkeypatch):
    db_file = tmp_path / "chat_history.db"
    cs = ChatStore(db_path=db_file)
    cs.save_message("sess-1", "user", "We worked on Mechanics Ch 4 and Ghost Hands Esc kill-switch.")
    cs.save_message("sess-1", "assistant", "Got it, Ghost Hands safety and Mechanics notes locked in.")

    monkeypatch.setattr(
        "memory.session_continuity.get_settings",
        lambda: SimpleNamespace(
            gemini_api_key="",
            gemini_lite_model="gemini-3.5-flash-lite",
            ollama_base_url="http://127.0.0.1:59999",
            ollama_banter_model="qwen3:8b",
            ollama_num_ctx=8192,
        ),
    )

    sum_res = await summarize_session("sess-1", cs)
    assert sum_res is not None
    assert sum_res["session_id"] == "sess-1"
    assert "mechanics" in sum_res["summary"].lower() or "ghost hands" in sum_res["summary"].lower()

    orch = Orchestrator()
    orch.chat_store = cs
    orch._active_session_id = "sess-1"
    rotated = await orch.rotate_new_session("test")
    new_sid = rotated["session_id"]
    assert new_sid != "sess-1"
    assert orch.active_session_id == new_sid
    assert len(rotated["greeting"]) > 0
    assert "arghya" not in rotated["greeting"].lower()

    # Continuity context for the brand-new session MUST contain prior session details silently
    cont = get_continuity_context(cs, exclude_session_id=new_sid, limit=3)
    assert "sess-1" in cont
    assert "Ghost Hands" in cont
    cs.close()


# ── Phase 3: Shared On-Demand Diary & Memory Lookup ────────────────────

@pytest.mark.asyncio
async def test_phase3_on_demand_lookup_summon_zero_blind_reads(tmp_path, monkeypatch):
    temp_diary = tmp_path / "temp_yuidiary.txt"
    temp_diary.write_text(
        "ADDRESS: 42 Baker Street West, Pune 411001\nDATE OF BIRTH: 14 June 2005\nFavorite tea: Masala Chai\n",
        encoding="utf-8",
    )
    read_calls = {"n": 0}

    async def fake_read_diary():
        read_calls["n"] += 1
        return temp_diary.read_text(encoding="utf-8")

    monkeypatch.setattr("tools.tier1_tools.read_diary", fake_read_diary)
    monkeypatch.setattr(
        "tools.summon_tools.get_settings",
        lambda: SimpleNamespace(
            gemini_api_key="",
            gemini_lite_model="gemini-3.5-flash-lite",
            ollama_banter_model="local-test",
            ollama_base_url="http://127.0.0.1:11434",
            ollama_num_ctx=8192,
        ),
    )

    # 1. Generic fix -> Pass 1 answers directly -> ZERO read_diary() calls!
    async def mock_summon_gen(*, system_prompt, user_payload, use_cloud, orchestrator):
        if "42 Baker" in user_payload or "Verified Personal Context" in user_payload:
            return ("42 Baker Street West, Pune 411001 — DOB: 14 June 2005", "local")
        if "whatever you know about me" in user_payload.lower() and "[CHECK_DIARY]" in system_prompt:
            return ("[CHECK_DIARY]", "local")
        return ("def fixed(): return 1", "local")

    monkeypatch.setattr(summon_tools, "_summon_generate", mock_summon_gen)

    res_generic = await summon_tools.run_summon_action(
        action="fix",
        text="def fixed(): return 1/0",
        source_title="main.py",
    )
    assert read_calls["n"] == 0
    assert res_generic["sources_checked"] == []
    assert res_generic["can_replace"] is True

    # 2. Personal Notepad edit -> emits [CHECK_DIARY] -> reads temp diary UNREDACTED for local replace
    res_personal = await summon_tools.run_summon_action(
        action="ask",
        text="Name: ____\nAddress: ____",
        custom_prompt="edit this and change it to whatever you know about me",
        source_title="Untitled - Notepad",
    )
    assert read_calls["n"] == 1
    assert res_personal["sources_checked"] == ["diary"]
    assert res_personal["can_replace"] is True
    assert "42 Baker Street West" in res_personal["replacement_text"]


# ── Phase 4: Unified Live Co-Pilot Shared Memory, Tools & Persistence ──

@pytest.mark.asyncio
async def test_phase4_live_copilot_shared_memory_and_tool_call(tmp_path, monkeypatch):
    cs = ChatStore(db_path=tmp_path / "live_chat.db")
    cs.save_message("prev-s", "user", "We need SP Tutorial 3 done")
    cs.save_message("prev-s", "assistant", "Noted, due Friday.")
    cs.save_fact("User prefers dark mode skins", source="chat")

    fake_vs = MagicMock()
    fake_vs.search = MagicMock(return_value=[{"document": "Building Project Yui voice OS on Windows 11"}])

    lc = LiveCopilotSession(
        chat_store=cs,
        vector_store=fake_vs,
        session_id_getter=lambda: "active-live-sess",
    )
    sys_instr = await lc._build_live_system_instruction()
    assert "prev-s" in sys_instr
    assert "SP Tutorial 3" in sys_instr
    assert "User prefers dark mode skins" in sys_instr
    assert "Project Yui voice OS" in sys_instr

    # Mocked Live tool_call -> send_tool_response without dropping multi-turn loop
    monkeypatch.setattr(
        "tools.tier1_tools.read_diary",
        AsyncMock(return_value="Mechanics quiz Friday 10 AM"),
    )
    lc._running = True
    tool_fc = SimpleNamespace(id="call-1", name="read_diary", args={})
    turn1 = [SimpleNamespace(server_content=None, tool_call=SimpleNamespace(function_calls=[tool_fc]))]
    turn2 = [
        SimpleNamespace(
            tool_call=None,
            server_content=SimpleNamespace(
                interrupted=False,
                model_turn=None,
                input_transcription=SimpleNamespace(text="Read my diary"),
                output_transcription=SimpleNamespace(text="Your Mechanics quiz is Friday at 10 AM."),
                turn_complete=True,
            ),
        )
    ]
    calls = {"idx": 0}
    sent_responses = []

    class _MockLiveSession:
        def receive(self):
            items = [turn1, turn2, []][calls["idx"]] if calls["idx"] < 3 else []
            calls["idx"] += 1

            async def _gen():
                for it in items:
                    yield it

            return _gen()

        async def send_tool_response(self, *, function_responses):
            sent_responses.extend(function_responses)

    await lc._receive_loop(_MockLiveSession())
    # Allow fire-and-forget _persist_live_turn task to run
    await __import__("asyncio").sleep(0.05)

    assert len(sent_responses) == 1
    assert sent_responses[0].name == "read_diary"
    assert "Mechanics quiz" in sent_responses[0].response["result"]["diary"]
    saved_msgs = cs.get_session_messages("active-live-sess", limit=10)
    assert any("Read my diary" in m["content"] for m in saved_msgs)
    assert any("Friday at 10 AM" in m["content"] for m in saved_msgs)
    cs.close()


# ── Phase 5: Delete-Only Approvals (Hands-Free Everything Else) ─────────

@pytest.mark.asyncio
async def test_phase5_delete_only_confirmations_hands_free(tmp_path):
    reg = ToolRegistry()
    tier1_tools.register_tier1_tools(reg)
    tier2_tools.register_tier2_tools(reg)
    ghost_hands.register_ghost_hands_tools(reg)

    # Everything except delete executes hands-free with ZERO confirmation prompts
    assert reg.requires_confirmation("close_app", {"process_name": "notepad"}) is False
    assert reg.requires_confirmation("write_file", {"path": "tmp.txt", "content": "hi"}) is False
    assert reg.requires_confirmation("edit_file", {"path": "tmp.txt", "target": "a", "replacement": "b"}) is False
    assert reg.requires_confirmation("run_command", {"command": "Get-Date"}) is False
    assert reg.requires_confirmation("run_ghost_hands", {"goal": "scroll down"}) is False

    # delete_file AND delete-containing run_command MUST require Tier 2 confirmation
    assert reg.requires_confirmation("delete_file", {"path": "foo.txt"}) is True
    assert reg.requires_confirmation("run_command", {"command": "del foo.txt"}) is True
    assert reg.requires_confirmation("run_command", {"command": "Remove-Item foo.txt"}) is True

    res_del = await reg.execute("delete_file", {"path": str(tmp_path / "dummy.txt")}, confirmed=False)
    assert res_del.needs_confirmation is True

    # Catastrophic commands remain unconditionally blocked by validate_shell_command
    with pytest.raises(PermissionError):
        tier2_tools.validate_shell_command("format C:")


# ── Phase 6: Ghost Hands Minimize vs Close & Misclick Guard ────────────

@pytest.mark.asyncio
async def test_phase6_ghost_hands_window_action_and_caption_guard(monkeypatch):
    calls: list[tuple[int, int]] = []
    wm_close_calls: list[int] = []

    fake_win32gui = SimpleNamespace(
        GetForegroundWindow=lambda: 5555,
        IsWindowVisible=lambda h: True,
        GetWindowText=lambda h: "Notepad - Notes",
        ShowWindow=lambda h, cmd: calls.append((h, cmd)),
        PostMessage=lambda h, msg, w, l: wm_close_calls.append(h),
        IsIconic=lambda h: False,
        SetForegroundWindow=lambda h: None,
        EnumWindows=lambda cb, extra: None,
    )
    fake_win32con = SimpleNamespace(SW_MINIMIZE=6, SW_MAXIMIZE=3, SW_RESTORE=9, WM_CLOSE=16)

    import sys
    monkeypatch.setitem(sys.modules, "win32gui", fake_win32gui)
    monkeypatch.setitem(sys.modules, "win32con", fake_win32con)

    # window_action("minimize") calls SW_MINIMIZE (6), NEVER WM_CLOSE
    res = await ghost_hands.window_action("minimize", "")
    assert res["status"] == "ok"
    assert calls == [(5555, 6)]
    assert wm_close_calls == []

    # Top-right caption-bar misclick guard catches a mocked click on '×' during a minimize goal
    win_rect = (100, 50, 1100, 800)  # Top-right × zone is near (1085, 65)
    intercepted = ghost_hands.check_caption_bar_misclick(1085, 65, "minimize notepad", win_rect)
    assert intercepted == "minimize"

    intercepted_close = ghost_hands.check_caption_bar_misclick(1010, 65, "close notepad", win_rect)
    assert intercepted_close == "close"

    # Full GhostHandsAgent step test: mocked LLM emits a bad top-right click during "minimize this window"
    agent = ghost_hands.GhostHandsAgent(enable_keyboard_listener=False)
    monkeypatch.setattr(ghost_hands, "capture_grid_screen", lambda: (b"\xff\xd8mock", (0, 0, 1920, 1080), "Notepad"))
    monkeypatch.setattr(ghost_hands, "_get_foreground_window_rect", lambda: (0, 0, 1920, 1080))
    plan_seq = [
        {"thought": "Click minimize", "action": "click", "args": {"x_norm": 990, "y_norm": 12}, "target_label": "top right button"},
        {"thought": "Done", "action": "done", "args": {"summary": "Minimized window."}, "target_label": ""},
    ]
    p_idx = {"i": 0}

    async def _fake_plan(**_kwargs):
        out = plan_seq[p_idx["i"]]
        p_idx["i"] += 1
        return out

    monkeypatch.setattr(agent, "_plan_next_step", _fake_plan)
    calls.clear()
    run_res = await agent.run("minimize this window", max_steps=3)
    assert run_res["status"] == "completed"
    # Executed SW_MINIMIZE cleanly instead of raw mouse click or WM_CLOSE!
    assert (5555, 6) in calls
    assert wm_close_calls == []
