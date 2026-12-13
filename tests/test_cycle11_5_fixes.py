"""Cycle 11.5 tests: Live Co-Pilot multi-turn & barge-in, 'I'm home' check-in, and Routines Studio API."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.orchestrator import Orchestrator
from backend.routes.api import router as api_router
from brain.live_copilot import LiveCopilotSession
from tools import workspace_modes


def _make_live_event(
    *,
    pcm: bytes | None = None,
    interrupted: bool = False,
    in_text: str | None = None,
    out_text: str | None = None,
    turn_complete: bool = False,
):
    parts = [SimpleNamespace(inline_data=SimpleNamespace(data=pcm))] if pcm else None
    model_turn = SimpleNamespace(parts=parts) if parts else None
    sc = SimpleNamespace(
        interrupted=interrupted,
        model_turn=model_turn,
        input_transcription=SimpleNamespace(text=in_text) if in_text else None,
        output_transcription=SimpleNamespace(text=out_text) if out_text else None,
        turn_complete=turn_complete,
    )
    return SimpleNamespace(server_content=sc)


@pytest.mark.asyncio
async def test_live_copilot_multi_turn_and_non_destructive_barge_in():
    emitted: list[dict] = []

    async def _cb(payload: dict) -> None:
        emitted.append(payload)

    lc = LiveCopilotSession(broadcast_cb=_cb)
    lc._running = True
    lc._out_player.clear_playback_queue = MagicMock(wraps=lc._out_player.clear_playback_queue)
    lc._out_player.push_pcm24k = MagicMock()
    lc._out_player.stop = MagicMock()

    # Turn 1 -> Turn 2 (barge-in interrupted) -> Turn 3 -> Turn 4 (voice stop command) -> EOF
    turns = [
        [
            _make_live_event(pcm=b"\x01\x00" * 16, in_text="Turn one?", out_text="Reply one."),
            _make_live_event(turn_complete=True),
        ],
        [
            _make_live_event(pcm=b"\x02\x00" * 16),
            _make_live_event(interrupted=True),
        ],
        [
            _make_live_event(pcm=b"\x03\x00" * 16, in_text="Turn three?", out_text="Reply three."),
            _make_live_event(turn_complete=True),
        ],
        [
            _make_live_event(in_text="stop live mode", turn_complete=True),
        ],
        [],
    ]
    turn_idx = 0

    class _MockSession:
        def receive(self):
            nonlocal turn_idx
            items = turns[turn_idx] if turn_idx < len(turns) else []
            turn_idx += 1

            async def _gen():
                for item in items:
                    yield item

            return _gen()

    await lc._receive_loop(_MockSession())

    # Processed all 4 turns without dropping after Turn 1 or Turn 2 interrupt
    user_msgs = [m["text"] for m in emitted if m.get("type") == "user_transcript"]
    assistant_msgs = [m["text"] for m in emitted if m.get("type") == "assistant_text"]
    live_states = [m["state"] for m in emitted if m.get("type") == "live_state"]

    assert "⚡ Live: Turn one?" in user_msgs
    assert "⚡ Live: Turn three?" in user_msgs
    assert "Reply one." in assistant_msgs
    assert "Reply three." in assistant_msgs
    assert "listening" in live_states
    assert lc._out_player.clear_playback_queue.call_count >= 1
    assert lc._out_player.stop.call_count == 0
    assert lc._running is False


@pytest.mark.asyncio
async def test_im_home_checkin_and_followup_execution(tmp_path, monkeypatch):
    modes_file = tmp_path / "workspace_modes.json"
    monkeypatch.setattr(workspace_modes, "MODES_PATH", modes_file)
    workspace_modes.load_workspace_modes()
    workspace_modes.get_focus_guard().stop()

    orch = Orchestrator()
    orch.reload_routine_index()

    reply_home, src = await orch._try_deterministic_tier1("I'm home", [], "")
    assert src == "local"
    assert reply_home.endswith("?")
    assert "arghya" not in reply_home.lower()
    assert "study" in reply_home.lower()
    assert "game" in reply_home.lower()
    assert orch._pending_routine_checkin_until > time.monotonic()

    with patch("tools.tier1_tools.open_url", AsyncMock(return_value={"site_title": "Student Planner"})) as mock_url:
        with patch("tools.os_control.set_volume", AsyncMock(return_value={"volume": 35})) as mock_vol:
            with patch("tools.planner_tools.get_planner_deadlines", AsyncMock(return_value={"deadlines": []})):
                reply_study, _ = await orch._try_deterministic_tier1("study", [], "")
                assert "study" in reply_study.lower()
                assert "arghya" not in reply_study.lower()
                assert orch._pending_routine_checkin_until == 0.0
                mock_url.assert_awaited_once_with("https://project-yui.vercel.app")
                mock_vol.assert_awaited_once_with(35)
    workspace_modes.get_focus_guard().stop()

    # Cancel branch ("just chilling")
    await orch._try_deterministic_tier1("I'm back", [], "")
    assert orch._pending_routine_checkin_until > time.monotonic()
    reply_cancel, _ = await orch._try_deterministic_tier1("just chilling", [], "")
    assert orch._pending_routine_checkin_until == 0.0
    assert "arghya" not in reply_cancel.lower()


@pytest.mark.asyncio
async def test_routine_compiler_and_crud_api_hot_reload(tmp_path, monkeypatch):
    modes_file = tmp_path / "workspace_modes.json"
    monkeypatch.setattr(workspace_modes, "MODES_PATH", modes_file)
    workspace_modes.load_workspace_modes()

    # Force deterministic heuristic path so test never waits on external network
    monkeypatch.setattr(
        "tools.workspace_modes.get_settings",
        lambda: MagicMock(
            gemini_api_key="",
            gemini_classifier_model="gemini-3.5-flash-lite",
            ollama_url="http://127.0.0.1:59999",
            ollama_banter_model="qwen3:8b",
            ollama_num_ctx=8192,
            yui_port=8321,
        ),
    )

    orch = Orchestrator()
    workspace_modes.set_routine_reload_hook(orch.reload_routine_index)
    orch.reload_routine_index()

    test_app = FastAPI()
    test_app.include_router(api_router)
    test_app.state.orchestrator = orch
    client = TestClient(test_app)

    comp_resp = client.post(
        "/api/routines/compile",
        json={
            "title": "Late Night Game Dev",
            "triggers": ["dev sprint", "let's build"],
            "prompt": "Open VS Code, open GitHub in Brave, set volume to 45, and turn on Focus Guard for 60 mins",
            "focus_guard_enabled": True,
            "duration_minutes": 60,
            "include_in_checkin": True,
            "save": False,
        },
    )
    assert comp_resp.status_code == 200
    comp_data = comp_resp.json()
    assert comp_data["saved"] is False
    steps = comp_data["routine"]["steps"]
    tools_used = [s["tool"] for s in steps]
    assert tools_used == ["open_application", "open_url", "set_volume", "control_focus_guard"]

    # Save via POST /api/routines and confirm orchestrator triggers hot-reload immediately
    save_resp = client.post("/api/routines", json=comp_data["routine"])
    assert save_resp.status_code == 200
    rid = save_resp.json()["routine"]["id"]
    assert rid == "late_night_game_dev"

    list_resp = client.get("/api/routines")
    assert list_resp.status_code == 200
    ids = [r["id"] for r in list_resp.json()["routines"]]
    assert rid in ids
    assert rid in orch._routine_modes_cache

    with patch("tools.tier2_tools.launch_app", AsyncMock(return_value={"launched": "VS Code"})):
        with patch("tools.tier1_tools.open_url", AsyncMock(return_value={"site_title": "GitHub"})):
            with patch("tools.os_control.set_volume", AsyncMock(return_value={"volume": 45})):
                reply, _ = await orch._try_deterministic_tier1("let's build", [], "")
                assert "late night game dev" in reply.lower()
                assert workspace_modes.get_focus_guard().status()["active"] is True
    workspace_modes.get_focus_guard().stop()

    del_resp = client.delete(f"/api/routines/{rid}")
    assert del_resp.status_code == 200
    assert rid not in orch._routine_modes_cache
