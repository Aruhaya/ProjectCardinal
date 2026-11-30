"""
REST API routes — JSON-based access for remote / phone clients (Phase 2).

All mutating endpoints are gated behind the optional X-Yui-Token header.
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from config.settings import get_settings
from config.constants import APP_VERSION

router = APIRouter(prefix="/api", tags=["api"])
logger = logging.getLogger("yui.backend.api")


# ── Auth middleware ──────────────────────────────────────

def _verify_token(request: Request) -> None:
    """Validate X-Yui-Token header when a token is configured.

    If ``yui_api_token`` in settings is empty the check is skipped so the
    server works out-of-the-box without requiring a token.
    """
    settings = get_settings()
    expected = getattr(settings, "yui_api_token", "")
    if not expected:
        return  # Auth disabled

    token = request.headers.get("X-Yui-Token", "")
    if token != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing API token")


# ── Request / Response schemas ──────────────────────────

class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"


class ChatResponse(BaseModel):
    response: str
    source: str  # "ollama" | "gemini"


# ── Endpoints ───────────────────────────────────────────

@router.post("/chat", response_model=ChatResponse, dependencies=[Depends(_verify_token)])
async def chat(body: ChatRequest, request: Request):
    """Send a message and receive a text response."""
    orchestrator = request.app.state.orchestrator
    result = await orchestrator.process_message(
        user_text=body.message,
        session_id=body.session_id,
        ws_clients=[],  # no WebSocket broadcast for REST calls
    )
    return ChatResponse(response=result.text, source=result.source)


@router.get("/status", dependencies=[Depends(_verify_token)])
async def status(request: Request):
    """System status + budget info."""
    orchestrator = request.app.state.orchestrator

    budget_info: dict = {}
    if orchestrator.budget_tracker:
        budget_info = orchestrator.budget_tracker.get_budget_status()

    system_info: dict = {}
    try:
        import psutil
        mem = psutil.virtual_memory()
        batt = psutil.sensors_battery()
        system_info = {
            "cpu_percent": psutil.cpu_percent(interval=None),
            "ram_percent": mem.percent,
            "ram_used_gb": round(mem.used / (1024 ** 3), 2),
            "ram_total_gb": round(mem.total / (1024 ** 3), 2),
            "battery_percent": round(batt.percent, 1) if batt else None,
            "battery_charging": bool(batt.power_plugged) if batt else False,
        }
    except Exception:
        pass

    return {
        "status": "ok",
        "version": APP_VERSION,
        "subsystems": orchestrator.subsystem_status(),
        "budget": budget_info,
        "system": system_info,
    }


@router.get("/memory/facts", dependencies=[Depends(_verify_token)])
async def memory_facts(request: Request):
    """Return known user facts extracted from conversations."""
    orchestrator = request.app.state.orchestrator
    if orchestrator.chat_store is not None:
        facts = orchestrator.chat_store.get_all_facts()
        return {"facts": facts}
    if orchestrator.memory_retriever is not None:
        facts = orchestrator.memory_retriever.get_user_facts()
        return {"facts": facts}
    raise HTTPException(status_code=503, detail="Memory subsystem not available")


@router.post("/memory/ingest", dependencies=[Depends(_verify_token)])
async def memory_ingest(request: Request):
    """Trigger manual memory ingestion (future)."""
    return {"status": "queued", "message": "Ingestion not yet implemented"}
