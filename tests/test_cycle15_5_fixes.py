"""Cycle 15.5 Stabilization Verification Suite:
1. Mobile /mobile LAN access, opaque dark background, safeUuid fallback & /api/remote/toggle
2. Desk Briefing & Session Continuity hygiene (zero name-dropping, zero idle fluff, mirror clear)
3. Electron BrowserWindow titlebar-sliver prevention hardening
4. Screenshot overlay hide/restore, Ghost Hands V2 browser_url_bar block, press_enter, ROI stall, follow-up & WhatsApp send lock
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import auth as auth_mod
from backend.main import create_app
from backend.orchestrator import Orchestrator
from backend.proactive import ProactiveEngine
from backend.routes.api import router as api_router
from config.settings import PROJECT_ROOT, get_settings
from memory.chat_store import ChatStore
from memory.reminders import ReminderStore
from memory.session_continuity import is_trivial_idle_thread, sanitize_continuity_text, summarize_session
from tools import ghost_hands, planner_tools, tier1_tools, vision_tools


def test_mobile_static_assets_open_remote_auth_and_toggle_isolated_env(tmp_path, monkeypatch):
    # Ensure isolated .env so real workspace .env and data/ are NEVER modified
    fake_root = tmp_path / "proj"
    (fake_root / "data").mkdir(parents=True)
    env_file = fake_root / ".env"
    env_file.write_text("GEMINI_API_KEY=secret_keep\nYUI_API_TOKEN=tok123456\n", encoding="utf-8")

    monkeypatch.setattr(auth_mod, "PROJECT_ROOT", fake_root)
    monkeypatch.setattr("config.settings.PROJECT_ROOT", fake_root)
    monkeypatch.setenv("YUI_API_TOKEN", "tok123456")
    get_settings.cache_clear()

    res = auth_mod.set_remote_enabled(True, env_path=env_file)
    assert res["remote_enabled"] is True
    assert res["bind_host"] == "0.0.0.0"
    env_text = env_file.read_text(encoding="utf-8")
    assert "GEMINI_API_KEY=secret_keep" in env_text
    assert "YUI_REMOTE_ENABLED=true" in env_text

    # Test FastAPI endpoint /api/remote/toggle + auth enforcement via full create_app()
    app = create_app()
    client = TestClient(app)

    # /mobile HTML and built JS/CSS assets under /assets/* must serve WITHOUT Bearer auth
    r_mobile = client.get("/mobile", headers={"x-forwarded-for": "192.168.1.44"})
    assert r_mobile.status_code == 200
    assert "<!DOCTYPE html>" in r_mobile.text
    assert "electron-overlay" in r_mobile.text

    assets_dir = PROJECT_ROOT / "ui" / "dist" / "assets"
    js_assets = list(assets_dir.glob("*.js"))
    assert js_assets, "Expected built JS asset in ui/dist/assets"
    r_asset = client.get(f"/assets/{js_assets[0].name}", headers={"x-forwarded-for": "192.168.1.44"})
    assert r_asset.status_code == 200

    # Remote request WITHOUT Bearer token must fail 401 on /api/* and 4401 on /ws
    r_api_unauth = client.get("/api/proactive/config", headers={"x-forwarded-for": "192.168.1.44"})
    assert r_api_unauth.status_code == 401
    assert client.get("/api/remote/info", headers={"x-forwarded-for": "192.168.1.44"}).status_code == 403

    r_toggle_remote = client.post(
        "/api/remote/toggle",
        json={"enabled": True},
        headers={"x-forwarded-for": "192.168.1.44", "authorization": "Bearer tok123456"},
    )
    assert r_toggle_remote.status_code == 403

    r_toggle_local = client.post("/api/remote/toggle", json={"enabled": False})
    assert r_toggle_local.status_code == 200
    body = r_toggle_local.json()
    assert body["remote_enabled"] is False
    assert body["bind_host"] == "127.0.0.1"
    assert "New-NetFirewallRule" in body["firewall_command"]
    assert "YUI_REMOTE_ENABLED=false" in env_file.read_text(encoding="utf-8")

    with pytest.raises(Exception):
        with client.websocket_connect("/ws", headers={"x-forwarded-for": "192.168.1.44"}):
            pass

    # Verify MobileCompanion & useWebSocket have zero bare crypto.randomUUID calls
    mc_src = (PROJECT_ROOT / "ui" / "src" / "components" / "MobileCompanion.tsx").read_text(encoding="utf-8")
    ws_src = (PROJECT_ROOT / "ui" / "src" / "hooks" / "useWebSocket.ts").read_text(encoding="utf-8")
    assert "crypto.randomUUID(" not in mc_src
    assert "crypto.randomUUID(" not in ws_src
    assert "safeUuid(" in mc_src and "safeUuid(" in ws_src

    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_briefing_and_continuity_sanitize_names_and_idle_fluff(tmp_path):
    assert is_trivial_idle_thread("User Arghya initiated no actual tasks or projects.") is True
    assert is_trivial_idle_thread("Idle conversation only.") is True
    assert is_trivial_idle_thread("Finish mechanics tutorial sheet by Friday") is False

    cleaned = sanitize_continuity_text("User Arghya reviewed physics notes with Yui.")
    assert "arghya" not in cleaned.lower()

    db_path = tmp_path / "chat.db"
    cs = ChatStore(db_path=db_path)
    cs.save_message("idle_sess", "user", "hey")
    cs.save_message("idle_sess", "assistant", "sup")
    await summarize_session("idle_sess", cs)
    summaries = cs.get_recent_session_summaries(limit=1)
    assert len(summaries) == 1
    latest = summaries[0]
    assert "arghya" not in latest["summary"].lower()
    assert latest["open_threads"] == ""

    # Mirror clear-test + delete-single verification
    mirror_file = tmp_path / "mirror.json"
    mirror_file.write_text(json.dumps({
        "quests": [
            {"id": "t1", "title": "Add a test assignment 'Mechanics Review'", "due": "2026-12-31"},
            {"id": "real1", "title": "Physics Lab Report", "due": "2026-12-20"},
        ],
        "deadlines": [
            {"id": "t1", "title": "Add a test assignment 'Mechanics Review'", "due": "2026-12-31"},
            {"id": "real1", "title": "Physics Lab Report", "due": "2026-12-20"},
        ],
        "deletedQuestIds": [],
    }), encoding="utf-8")

    # Monkeypatch-free check via module attribute swap cleanly restored
    orig_mirror = planner_tools.MIRROR_PATH
    try:
        planner_tools.MIRROR_PATH = mirror_file
        res = planner_tools.clear_test_mirror_entries()
        assert res["removed"] == 1
        assert [q["id"] for q in planner_tools.list_mirror_quests()] == ["real1"]
        assert planner_tools.delete_mirror_quest("real1") is True
        assert planner_tools.list_mirror_quests() == []
    finally:
        planner_tools.MIRROR_PATH = orig_mirror

    # ProactiveEngine briefing omits blank/idle open threads & strips names
    rem_db = tmp_path / "reminders.db"
    ReminderStore(db_path=rem_db)
    pe = ProactiveEngine(
        prefs_path=tmp_path / "prefs.json",
        state_path=tmp_path / "state.json",
        planner_mirror_path=mirror_file,
        reminders_db_path=rem_db,
        chat_db_path=db_path,
        telemetry_fn=lambda: {"gpu_temp_c": 45.0, "d_free_gb": 120.0},
    )
    cs.upsert_session_summary(
        session_id="noisy_sess",
        started_at="2026-12-01T10:00:00",
        ended_at="2026-12-01T10:05:00",
        turn_count=2,
        summary="User Arghya chatted briefly.",
        open_threads="User initiated no actual tasks or projects.",
        last_topics="",
    )
    briefing = pe.build_desk_briefing()
    assert "arghya" not in briefing["summary_text"].lower()
    assert "no actual tasks" not in briefing["summary_text"].lower()
    assert briefing["last_thread"] is None


def test_electron_windows_hardened_and_node_syntax_valid():
    main_js_path = PROJECT_ROOT / "desktop" / "main.js"
    src = main_js_path.read_text(encoding="utf-8")

    for required in (
        'title: ""',
        "frame: false",
        "thickFrame: false",
        "transparent: true",
        "hasShadow: false",
        "roundedCorners: false",
        "autoHideMenuBar: true",
        "skipTaskbar: true",
        "show: false",
        "setMenuBarVisibility(false)",
        '"page-title-updated"',
        "summonWindow.setOpacity(0)",
    ):
        assert required in src, f"Missing Electron titlebar hardening flag: {required}"

    res = subprocess.run(
        ["node", "--check", str(main_js_path)],
        capture_output=True,
        text=True,
        timeout=10.0,
    )
    assert res.returncode == 0, res.stderr


@pytest.mark.asyncio
async def test_screenshot_and_vision_hide_and_restore_overlay(monkeypatch):
    events: list[dict] = []

    async def fake_broadcaster(payload: dict) -> None:
        events.append(payload)

    monkeypatch.setattr(ghost_hands, "_GHOST_BROADCASTER", fake_broadcaster)

    class _FakeShot:
        size = (20, 20)
        bgra = bytes([0, 128, 255, 255] * 400)

    class _FakeMss:
        monitors = [{"left": 0, "top": 0, "width": 20, "height": 20}, {"left": 0, "top": 0, "width": 20, "height": 20}]
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def grab(self, mon): return _FakeShot()

    monkeypatch.setattr(tier1_tools.mss, "mss", _FakeMss)
    b64 = await tier1_tools.take_screenshot()
    assert len(b64) > 10
    assert events == [
        {"type": "overlay_capture_hide", "hidden": True},
        {"type": "overlay_capture_hide", "hidden": False},
    ]

    # Even if capture inside analyze_screen raises, overlay_capture_hide=False MUST restore cleanly
    events.clear()
    monkeypatch.setenv("GEMINI_API_KEY", "test_key_valid")
    get_settings.cache_clear()
    monkeypatch.setattr(vision_tools, "_capture_screen_bytes", lambda _scope: (_ for _ in ()).throw(RuntimeError("mss boom")))
    with pytest.raises(RuntimeError, match="mss boom"):
        await vision_tools.analyze_screen("Check screen")
    assert events == [
        {"type": "overlay_capture_hide", "hidden": True},
        {"type": "overlay_capture_hide", "hidden": False},
    ]
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_ghost_hands_url_bar_block_press_enter_and_roi_stall(monkeypatch):
    # 1. validate_ghost_action blocks browser_url_bar on in-page search goals
    ok, reason = ghost_hands.validate_ghost_action(
        action="type_into_element",
        args={"element_id": 1, "text": "lo-fi beats"},
        element={"id": 1, "role_hint": "browser_url_bar", "name": "Address and search bar"},
        goal="Search YouTube for lo-fi beats",
    )
    assert ok is False
    assert "browser_url_bar" in reason

    # Explicit navigate-to-URL goals STILL allow browser_url_bar
    ok_nav, _ = ghost_hands.validate_ghost_action(
        action="type_into_element",
        args={"element_id": 1, "text": "https://github.com"},
        element={"id": 1, "role_hint": "browser_url_bar", "name": "Address and search bar"},
        goal="Go to https://github.com using the address bar",
    )
    assert ok_nav is True

    # 2. type_into_element defaults press_enter=True on search inputs (overridable if False)
    press_calls: list[str] = []
    monkeypatch.setattr(ghost_hands, "get_yui_window_rects", lambda: [])
    monkeypatch.setattr(ghost_hands, "is_yui_foreground", lambda: False)
    monkeypatch.setattr(ghost_hands.pyautogui, "moveTo", lambda *a, **kw: None)
    monkeypatch.setattr(ghost_hands.pyautogui, "click", lambda *a, **kw: None)
    monkeypatch.setattr(ghost_hands.pyautogui, "hotkey", lambda *a, **kw: None)
    monkeypatch.setattr(ghost_hands.pyautogui, "write", lambda *a, **kw: None)
    monkeypatch.setattr(ghost_hands.pyautogui, "press", lambda k: press_calls.append(k))

    agent = ghost_hands.GhostHandsAgent(enable_keyboard_listener=False)
    agent._execute_primitive(
        "type_into_element",
        {"px": 400, "py": 120, "text": "calculus", "_role_hint": "page_text_input"},
        (0, 0, 1920, 1080),
    )
    assert "enter" in press_calls

    press_calls.clear()
    agent._execute_primitive(
        "type_into_element",
        {"px": 400, "py": 120, "text": "calculus", "_role_hint": "page_text_input", "press_enter": False},
        (0, 0, 1920, 1080),
    )
    assert "enter" not in press_calls

    # 3. Distinct non-wait steps tolerate up to 3 static frames and stop at 4th unchanged frame
    step_counter = {"i": 0}
    distinct_plans = [
        {"thought": "focus page", "goal_achieved": False, "action": "click", "args": {"x_norm": 400, "y_norm": 120}},
        {"thought": "scroll slightly", "goal_achieved": False, "action": "scroll", "args": {"amount": -200, "x_norm": 400, "y_norm": 300}},
        {"thought": "type search", "goal_achieved": False, "action": "type_text", "args": {"text": "test"}},
        {"thought": "press tab", "goal_achieved": False, "action": "press_hotkey", "args": {"keys": ["tab"]}},
        {"thought": "fifth action", "goal_achieved": False, "action": "scroll", "args": {"amount": -100, "x_norm": 500, "y_norm": 500}},
    ]
    from PIL import Image
    import io
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), (12, 16, 28)).save(buf, format="JPEG")
    const_jpeg = buf.getvalue()

    monkeypatch.setattr(ghost_hands.pyautogui, "scroll", lambda *a, **kw: None)
    monkeypatch.setattr(ghost_hands, "capture_som_screen", lambda: (const_jpeg, (0, 0, 1920, 1080), "Brave", [], ""))

    async def fake_plan(**_kwargs):
        idx = step_counter["i"]
        step_counter["i"] += 1
        return distinct_plans[idx]

    monkeypatch.setattr(agent, "_plan_next_step", fake_plan)
    stall_res = await agent.run("Distinct steps stall test", max_steps=10, use_playbooks=False)
    assert stall_res["status"] == "stopped_for_user"
    # Step 1->5: step 2 (unchanged=1), step 3 (unchanged=2), step 4 (unchanged=3), step 5 (unchanged=4 -> stop)
    assert step_counter["i"] == 4


@pytest.mark.asyncio
async def test_orchestrator_ghost_followup_and_whatsapp_send_guardrail(monkeypatch):
    orch = Orchestrator()

    # Short Ghost Hands follow-up carries prior actionable goal cleanly
    history = [
        {"role": "user", "content": "Open YouTube and search for lofi study beats"},
        {"role": "assistant", "content": "Tried clicking earlier."},
    ]
    resolved = orch._resolve_ghost_hands_request("try again", history, "sess_a")
    assert resolved is not None
    assert "lofi study beats" in resolved.lower()

    resolved_gh = orch._resolve_ghost_hands_request("use your ghost hands", history, "sess_b")
    assert resolved_gh is not None
    assert "lofi study beats" in resolved_gh.lower()

    # Pure non-ghost chat should NOT hijack "try again" without actionable prior context
    assert orch._resolve_ghost_hands_request("try again", [{"role": "user", "content": "hi"}], "sess_c") is None

    # WhatsApp send intents must deterministically fail-safe before local banter or Ghost Hands
    monkeypatch.setenv("ALLOW_WHATSAPP_SEND", "false")
    get_settings.cache_clear()
    for send_prompt in (
        "send hi to Shikhar on WhatsApp",
        "use your ghost hands to message Mom on whatsapp",
        "reply to Rahul on WhatsApp saying I am late",
    ):
        assert orch._is_whatsapp_send_intent(send_prompt) is True
        pre = await orch._try_deterministic_tier1(send_prompt, [], "")
        assert pre is not None
        reply, src = pre
        assert src == "local"
        assert "locked" in reply.lower() or "read-only" in reply.lower()

    # WhatsApp read intents MUST NOT be flagged as sends
    assert orch._is_whatsapp_send_intent("read old messages from WhatsApp") is False
    assert orch._is_whatsapp_send_intent("open whatsapp") is False
    get_settings.cache_clear()
