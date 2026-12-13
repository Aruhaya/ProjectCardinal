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

from backend.auth import verify_websocket_request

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
# Maps client_id → WebSocket and remote session flag.
_clients: Dict[str, WebSocket] = {}
_remote_clients: Dict[str, bool] = {}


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
    authorized, is_remote = verify_websocket_request(ws)
    if not authorized:
        await ws.close(code=4401)
        return

    await ws.accept()
    client_id = uuid.uuid4().hex[:12]
    _clients[client_id] = ws
    _remote_clients[client_id] = is_remote
    logger.info("WS client connected: %s (remote=%s, total=%d)", client_id, is_remote, len(_clients))

    # Send initial state (keep connect handshake minimal so ping/pong ordering stays strict)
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

                raw_sid = msg.get("session_id", "default")
                session_id = (
                    getattr(orchestrator, "active_session_id", "default")
                    if raw_sid == "default" and orchestrator
                    else raw_sid
                )
                input_mode = str(msg.get("input_mode") or "text").strip().lower()

                # Process in background so we don't block the receive loop
                asyncio.create_task(
                    _handle_user_text(
                        orchestrator,
                        ws,
                        text,
                        session_id,
                        input_mode,
                        is_remote=_remote_clients.get(client_id, False),
                    )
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

            # ── mic toggle from UI ──────────────────
            elif msg_type in ("mic_start", "start_listening"):
                if orchestrator and hasattr(orchestrator, "audio_manager") and orchestrator.audio_manager:
                    try:
                        orchestrator.audio_manager.start_manual_listening()
                    except Exception as exc:
                        logger.exception("mic_start failed")
                        await _safe_send(ws, {"type": WS_MSG_ERROR, "message": f"Mic error: {exc}"})
                await broadcast_state("listening")

            elif msg_type in ("mic_stop", "stop_listening"):
                if orchestrator and hasattr(orchestrator, "audio_manager") and orchestrator.audio_manager:
                    try:
                        orchestrator.audio_manager.stop_manual_listening()
                    except Exception as exc:
                        logger.exception("mic_stop failed")
                        await _safe_send(ws, {"type": WS_MSG_ERROR, "message": f"Mic stop error: {exc}"})
                else:
                    await broadcast_state(STATE_IDLE)

            elif msg_type == "set_tts_muted":
                muted = bool(msg.get("muted", False))
                if orchestrator:
                    orchestrator.tts_muted = muted
                    if muted:
                        orchestrator.stop_speaking()

            elif msg_type in ("set_wake_word", "toggle_wake_word"):
                if orchestrator and hasattr(orchestrator, "audio_manager") and orchestrator.audio_manager:
                    am = orchestrator.audio_manager
                    enabled = bool(msg["enabled"]) if "enabled" in msg else (not am.wake_word_enabled)
                    am.set_wake_word_enabled(enabled)
                    await _safe_send(ws, {"type": "wake_word_status", "enabled": am.wake_word_enabled})

            elif msg_type == "live_start":
                lc = getattr(orchestrator, "live_copilot", None) if orchestrator else None
                if lc and hasattr(lc, "start"):
                    share = bool(msg.get("share_screen", True))
                    st = await lc.start(share_screen=share)
                    await broadcast(st)
                else:
                    await _safe_send(ws, {"type": WS_MSG_ERROR, "message": "Live Co-Pilot unavailable."})

            elif msg_type == "live_stop":
                lc = getattr(orchestrator, "live_copilot", None) if orchestrator else None
                if lc and hasattr(lc, "stop"):
                    st = await lc.stop()
                    await broadcast(st)

            elif msg_type == "live_toggle_screen":
                lc = getattr(orchestrator, "live_copilot", None) if orchestrator else None
                if lc and hasattr(lc, "set_share_screen"):
                    nxt = bool(msg["enabled"]) if "enabled" in msg else (not lc.share_screen)
                    lc.set_share_screen(nxt)
                    await broadcast(lc.status_payload())

            elif msg_type == "live_status":
                lc = getattr(orchestrator, "live_copilot", None) if orchestrator else None
                if lc and hasattr(lc, "status_payload"):
                    await _safe_send(ws, lc.status_payload())

            elif msg_type == "focus_guard_control":
                from tools.workspace_modes import control_focus_guard
                act = str(msg.get("action") or "status")
                dur = int(msg.get("duration_minutes", 60) or 60)
                st = await control_focus_guard(act, duration_minutes=dur)
                await broadcast({"type": "focus_guard_status", **st})

            elif msg_type == "ghost_hands_stop":
                from tools.ghost_hands import abort_active_ghost_hands
                res = abort_active_ghost_hands("ui_stop")
                await broadcast({"type": "ghost_hands_status", "hide_overlay": False, **res})

            elif msg_type == "ghost_train_stop":
                from tools.ghost_playbooks import stop_ghost_training
                res = await stop_ghost_training()
                await broadcast({"type": "ghost_training_status", "active": False, **res})

            elif msg_type == "new_chat":
                if orchestrator and hasattr(orchestrator, "rotate_new_session"):
                    res = await orchestrator.rotate_new_session("ws")
                    await _safe_send(ws, {"type": "new_chat_started", **res})

            elif msg_type == "toggle_dnd":
                from backend.proactive import ProactiveEngine
                pe = ProactiveEngine()
                cur = bool(pe.get_config().get("dnd_enabled", False))
                nxt = bool(msg["enabled"]) if "enabled" in msg else (not cur)
                cfg = pe.update_config({"dnd_enabled": nxt})
                await broadcast({"type": "proactive_config", **cfg})

            elif msg_type == "request_briefing":
                from backend.proactive import ProactiveEngine
                briefing = await asyncio.to_thread(ProactiveEngine().build_desk_briefing)
                await _safe_send(ws, {"type": "briefing_card", "briefing": briefing})

            elif msg_type == "night_owl_cancel":
                if orchestrator and getattr(orchestrator, "night_owl", None) is not None:
                    orchestrator.night_owl.cancel_countdown()
                await broadcast({"type": "night_owl_countdown", "active": False, "cancelled": True})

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
        _remote_clients.pop(client_id, None)
        logger.info("WS clients remaining: %d", len(_clients))


async def _handle_user_text(
    orchestrator,
    ws: WebSocket,
    text: str,
    session_id: str,
    input_mode: str = "text",
    is_remote: bool = False,
):
    """Route a user text message through the orchestrator and reply."""
    try:
        response = await orchestrator.process_message(
            user_text=text,
            session_id=session_id,
            ws_clients=connected_clients(),
            input_mode=input_mode,
            is_remote=is_remote,
        )
        payload = {
            "type": WS_MSG_ASSISTANT_TEXT,
            "text": response.text,
            "source": response.source,
        }
        if getattr(response, "expression", None):
            payload["expression"] = response.expression
        await _safe_send(ws, payload)
    except Exception as exc:
        logger.exception("Error processing user text")
        await _safe_send(ws, {
            "type": WS_MSG_ERROR,
            "message": f"Processing error: {exc}",
        })
    finally:
        if input_mode != "voice":
            await broadcast_state(STATE_IDLE)
