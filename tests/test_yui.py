"""Comprehensive automated tests for Project Yui."""

from __future__ import annotations

import json
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from brain.budget_tracker import BudgetTracker
from brain.router import IntentRouter
from brain.ollama_client import OllamaClient
from brain.gemini_client import GeminiClient
from memory.chat_store import ChatStore
from memory.summarizer import Summarizer
from tools.confirmation import ConfirmationGate
from tools.registry import ToolDefinition, ToolRegistry
from config.constants import TIER_AUTO, TIER_CONFIRM


def test_health_endpoint():
    with TestClient(app) as client:
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert "version" in data
        assert "uptime_s" in data


def test_api_status_endpoint():
    with TestClient(app) as client:
        resp = client.get("/api/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert "subsystems" in data
        assert "budget" in data
        assert "system" in data


def test_websocket_ping_pong():
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            # First message is initial state_change
            init_msg = ws.receive_json()
            assert init_msg["type"] == "state_change"
            assert init_msg["state"] == "idle"

            ws.send_json({"type": "ping"})
            pong = ws.receive_json()
            assert pong == {"type": "pong"}


def test_budget_tracker_thresholds(tmp_path):
    db_file = tmp_path / "budget_test.db"
    tracker = BudgetTracker(db_path=db_file)
    assert tracker.get_monthly_spend() == 0.0
    assert tracker.should_downgrade() is False
    assert tracker.should_block() is False

    # Record enough tokens to exceed 80% of 2000 INR (1600 INR)
    # gemini-3.8-flash output is ₹2.0 / 1M tokens -> 850M tokens = ₹1700
    tracker.record_usage("gemini-3.8-flash", input_tokens=0, output_tokens=850_000_000)
    assert tracker.get_monthly_spend() >= 1600.0
    assert tracker.should_downgrade() is True
    assert tracker.should_block() is False


@pytest.mark.asyncio
async def test_intent_router_local_vs_cloud(tmp_path):
    tracker = BudgetTracker(db_path=tmp_path / "router_budget.db")
    ollama = OllamaClient(base_url="http://localhost:11434", model="qwen3.5:4b")
    gemini = GeminiClient(api_key="", model="gemini-3.8-flash")
    router = IntentRouter(ollama=ollama, gemini=gemini, budget=tracker)

    casual = await router.route("hey yui, how's it going?", {})
    assert casual.target.value == "local"

    complex_req = await router.route(
        "take a screenshot and analyze the error in my code", {"has_vision": True}
    )
    assert complex_req.target.value == "local"  # no valid API key -> local fallback
    assert ollama.num_ctx == 8192


@pytest.mark.asyncio
async def test_ollama_strips_tools_when_unsupported(tmp_path):
    from unittest.mock import AsyncMock
    from brain.ollama_client import load_model_capabilities

    caps_file = tmp_path / "caps.json"
    caps_file.write_text(
        json.dumps({"models": [{"name": "no-tools-model", "supports_tools": False, "generation_ok": True}]}),
        encoding="utf-8",
    )
    loaded = load_model_capabilities(caps_file)
    assert loaded["no-tools-model"]["supports_tools"] is False

    client = OllamaClient(model="no-tools-model")
    client._client = AsyncMock()
    client._client.chat = AsyncMock(return_value={"message": {"content": "hi"}})
    # Patch supports_tools to False explicitly
    client.supports_tools = lambda m=None: False

    reply = await client.chat([{"role": "user", "content": "hi"}], tools=[{"type": "function"}])
    assert reply == "hi"
    call_kwargs = client._client.chat.call_args.kwargs
    assert "tools" not in call_kwargs
    assert call_kwargs["options"]["num_ctx"] == 8192


@pytest.mark.asyncio
async def test_tool_registry_and_confirmation_gate():
    registry = ToolRegistry()

    def echo_auto(msg: str) -> str:
        return f"auto:{msg}"

    def dangerous_action(target: str) -> str:
        return f"deleted:{target}"

    registry.register(
        ToolDefinition(
            name="echo_auto",
            description="Auto echo",
            parameters={"type": "object", "properties": {"msg": {"type": "string"}}, "required": ["msg"]},
            tier=TIER_AUTO,
            handler=echo_auto,
            category="test",
        )
    )
    registry.register(
        ToolDefinition(
            name="dangerous_action",
            description="Dangerous",
            parameters={"type": "object", "properties": {"target": {"type": "string"}}, "required": ["target"]},
            tier=TIER_CONFIRM,
            handler=dangerous_action,
            category="test",
        )
    )

    res1 = await registry.execute("echo_auto", {"msg": "hi"})
    assert res1.success is True
    assert res1.data == "auto:hi"

    # Tier 2 without confirmation must block
    res2 = await registry.execute("dangerous_action", {"target": "foo"}, confirmed=False)
    assert res2.needs_confirmation is True

    # ConfirmationGate flow
    gate = ConfirmationGate()
    async def _async_dangerous(target: str) -> str:
        return dangerous_action(target)

    req_id = gate.create_request("dangerous_action", {"target": "foo"}, "Delete foo", handler=_async_dangerous)
    assert len(gate.get_pending()) == 1
    res3 = await gate.confirm(req_id)
    assert res3.success is True
    assert res3.data == "deleted:foo"
    assert len(gate.get_pending()) == 0


def test_chat_store_and_summarizer(tmp_path):
    store = ChatStore(db_path=tmp_path / "chat_test.db")
    store.save_message("s1", "user", "My name is Arghya and I work on Project Yui.")
    msgs = store.get_session_messages("s1")
    assert len(msgs) == 1

    summarizer = Summarizer()
    facts = summarizer.extract_facts(msgs)
    assert len(facts) >= 1
