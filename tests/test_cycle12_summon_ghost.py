"""Cycle 12 tests: In-Place Highlight & Summon + Ghost Hands Visual Desktop Agent."""

from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from backend.routes.api import router as api_router
from config.constants import TIER_CONFIRM
from tools import ghost_hands, summon_tools
from tools.registry import ToolRegistry


def test_capture_highlighted_text_shift_keyup_before_ctrl_c_and_replace(monkeypatch):
    clipboard_state = {"text": "original user clipboard"}
    sent_keys: list[tuple[int, bool]] = []
    focus_calls: list[int] = []

    def fake_get_clip():
        return clipboard_state["text"]

    def fake_empty_clip():
        clipboard_state["text"] = ""

    def fake_set_clip(val):
        clipboard_state["text"] = val

    def fake_send_vk(vk: int, key_up: bool = False):
        sent_keys.append((vk, key_up))
        # Simulate OS copying highlighted text when Ctrl+C keydown happens
        if vk == summon_tools.VK_C and not key_up:
            clipboard_state["text"] = "def buggy(): return 1/0"
        # Simulate paste capturing text being pasted into source app
        if vk == summon_tools.VK_V and not key_up:
            fake_pasted.append(clipboard_state["text"])

    fake_pasted: list[str] = []
    fake_win32gui = SimpleNamespace(
        GetForegroundWindow=lambda: 98765,
        GetWindowText=lambda hwnd: "Visual Studio Code" if hwnd == 98765 else "",
        SetForegroundWindow=lambda hwnd: focus_calls.append(hwnd),
    )

    monkeypatch.setattr(summon_tools, "_get_clipboard_text", fake_get_clip)
    monkeypatch.setattr(summon_tools, "_empty_clipboard", fake_empty_clip)
    monkeypatch.setattr(summon_tools, "_set_clipboard_text", fake_set_clip)
    monkeypatch.setattr(summon_tools, "_send_vk", fake_send_vk)
    monkeypatch.setattr(summon_tools.time, "sleep", lambda _s: None)
    monkeypatch.setitem(__import__("sys").modules, "win32gui", fake_win32gui)

    captured = summon_tools.capture_highlighted_text()
    assert captured["text"] == "def buggy(): return 1/0"
    assert captured["source_hwnd"] == 98765
    assert captured["source_title"] == "Visual Studio Code"
    # Prior clipboard MUST be restored cleanly
    assert clipboard_state["text"] == "original user clipboard"

    # Explicit KEYUP for Shift/LShift/RShift/Space MUST precede Ctrl+C (VK_C)
    ctrl_c_idx = next(i for i, (vk, up) in enumerate(sent_keys) if vk == summon_tools.VK_C and not up)
    prefix = sent_keys[:ctrl_c_idx]
    for required_vk in (
        summon_tools.VK_SHIFT,
        summon_tools.VK_LSHIFT,
        summon_tools.VK_RSHIFT,
        summon_tools.VK_SPACE,
    ):
        assert (required_vk, True) in prefix

    # Test replace_in_source_window
    sent_keys.clear()
    rep_res = summon_tools.replace_in_source_window(98765, "def fixed(): return 0")
    assert rep_res["status"] == "ok"
    assert rep_res["source_hwnd"] == 98765
    assert focus_calls == [98765]
    assert fake_pasted == ["def fixed(): return 0"]
    assert clipboard_state["text"] == "original user clipboard"


