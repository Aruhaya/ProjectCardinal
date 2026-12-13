"""Phase 5: Live uvicorn E2E smoke test (REST + WebSocket + mocked tool confirmation)."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import time

import httpx
import pytest
import websockets
import json

from config.settings import PROJECT_ROOT


@pytest.mark.asyncio
async def test_live_server_e2e_smoke():
    port = 8399
    base_http = f"http://127.0.0.1:{port}"
    base_ws = f"ws://127.0.0.1:{port}/ws"

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "backend.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=str(PROJECT_ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    try:
        # Wait for /health to become ready
        ready = False
        async with httpx.AsyncClient(timeout=3.0) as client:
            for _ in range(40):
                try:
                    r = await client.get(f"{base_http}/health")
                    if r.status_code == 200:
                        ready = True
                        break
                except Exception:
                    pass
                await asyncio.sleep(0.25)

            assert ready, "Uvicorn server did not become healthy in time"

            ui_resp = await client.get(f"{base_http}/")
            assert ui_resp.status_code == 200
            assert "<html" in ui_resp.text.lower()
            assert '<div id="root"></div>' in ui_resp.text.lower()

            status_resp = await client.get(f"{base_http}/api/status")
            assert status_resp.status_code == 200
            status_data = status_resp.json()
            assert status_data["status"] == "ok"
            assert "routing_mode" in status_data
            assert "budget" in status_data

        # Connect WebSocket and verify ping + user_text state cycle + tool_confirm
        async with websockets.connect(base_ws, open_timeout=5, ping_timeout=None) as ws:
            init = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
            assert init["type"] == "state_change"
            assert init["state"] == "idle"

            await ws.send(json.dumps({"type": "ping"}))
            pong = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
            assert pong == {"type": "pong"}

            # Send a short casual user_text (isolated session_id so default chat stays clean)
            await ws.send(json.dumps({"type": "user_text", "text": "hey yui", "session_id": "test_e2e"}))
            observed_types = []
            observed_states = []
            got_reply = False
            deadline = time.monotonic() + 90.0
            while time.monotonic() < deadline and not got_reply:
                raw = await asyncio.wait_for(ws.recv(), timeout=90.0)
                msg = json.loads(raw)
                observed_types.append(msg.get("type"))
                if msg.get("type") == "state_change":
                    observed_states.append(msg.get("state"))
                if msg.get("type") == "assistant_text":
                    got_reply = True
                    reply_text = msg.get("text", "")
                    assert len(reply_text) > 0
                    assert "Cloud unavailable" not in reply_text
                    assert "having trouble processing" not in reply_text

            assert got_reply, f"Did not receive assistant_text; saw {observed_types}"
            assert "thinking" in observed_states

            # Verify mocked tool_confirm with unknown/expired id does not crash server
            await ws.send(
                json.dumps({"type": "tool_confirm", "request_id": "nonexistent", "approved": False})
            )
            await ws.send(json.dumps({"type": "ping"}))
            pong2 = None
            for _ in range(5):
                candidate = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                if candidate.get("type") == "pong":
                    pong2 = candidate
                    break
            assert pong2 == {"type": "pong"}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
