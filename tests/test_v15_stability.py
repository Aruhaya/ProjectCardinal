"""Phase 5 (V1.5): Crash logging, zero-freeze IDLE recovery, strict hybrid routing, and temp diary E2E."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from backend.orchestrator import Orchestrator
from brain.budget_tracker import BudgetTracker
from brain.gemini_client import GeminiClient
from brain.ollama_client import OllamaClient
from brain.router import IntentRouter, RouteTarget
from config.logging_setup import CRASH_LOG_PATH, setup_logging
from config.settings import get_settings
from tools.registry import ToolRegistry
from tools.tier1_tools import append_diary, edit_diary, read_diary, register_tier1_tools


class _MockWS:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, data: dict) -> None:
        self.sent.append(data)


@pytest.mark.asyncio
async def test_forced_exception_logs_crash_and_resets_idle(tmp_path):
    setup_logging()
    orch = Orchestrator()
    # Minimal subsystems
    from tools.registry import ToolRegistry
    orch.tool_registry = ToolRegistry()
    orch.intent_router = AsyncMock()
    orch.intent_router.get_response = AsyncMock(side_effect=RuntimeError("Simulated 503 cloud crash"))
    orch.ollama_client = AsyncMock()
    orch.ollama_client.get_banter_model = lambda: "nonexistent-test-model"
    orch.ollama_client.generate = AsyncMock(return_value=None)

    ws = _MockWS()
    resp = await orch.process_message("hello", session_id="test_crash_recovery", ws_clients=[ws])

    assert orch.last_error is not None
    assert "Simulated 503 cloud crash" in orch.last_error
    assert any(m.get("type") == "error" for m in ws.sent), f"Expected WS error event, got {ws.sent}"
    state_events = [m.get("state") for m in ws.sent if m.get("type") == "state_change"]
    assert state_events[0] == "thinking"
    assert state_events[-1] == "idle", f"Orb did not reset to IDLE: {state_events}"
    assert CRASH_LOG_PATH.exists()
    assert "Simulated 503 cloud crash" in CRASH_LOG_PATH.read_text(encoding="utf-8", errors="replace")
    assert resp.text


@pytest.mark.asyncio
async def test_strict_hybrid_routing_casual_stays_local(tmp_path):
    tracker = BudgetTracker(db_path=tmp_path / "b.db")
    ollama = OllamaClient()
    gemini = GeminiClient(api_key="AIzaFakeKeyForRoutingUnitTest12345")
    router = IntentRouter(ollama=ollama, gemini=gemini, budget=tracker)

    # Casual banter & venting MUST stay local even with a Gemini key
    for msg in ("hey yui", "why are you being dumb today?", "ugh I'm procrastinating again"):
        d = await router.route(msg, {})
        assert d.target == RouteTarget.LOCAL
        assert "abliterated" in d.model.lower()

    # Tool / vision / heavy coding routes to cloud when key is present
    d_tool = await router.route("read my diary", {"tools": True})
    assert d_tool.target == RouteTarget.CLOUD

    d_vision = await router.route("check this screenshot", {"has_vision": True})
    assert d_vision.target == RouteTarget.CLOUD


@pytest.mark.asyncio
async def test_temp_diary_tools_end_to_end(tmp_path):
    settings = get_settings()
    orig_diary = settings.yui_diary_path
    temp_diary = tmp_path / "temp_yuidiary.txt"
    temp_diary.write_text("", encoding="utf-8")
    settings.yui_diary_path = str(temp_diary)

    try:
        reg = ToolRegistry()
        register_tier1_tools(reg)

        r_empty = await reg.execute("read_diary", {})
        assert r_empty.success and "empty" in str(r_empty.data).lower()

        r_app = await reg.execute("append_diary", {"entry": "V1.5 diary test entry", "topic": "TEST"})
        assert r_app.success

        r_read = await reg.execute("read_diary", {})
        assert "V1.5 diary test entry" in str(r_read.data)

        r_edit = await reg.execute(
            "edit_diary",
            {"old_text": "V1.5 diary test entry", "new_text": "V1.5 diary edited entry"},
        )
        assert r_edit.success
        assert "V1.5 diary edited entry" in temp_diary.read_text(encoding="utf-8")
    finally:
        settings.yui_diary_path = orig_diary