@pytest.mark.asyncio
async def test_summon_run_actions_silent_and_no_namedrop(monkeypatch):
    fake_ollama = MagicMock()
    fake_ollama.chat = AsyncMock(return_value=SimpleNamespace(text="Clean explanation without any name."))
    fake_audio = MagicMock()
    fake_audio.speak = AsyncMock()

    fake_orch = SimpleNamespace(ollama_client=fake_ollama, audio_manager=fake_audio)
    monkeypatch.setattr(
        "tools.summon_tools.get_settings",
        lambda: SimpleNamespace(
            gemini_api_key="",
            gemini_lite_model="gemini-3.5-flash-lite",
            ollama_banter_model="richardyoung/llama-3.1-8b-instruct-abliterated:latest",
            ollama_base_url="http://127.0.0.1:11434",
            ollama_num_ctx=8192,
        ),
    )

    test_app = FastAPI()
    test_app.include_router(api_router)
    test_app.state.orchestrator = fake_orch
    client = TestClient(test_app)

    for action, extra, expected_replace in (
        ("explain", {}, False),
        ("fix", {}, True),
        ("summarize", {}, False),
        ("ask", {"custom_prompt": "Why does this fail?"}, False),
    ):
        resp = client.post(
            "/api/summon/run",
            json={
                "action": action,
                "text": "x = 1 / 0",
                "source_title": "main.py",
                **extra,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["can_replace"] is expected_replace
        assert "arghya" not in data["result"].lower()
        assert len(data["result"]) > 0

    # Strictly silent: Summon API never triggers automatic TTS
    fake_audio.speak.assert_not_called()


def test_ghost_hands_tool_tier_confirm_and_grid_scaling():
    reg = ToolRegistry()
    ghost_hands.register_ghost_hands_tools(reg)
    tool = reg.get_by_name("run_ghost_hands")
    assert tool is not None
    # Phase 5 hands-free policy: run_ghost_hands auto-runs with Esc kill-switch + safety blocklists
    assert reg.requires_confirmation("run_ghost_hands", {"goal": "click search"}) is False

    img = Image.new("RGB", (2560, 1600), color=(24, 28, 42))
    jpeg_bytes, composited = ghost_hands.annotate_screenshot_with_grid(img)
    assert isinstance(jpeg_bytes, bytes) and len(jpeg_bytes) > 1000
    assert jpeg_bytes[:2] == b"\xff\xd8"  # Valid JPEG header
    assert composited.width <= 1440

    # Mapped normalized (0..1000) -> exact physical monitor pixels across scaled / offset displays
    px0, py0 = ghost_hands.map_norm_to_physical(0, 0, monitor_bounds=(0, 0, 2560, 1600))
    assert (px0, py0) == (0, 0)
    px_mid, py_mid = ghost_hands.map_norm_to_physical(500, 500, monitor_bounds=(100, 50, 2001, 1001))
    assert (px_mid, py_mid) == (1100, 550)
    px_clamped, py_clamped = ghost_hands.map_norm_to_physical(1500, -40, monitor_bounds=(0, 0, 1920, 1080))
    assert (px_clamped, py_clamped) == (1919, 0)


@pytest.mark.asyncio
async def test_ghost_hands_safety_guardrails_and_esc_abort_mid_flight(monkeypatch):
    # Hardcoded safety blocklist validation
    for bad_label in ("Send", "Pay Now", "Buy", "Checkout", "Delete File", "Submit Form", "Remove"):
        ok, reason = ghost_hands.validate_ghost_action("click", {"x_norm": 100, "y_norm": 200}, target_label=bad_label)
        assert ok is False, f"Expected {bad_label} click to be blocked"
        assert "Blocked" in reason

    ok_wa, _ = ghost_hands.validate_ghost_action(
        "type_text", {"text": "hi"}, target_label="compose", active_window_title="WhatsApp"
    )
    assert ok_wa is False

    ok_pw, _ = ghost_hands.validate_ghost_action(
        "type_text", {"text": "secret"}, target_label="Password input"
    )
    assert ok_pw is False

    ok_altf4, _ = ghost_hands.validate_ghost_action("press_hotkey", {"keys": ["alt", "f4"]})
    assert ok_altf4 is False

    ok_safe, _ = ghost_hands.validate_ghost_action(
        "click", {"x_norm": 420, "y_norm": 310}, target_label="Search box"
    )
    assert ok_safe is True

    # Mocked multi-step run interrupted immediately by abort_event (Esc kill-switch) after Step 1
    statuses: list[dict] = []
    executed: list[str] = []

    async def fake_broadcast(payload: dict) -> None:
        statuses.append(payload)

    agent = ghost_hands.GhostHandsAgent(broadcast_cb=fake_broadcast, enable_keyboard_listener=False)

    step_calls = {"n": 0}

    async def fake_plan(**_kwargs):
        step_calls["n"] += 1
        return {
            "thought": "Focus search bar",
            "action": "click",
            "args": {"x_norm": 300, "y_norm": 200},
            "target_label": f"Step target {step_calls['n']}",
        }

    def fake_exec(action, args, bounds):
        executed.append(action)
        # Simulate hardware Esc kill-switch firing immediately right after Step 1 executes
        agent.trigger_abort("esc_key")
        return "clicked"

    monkeypatch.setattr(ghost_hands, "capture_grid_screen", lambda: (b"\xff\xd8mock", (0, 0, 1920, 1080), "Test App"))
    monkeypatch.setattr(agent, "_plan_next_step", fake_plan)
    monkeypatch.setattr(agent, "_execute_primitive", fake_exec)

    res = await agent.run("Test multi-step click", max_steps=5)
    assert res["status"] == "aborted"
    assert len(executed) == 1  # Step 2..5 NEVER ran after Esc abort
    assert statuses[-1]["active"] is False
    assert statuses[-1]["aborted"] is True
