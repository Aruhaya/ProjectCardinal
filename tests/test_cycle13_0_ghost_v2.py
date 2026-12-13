"""Cycle 13.0 verification suite: Ghost Hands V2 (UIA SoM, self-click exclusion, stall guard, Watch-Me-Do-It playbooks)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from backend.main import create_app
from tools import ghost_hands, ghost_playbooks, tier1_tools


@pytest.mark.asyncio
async def test_ghost_self_click_prevention_and_overlay_hide(monkeypatch):
    statuses: list[dict] = []

    async def fake_broadcast(payload: dict) -> None:
        statuses.append(payload)

    # Mock Yui overlay rect at bottom-right (1400, 300, 1900, 1040)
    monkeypatch.setattr(ghost_hands, "get_yui_window_rects", lambda: [(1400, 300, 1900, 1040)])
    monkeypatch.setattr(ghost_hands, "is_yui_foreground", lambda: False)

    assert ghost_hands.is_point_in_yui_window(1600, 700) is True
    assert ghost_hands.is_point_in_yui_window(500, 400) is False

    move_calls: list[tuple[int, int]] = []
    click_calls: list[tuple[int, int]] = []
    write_calls: list[str] = []
    monkeypatch.setattr(ghost_hands.pyautogui, "moveTo", lambda x, y, duration=0: move_calls.append((x, y)))
    monkeypatch.setattr(ghost_hands.pyautogui, "click", lambda x=0, y=0, button="left", clicks=1: click_calls.append((x, y)))
    monkeypatch.setattr(ghost_hands.pyautogui, "write", lambda txt, interval=0: write_calls.append(txt))

    agent = ghost_hands.GhostHandsAgent(broadcast_cb=fake_broadcast, enable_keyboard_listener=False)

    # Direct click inside Yui window MUST be hard-blocked before pyautogui moves
    res_block = agent._execute_primitive("click_element", {"px": 1650, "py": 650, "element_id": 9}, (0, 0, 1920, 1080))
    assert res_block == "Blocked: coordinate is inside Yui's own window"
    assert move_calls == []
    assert click_calls == []

    # Direct type when Yui is foreground MUST be hard-blocked
    monkeypatch.setattr(ghost_hands, "is_yui_foreground", lambda: True)
    res_type_block = agent._execute_primitive("type_text", {"text": "Message Yui spam"}, (0, 0, 1920, 1080))
    assert res_type_block == "Blocked: coordinate is inside Yui's own window"
    assert write_calls == []
    monkeypatch.setattr(ghost_hands, "is_yui_foreground", lambda: False)

    # Verify overlay hide_overlay=True emitted BEFORE capture, and hide_overlay=False restored on exit
    capture_order: list[str] = []

    def fake_som_capture():
        capture_order.append("capture")
        return (b"\xff\xd8mock_a", (0, 0, 1920, 1080), "Brave", [], "")

    async def fake_plan(**_kwargs):
        return {
            "thought": "Already done",
            "goal_achieved": True,
            "action": "done",
            "args": {"summary": "Verified cleanly."},
            "target_label": "",
        }

    monkeypatch.setattr(ghost_hands, "capture_som_screen", fake_som_capture)
    monkeypatch.setattr(agent, "_plan_next_step", fake_plan)

    run_res = await agent.run("Quick verify")
    assert run_res["status"] == "completed"
    assert capture_order == ["capture"]
    assert statuses[0]["active"] is True
    assert statuses[0]["hide_overlay"] is True
    assert statuses[-1]["active"] is False
    assert statuses[-1]["hide_overlay"] is False


@pytest.mark.asyncio
async def test_som_grounding_url_bar_vs_page_input_and_type_into_element(monkeypatch):
    # Role classifier distinguishes Brave address bar from website in-page search box
    assert ghost_playbooks.classify_uia_role("EditControl", "Address and search bar", "OmniboxViewViews") == "browser_url_bar"
    assert ghost_playbooks.classify_uia_role("EditControl", "Search", "search-input") == "page_text_input"

    fake_elements = [
        {
            "id": 1,
            "control_type": "EditControl",
            "name": "Address and search bar",
            "automation_id": "OmniboxViewViews",
            "role_hint": "browser_url_bar",
            "bounds": [200, 48, 1200, 84],
            "center": [700, 66],
        },
        {
            "id": 2,
            "control_type": "EditControl",
            "name": "Search",
            "automation_id": "search-input",
            "role_hint": "page_text_input",
            "bounds": [520, 118, 1060, 162],
            "center": [790, 140],
        },
    ]

    img = Image.new("RGB", (1920, 1080), color=(20, 22, 34))
    jpeg_bytes, composited, legend = ghost_hands.annotate_screenshot_with_som(img, fake_elements)
    assert jpeg_bytes[:2] == b"\xff\xd8"
    assert composited.width <= 1440
    assert '[1] browser_url_bar: "Address and search bar"' in legend
    assert '[2] page_text_input: "Search"' in legend

    monkeypatch.setattr(ghost_hands, "get_yui_window_rects", lambda: [])
    monkeypatch.setattr(ghost_hands, "is_yui_foreground", lambda: False)
    monkeypatch.setattr(ghost_hands, "_get_foreground_window_rect", lambda: (0, 0, 1920, 1080))

    events: list[tuple] = []
    monkeypatch.setattr(ghost_hands.pyautogui, "moveTo", lambda x, y, duration=0: events.append(("move", x, y)))
    monkeypatch.setattr(ghost_hands.pyautogui, "click", lambda x=0, y=0, button="left", clicks=1: events.append(("click", x, y)))
    monkeypatch.setattr(ghost_hands.pyautogui, "hotkey", lambda *keys: events.append(("hotkey", keys)))
    monkeypatch.setattr(ghost_hands.pyautogui, "press", lambda key: events.append(("press", key)))
    monkeypatch.setattr(ghost_hands.pyautogui, "write", lambda txt, interval=0: events.append(("write", txt)))

    agent = ghost_hands.GhostHandsAgent(enable_keyboard_listener=False)
    monkeypatch.setattr(
        ghost_hands,
        "capture_som_screen",
        lambda: (jpeg_bytes, (0, 0, 1920, 1080), "YouTube - Brave", fake_elements, legend),
    )

    step_plans = [
        {
            "thought": "Type redbull into the YouTube page search bar [2], leaving [1] URL bar alone",
            "goal_achieved": False,
            "action": "type_into_element",
            "args": {"element_id": 2, "text": "redbull", "press_enter": True, "clear_first": True},
            "target_label": "Search",
        },
        {
            "thought": "Search results submitted cleanly",
            "goal_achieved": True,
            "action": "done",
            "args": {"summary": "Searched YouTube for redbull."},
            "target_label": "",
        },
    ]
    idx = {"n": 0}

    async def fake_plan(**_kwargs):
        out = step_plans[idx["n"]]
        idx["n"] += 1
        return out

    monkeypatch.setattr(agent, "_plan_next_step", fake_plan)
    res = await agent.run("search redbull inside open youtube page")
    assert res["status"] == "completed"
    # Clicked page search element center (790, 140), NOT address bar (700, 66)!
    assert ("click", 790, 140) in events
    assert ("click", 700, 66) not in events
    assert ("write", "redbull") in events
    assert ("press", "enter") in events


@pytest.mark.asyncio
async def test_direct_youtube_search_routing(monkeypatch):
    opened_urls: list[str] = []

    async def fake_open_url(url: str):
        opened_urls.append(url)
        return {"url": url, "browser": "brave", "site_title": "YouTube"}

    monkeypatch.setattr(tier1_tools, "open_url", fake_open_url)
    res = await tier1_tools.search_brave("redbull racing highlight", engine="youtube")
    assert res["engine"] == "youtube"
    assert opened_urls[-1] == "https://www.youtube.com/results?search_query=redbull+racing+highlight"

    from backend.orchestrator import Orchestrator
    orch = Orchestrator.__new__(Orchestrator)
    orch._pending_routine_checkin_until = 0.0
    orch._routine_modes_cache = {}
    orch.live_copilot = None

    reply_src = await orch._try_deterministic_tier1("search redbull highlights on youtube", [], "system")
    assert reply_src is not None
    assert "Searching YouTube in Brave" in reply_src[0]
    assert len(opened_urls) == 2

    # Explicit Ghost Hands phrasing bypasses direct URL shortcut so user can test visual control on open page
    reply_explicit = await orch._try_deterministic_tier1("use ghost hands to search redbull on youtube", [], "system")
    assert len(opened_urls) == 2 or reply_explicit is None


@pytest.mark.asyncio
async def test_early_exit_dynamic_ceiling_and_loop_breakers(monkeypatch):
    monkeypatch.setattr(ghost_hands, "get_yui_window_rects", lambda: [])
    monkeypatch.setattr(ghost_hands, "is_yui_foreground", lambda: False)
    monkeypatch.setattr(ghost_hands.pyautogui, "moveTo", lambda *a, **kw: None)
    monkeypatch.setattr(ghost_hands.pyautogui, "click", lambda *a, **kw: None)

    agent = ghost_hands.GhostHandsAgent(enable_keyboard_listener=False)

    # Dynamic step ceiling allows up to 20 steps without being clamped to 10; 2-step goal exits immediately
    img1 = Image.new("RGB", (160, 90), color=(15, 20, 30))
    img2 = Image.new("RGB", (160, 90), color=(95, 110, 140))
    b1, _, _ = ghost_hands.annotate_screenshot_with_som(img1, [])
    b2, _, _ = ghost_hands.annotate_screenshot_with_som(img2, [])

    frames = [b1, b2]
    fidx = {"i": 0}
    monkeypatch.setattr(
        ghost_hands,
        "capture_som_screen",
        lambda: (frames[min(fidx["i"], len(frames) - 1)], (0, 0, 1920, 1080), "App", [], ""),
    )

    async def two_step_plan(**kwargs):
        step_idx = kwargs["step_idx"]
        fidx["i"] = step_idx
        if step_idx == 1:
            return {"thought": "Click button", "goal_achieved": False, "action": "click", "args": {"x_norm": 200, "y_norm": 200}, "target_label": "Go"}
        return {"thought": "Visible success", "goal_achieved": True, "action": "click", "args": {"x_norm": 999, "y_norm": 999}, "target_label": "Unneeded"}

    monkeypatch.setattr(agent, "_plan_next_step", two_step_plan)
    res_early = await agent.run("Do quick task")
    assert res_early["status"] == "completed"
    # Even though plan #2 had action="click", goal_achieved=True forced instant exit without executing click #2!
    assert res_early["steps_executed"] == 2

    # Action loop breaker: same (action, args) repeated twice in a row triggers stopped_for_user
    monkeypatch.setattr(ghost_hands, "capture_som_screen", lambda: (b1 if idx_repeat["c"] % 2 == 0 else b2, (0, 0, 1920, 1080), "App", [], ""))
    idx_repeat = {"c": 0}

    async def repeat_action_plan(**_kwargs):
        idx_repeat["c"] += 1
        return {"thought": "Try again", "goal_achieved": False, "action": "click", "args": {"x_norm": 300, "y_norm": 300}, "target_label": "StuckBtn"}

    monkeypatch.setattr(agent, "_plan_next_step", repeat_action_plan)
    res_loop = await agent.run("Repeat test", max_steps=15)
    assert res_loop["status"] == "stopped_for_user"
    assert "screen stopped changing" in res_loop["summary"]

    # Visual stall breaker: 3 consecutive visually identical screenshots halt with stopped_for_user
    monkeypatch.setattr(ghost_hands, "capture_som_screen", lambda: (b1, (0, 0, 1920, 1080), "FrozenApp", [], ""))
    step_num = {"k": 0}

    async def varying_action_plan(**_kwargs):
        step_num["k"] += 1
        return {
            "thought": f"Step {step_num['k']}",
            "goal_achieved": False,
            "action": "click",
            "args": {"x_norm": 100 + step_num["k"] * 25, "y_norm": 200},
            "target_label": f"Target{step_num['k']}",
        }

    monkeypatch.setattr(agent, "_plan_next_step", varying_action_plan)
    res_stall = await agent.run("Visual stall test", max_steps=10)
    assert res_stall["status"] == "stopped_for_user"
    assert "screen stopped changing" in res_stall["summary"]


@pytest.mark.asyncio
async def test_watch_me_do_it_recording_parameterization_and_replay(tmp_path, monkeypatch):
    pb_file = tmp_path / "playbooks.json"
    monkeypatch.setattr(ghost_playbooks, "PLAYBOOKS_PATH", pb_file)
    monkeypatch.setattr(ghost_hands, "get_yui_window_rects", lambda: [])
    monkeypatch.setattr(ghost_hands, "is_yui_foreground", lambda: False)
    monkeypatch.setattr(ghost_hands, "get_primary_monitor_bounds", lambda: (0, 0, 1920, 1080))
    monkeypatch.setattr(ghost_hands, "_get_last_non_yui_hwnd", lambda _app="": 4444)

    # 1. Watch Me Do It training recorder captures click + "redbull" + Enter -> {{query}}
    rec = ghost_playbooks.GhostTrainingRecorder(
        name="Search YouTube",
        description="Search YouTube video page",
        sample_param="redbull",
        enable_listeners=False,
        save_path=pb_file,
    )
    rec.start()
    # Yui click inside overlay MUST be skipped
    assert rec.record_click(1700, 800, uia_info={"is_yui": True}) is None

    # Click page Search box outside Yui
    rec.record_click(
        790,
        140,
        uia_info={
            "element_name": "Search",
            "control_type": "EditControl",
            "automation_id": "yt-search-input",
            "role_hint": "page_text_input",
            "window_title": "YouTube - Brave",
            "rel_x": 0.41,
            "rel_y": 0.13,
            "is_yui": False,
        },
    )
    for ch in "redbull":
        rec.record_key(ch)
    rec.record_key("enter")
    stop_res = rec.stop(path=pb_file)
    assert stop_res["saved"] is True
    pb = stop_res["playbook"]
    assert pb["source"] == "user_taught"
    assert "query" in pb["parameters"]
    assert pb["steps"][0]["action"] == "type_into_element"
    assert pb["steps"][0]["text_template"] == "{{query}}"
    assert pb["steps"][0]["press_enter"] is True

    # 2. Match parameterized trigger on a brand new query
    matched = ghost_playbooks.match_playbook("Search YouTube for max verstappen", path=pb_file)
    assert matched is not None
    matched_pb, extracted_params = matched
    assert extracted_params["query"] == "max verstappen"

    # 3. Replay matched playbook using live UIA lookup (no mouse/keyboard side effects)
    live_elements = [
        {
            "id": 1,
            "control_type": "EditControl",
            "name": "Address and search bar",
            "automation_id": "OmniboxViewViews",
            "role_hint": "browser_url_bar",
            "bounds": [200, 48, 1200, 84],
            "center": [700, 66],
        },
        {
            "id": 2,
            "control_type": "EditControl",
            "name": "Search",
            "automation_id": "yt-search-input",
            "role_hint": "page_text_input",
            "bounds": [500, 120, 1080, 166],
            "center": [790, 143],
        },
    ]
    monkeypatch.setattr(ghost_hands, "inspect_foreground_uia_elements", lambda *a, **kw: live_elements)

    executed_calls: list[tuple[str, dict]] = []
    agent = ghost_hands.GhostHandsAgent(enable_keyboard_listener=False)
    monkeypatch.setattr(
        agent,
        "_execute_primitive",
        lambda act, args, bounds: executed_calls.append((act, dict(args))) or "replayed_ok",
    )

    rep = await ghost_playbooks.replay_playbook(
        matched_pb,
        "Search YouTube for max verstappen",
        agent,
        params=extracted_params,
        path=pb_file,
    )
    assert rep["status"] == "completed"
    assert rep["source"] == "playbook_replay"
    assert executed_calls[0][0] == "type_into_element"
    assert executed_calls[0][1]["text"] == "max verstappen"
    assert executed_calls[0][1]["px"] == 790
    assert executed_calls[0][1]["py"] == 143

    updated_pbs = ghost_playbooks.list_playbooks(pb_file)
    assert updated_pbs[0]["success_count"] == 1


@pytest.mark.asyncio
async def test_auto_learn_playbook_and_ghost_api_endpoints(tmp_path, monkeypatch):
    pb_file = tmp_path / "playbooks.json"
    monkeypatch.setattr(ghost_playbooks, "PLAYBOOKS_PATH", pb_file)

    # Auto-learn from clean 2-step Vision workflow
    monkeypatch.setattr(ghost_hands, "get_yui_window_rects", lambda: [])
    monkeypatch.setattr(ghost_hands, "is_yui_foreground", lambda: False)
    monkeypatch.setattr(ghost_hands, "_get_foreground_window_rect", lambda: (0, 0, 1920, 1080))
    monkeypatch.setattr(ghost_hands.pyautogui, "moveTo", lambda *a, **kw: None)
    monkeypatch.setattr(ghost_hands.pyautogui, "click", lambda *a, **kw: None)
    monkeypatch.setattr(ghost_hands.pyautogui, "hotkey", lambda *a, **kw: None)
    monkeypatch.setattr(ghost_hands.pyautogui, "press", lambda *a, **kw: None)
    monkeypatch.setattr(ghost_hands.pyautogui, "write", lambda *a, **kw: None)

    img1 = Image.new("RGB", (120, 80), color=(10, 10, 20))
    img2 = Image.new("RGB", (120, 80), color=(40, 60, 90))
    img3 = Image.new("RGB", (120, 80), color=(110, 130, 170))
    frames = [
        ghost_hands.annotate_screenshot_with_som(img1, [])[0],
        ghost_hands.annotate_screenshot_with_som(img2, [])[0],
        ghost_hands.annotate_screenshot_with_som(img3, [])[0],
    ]
    elements = [
        {"id": 1, "control_type": "ButtonControl", "name": "New Tab", "automation_id": "new_tab", "role_hint": "button", "bounds": [10, 10, 50, 40], "center": [30, 25]},
        {"id": 2, "control_type": "EditControl", "name": "Filter", "automation_id": "filter", "role_hint": "page_text_input", "bounds": [100, 100, 300, 140], "center": [200, 120]},
    ]
    monkeypatch.setattr(
        ghost_hands,
        "capture_som_screen",
        lambda: (frames[min(step_c["n"], 2)], (0, 0, 1920, 1080), "Workspace - App", elements, "legend"),
    )
    step_c = {"n": 0}
    agent = ghost_hands.GhostHandsAgent(enable_keyboard_listener=False, auto_learn=True)

    async def multi_step_plan(**kwargs):
        step_c["n"] += 1
        if kwargs["step_idx"] == 1:
            return {"thought": "Click tab", "goal_achieved": False, "action": "click_element", "args": {"element_id": 1}, "target_label": "New Tab"}
        if kwargs["step_idx"] == 2:
            return {"thought": "Type filter", "goal_achieved": False, "action": "type_into_element", "args": {"element_id": 2, "text": "notes", "press_enter": True}, "target_label": "Filter"}
        return {"thought": "Finished", "goal_achieved": True, "action": "done", "args": {"summary": "Filtered notes."}, "target_label": ""}

    monkeypatch.setattr(agent, "_plan_next_step", multi_step_plan)
    res = await agent.run("Open new tab and filter notes", max_steps=10)
    assert res["status"] == "completed"

    learned = ghost_playbooks.list_playbooks(pb_file)
    assert len(learned) == 1
    assert learned[0]["source"] == "auto_learned"
    assert len(learned[0]["steps"]) == 2

    # REST endpoints smoke check via FastAPI TestClient
    from fastapi.testclient import TestClient

    app = create_app()
    app.state.orchestrator = SimpleNamespace()
    with TestClient(app) as client:
        resp_list = client.get("/api/ghost/playbooks")
        assert resp_list.status_code == 200
        assert len(resp_list.json()["playbooks"]) == 1

        pb_id = resp_list.json()["playbooks"][0]["id"]
        resp_del = client.delete(f"/api/ghost/playbooks/{pb_id}")
        assert resp_del.status_code == 200
        assert ghost_playbooks.list_playbooks(pb_file) == []
