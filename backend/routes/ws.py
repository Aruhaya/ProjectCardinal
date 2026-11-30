"""
WebSocket endpoint — single /ws route handles ALL real-time client
communication (text, audio, state, tool confirmations).
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Dict, Set

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from config.constants import (
    WS_MSG_USER_TEXT,
    WS_MSG_ASSISTANT_TEXT,
    WS_MSG_AUDIO_CHUNK,
    WS_MSG_STATE_CHANGE,
    WS_MSG_TOOL_REQUEST,
    WS_MSG_TOOL_CONFIRM,
    WS_MSG_TOOL_RESULT,
    WS_MSG_ERROR,
    STATE_IDLE,
)

router = APIRouter(tags=["websocket"])
logger = logging.getLogger("yui.backend.ws")

# ── Connected clients ───────────────────────────────────
# Maps client_id → WebSocket.  Used for broadcasting.
_clients: Dict[str, WebSocket] = {}


# ── Helpers ─────────────────────────────────────────────

async def _safe_send(ws: WebSocket, data: dict) -> bool:
    """Send JSON to a WebSocket, returning False on failure."""
    try:
        if ws.application_state == WebSocketState.CONNECTED:
            await ws.send_json(data)
            return True
    except Exception as exc:
        logger.debug("send failed: %s", exc)
    return False


async def broadcast(data: dict, *, exclude: str | None = None) -> None:
    """Send *data* to every connected client (optionally skipping one)."""
    dead: list[str] = []
    for cid, ws in _clients.items():
        if cid == exclude:
            continue
        if not await _safe_send(ws, data):
            dead.append(cid)
    for cid in dead:
        _clients.pop(cid, None)


async def broadcast_state(state: str) -> None:
    """Convenience: broadcast a state-change message."""
    await broadcast({"type": WS_MSG_STATE_CHANGE, "state": state})


def connected_clients() -> list[WebSocket]:
    """Return a snapshot of live WebSocket connections (for orchestrator)."""
    return list(_clients.values())


# ── WebSocket route ─────────────────────────────────────

@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    client_id = uuid.uuid4().hex[:12]
    _clients[client_id] = ws
    logger.info("WS client connected: %s  (total=%d)", client_id, len(_clients))

    # Send initial state
    await _safe_send(ws, {"type": WS_MSG_STATE_CHANGE, "state": STATE_IDLE})

    # Grab the orchestrator from app state
    orchestrator = ws.app.state.orchestrator

    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await _safe_send(ws, {"type": WS_MSG_ERROR, "message": "Invalid JSON"})
                continue

            msg_type = msg.get("type")

            # ── ping / pong ─────────────────────────
            if msg_type == "ping":
                await _safe_send(ws, {"type": "pong"})

            # ── user text ───────────────────────────
            elif msg_type == WS_MSG_USER_TEXT:
                text = msg.get("text", "").strip()
                if not text:
                    await _safe_send(ws, {"type": WS_MSG_ERROR, "message": "Empty text"})
                    continue

                session_id = msg.get("session_id", "default")

                # Process in background so we don't block the receive loop
                asyncio.create_task(
                    _handle_user_text(orchestrator, ws, text, session_id)
                )

            # ── audio chunk (future) ────────────────
            elif msg_type == WS_MSG_AUDIO_CHUNK:
                # Placeholder for direct audio streaming from web client
                logger.debug("Received audio chunk from %s (not yet implemented)", client_id)

            # ── tool confirm / deny ─────────────────
            elif msg_type == WS_MSG_TOOL_CONFIRM:
                request_id = msg.get("request_id")
                approved = msg.get("approved", False)
                if request_id and orchestrator:
                    await orchestrator.handle_tool_confirmation(request_id, approved)

            else:
                await _safe_send(ws, {
                    "type": WS_MSG_ERROR,
                    "message": f"Unknown message type: {msg_type}",
                })

    except WebSocketDisconnect:
        logger.info("WS client disconnected: %s", client_id)
    except Exception:
        logger.exception("WS error for client %s", client_id)
    finally:
        _clients.pop(client_id, None)
        logger.info("WS clients remaining: %d", len(_clients))


async def _handle_user_text(orchestrator, ws: WebSocket, text: str, session_id: str):
    """Route a user text message through the orchestrator and reply."""
    try:
        response = await orchestrator.process_message(
            user_text=text,
            session_id=session_id,
            ws_clients=connected_clients(),
        )
        await _safe_send(ws, {
            "type": WS_MSG_ASSISTANT_TEXT,
            "text": response.text,
            "source": response.source,
        })
    except Exception as exc:
        logger.exception("Error processing user text")
        await _safe_send(ws, {
            "type": WS_MSG_ERROR,
            "message": f"Processing error: {exc}",
        })
