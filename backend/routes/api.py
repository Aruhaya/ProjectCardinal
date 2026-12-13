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
    """Allow localhost frictionlessly while enforcing Bearer/X-Yui-Token on remote clients."""
    from backend.auth import verify_http_request, is_local_request, get_effective_api_token

    if not is_local_request(request):
        verify_http_request(request)
        return

    request.state.is_remote = False
    expected = get_effective_api_token()
    # Preserve optional explicit X-Yui-Token test behavior only if explicitly configured via settings.yui_api_token
    if getattr(get_settings(), "yui_api_token", ""):
        token = request.headers.get("X-Yui-Token", "")
        if token and expected and token != expected:
            raise HTTPException(status_code=401, detail="Invalid or missing API token")


# ── Request / Response schemas ──────────────────────────

class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"


class InputDeviceRequest(BaseModel):
    device_index: Optional[int] = None


class WakeWordToggleRequest(BaseModel):
    enabled: bool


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
        is_remote=bool(getattr(request.state, "is_remote", False)),
    )
    return ChatResponse(response=result.text, source=result.source)


@router.post("/chat/new", dependencies=[Depends(_verify_token)])
async def chat_new(request: Request):
    """Rotate to a fresh chat session, summarizing the prior one asynchronously."""
    orchestrator = request.app.state.orchestrator
    if not hasattr(orchestrator, "rotate_new_session"):
        raise HTTPException(status_code=503, detail="Session rotation unavailable")
    res = await orchestrator.rotate_new_session("api")
    return {"status": "ok", **res}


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

    routing_mode = "Local Banter"
    gemini_key_loaded = False
    gemini_live_ok = None
    gemini_model = get_settings().gemini_primary_model
    local_banter_model = get_settings().ollama_banter_model
    local_tool_model = None

    if orchestrator.gemini_client and hasattr(orchestrator.gemini_client, "api_key"):
        key = (orchestrator.gemini_client.api_key or "").strip()
        gemini_key_loaded = bool(key and not key.startswith("your-") and orchestrator.gemini_client._client is not None)
        gemini_live_ok = getattr(orchestrator.gemini_client, "last_ok", None)
        gemini_model = getattr(orchestrator.gemini_client, "model", gemini_model)

    if orchestrator.ollama_client and hasattr(orchestrator.ollama_client, "get_banter_model"):
        local_banter_model = orchestrator.ollama_client.get_banter_model()
        local_tool_model = orchestrator.ollama_client.get_verified_tool_model()

    if orchestrator.intent_router and orchestrator.intent_router._is_gemini_ready():
        routing_mode = "Hybrid (Local + Cloud)"

    last_error = getattr(orchestrator, "last_error", None) or (
        getattr(orchestrator.gemini_client, "last_error", None) if orchestrator.gemini_client else None
    )

    from tools.workspace_modes import get_focus_guard
    from backend.proactive import ProactiveEngine
    lc = getattr(orchestrator, "live_copilot", None)
    live_info = lc.status_payload() if lc and hasattr(lc, "status_payload") else {"active": False, "share_screen": False}
    proactive_cfg = ProactiveEngine().get_config()

    return {
        "status": "ok",
        "version": APP_VERSION,
        "focus_guard": get_focus_guard().status(),
        "live_copilot": live_info,
        "dnd_enabled": bool(proactive_cfg.get("dnd_enabled", False)),
        "remote_enabled": bool(get_settings().yui_remote_enabled),
        "routing_mode": routing_mode,
        "gemini_key_loaded": gemini_key_loaded,
        "gemini_live_ok": gemini_live_ok,
        "gemini_model": gemini_model,
        "local_banter_model": local_banter_model,
        "local_tool_model": local_tool_model,
        "last_error": last_error,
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


class VoiceUpdateRequest(BaseModel):
    voice: Optional[str] = None
    speed: Optional[float] = None
    preview: bool = False


@router.get("/voices", dependencies=[Depends(_verify_token)])
async def list_voices():
    """Return all Kokoro voices and current voice/speed preferences."""
    from audio.tts import get_available_voices, get_voice_prefs
    prefs = get_voice_prefs()
    return {
        "voices": get_available_voices(),
        "voice": prefs["voice"],
        "speed": prefs["speed"],
    }


@router.post("/voice", dependencies=[Depends(_verify_token)])
async def update_voice(body: VoiceUpdateRequest, request: Request):
    """Update active Kokoro voice/speed live and optionally speak a preview."""
    from audio.tts import set_voice_prefs
    try:
        updated = set_voice_prefs(voice=body.voice, speed=body.speed)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if body.preview:
        orchestrator = request.app.state.orchestrator
        am = getattr(orchestrator, "audio_manager", None)
        if am and hasattr(am, "speak"):
            import asyncio
            asyncio.create_task(am.speak("Voice check. How do I sound now?"))

    return {"status": "ok", **updated}


@router.post("/voice/toggle", dependencies=[Depends(_verify_token)])
async def voice_toggle(request: Request):
    """Toggle AudioManager listening/idle state from the system tray."""
    orchestrator = request.app.state.orchestrator
    am = getattr(orchestrator, "audio_manager", None)
    if am is None or not hasattr(am, "state"):
        return {"status": "unavailable", "state": "idle"}
    next_state = "idle" if am.state == "listening" else "listening"
    try:
        am._set_state(next_state)
    except Exception:
        pass
    from backend.routes.ws import broadcast_state
    await broadcast_state(next_state)
    return {"status": "ok", "state": next_state}


@router.get("/audio/devices", dependencies=[Depends(_verify_token)])
async def get_audio_devices(request: Request):
    """List Windows input microphones, active mic index, and wake-word status."""
    from audio.audio_manager import list_input_devices, select_best_input_device
    devices = list_input_devices()
    orchestrator = getattr(request.app.state, "orchestrator", None)
    am = getattr(orchestrator, "audio_manager", None) if orchestrator else None

    if am and hasattr(am, "active_input_device"):
        active = am.active_input_device
        active_index = active.get("index")
        active_name = active.get("name", "default")
        wake_enabled = bool(getattr(am, "wake_word_enabled", True))
        last_wake_heard = getattr(getattr(am, "_wake_word", None), "last_wake_heard", "")
    else:
        active_index, active_name, _ = select_best_input_device()
        wake_enabled = True
        last_wake_heard = ""

    return {
        "devices": devices,
        "active_index": active_index,
        "active_name": active_name,
        "wake_word_enabled": wake_enabled,
        "last_wake_heard": last_wake_heard,
    }


@router.post("/audio/input_device", dependencies=[Depends(_verify_token)])
async def set_audio_input_device(body: InputDeviceRequest, request: Request):
    """Switch active microphone live and persist selection to data/user_prefs.json."""
    orchestrator = getattr(request.app.state, "orchestrator", None)
    am = getattr(orchestrator, "audio_manager", None) if orchestrator else None
    if am and hasattr(am, "set_input_device"):
        try:
            active = am.set_input_device(body.device_index)
            return {"status": "ok", **active}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    from audio.audio_manager import select_best_input_device, _PREFS_PATH
    import json
    idx, name, rate = select_best_input_device(preferred_index=body.device_index)
    _PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(_PREFS_PATH.read_text(encoding="utf-8")) if _PREFS_PATH.exists() else {}
    data["input_device_index"] = idx
    _PREFS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"status": "ok", "index": idx, "name": name, "samplerate": rate}


@router.post("/audio/wake_word", dependencies=[Depends(_verify_token)])
async def set_audio_wake_word(body: WakeWordToggleRequest, request: Request):
    """Toggle flexible 'Yui' wake-word listening on/off live and persist."""
    orchestrator = getattr(request.app.state, "orchestrator", None)
    am = getattr(orchestrator, "audio_manager", None) if orchestrator else None
    if am and hasattr(am, "set_wake_word_enabled"):
        am.set_wake_word_enabled(body.enabled)
        return {"status": "ok", "wake_word_enabled": am.wake_word_enabled}

    from audio.audio_manager import _PREFS_PATH
    import json
    _PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(_PREFS_PATH.read_text(encoding="utf-8")) if _PREFS_PATH.exists() else {}
    data["wake_word_enabled"] = body.enabled
    _PREFS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"status": "ok", "wake_word_enabled": body.enabled}


@router.post("/audio/test_mic", dependencies=[Depends(_verify_token)])
async def test_audio_mic(request: Request):
    """Capture 2 seconds from the active mic and return live peak amplitude."""
    orchestrator = getattr(request.app.state, "orchestrator", None)
    am = getattr(orchestrator, "audio_manager", None) if orchestrator else None
    if am and hasattr(am, "test_mic"):
        return await am.test_mic(seconds=2.0)
    return {"ok": False, "peak": 0.0, "error": "AudioManager unavailable"}


# ── Routine Studio CRUD & Compiler Endpoints ────────────

class RoutineCompileRequest(BaseModel):
    id: Optional[str] = None
    title: str
    triggers: list[str] | str = []
    prompt: str
    focus_guard_enabled: Optional[bool] = None
    duration_minutes: int = 60
    blocked_keywords: Optional[list[str]] = None
    allowed_keywords: Optional[list[str]] = None
    include_in_checkin: bool = True
    save: bool = False


class RoutineSaveRequest(BaseModel):
    id: Optional[str] = None
    title: str
    triggers: list[str] | str = []
    description: str = ""
    include_in_checkin: bool = False
    focus_guard: dict = {}
    steps: list[dict] = []


def _sync_orchestrator_routines(request: Request) -> None:
    orchestrator = getattr(request.app.state, "orchestrator", None)
    if orchestrator and hasattr(orchestrator, "reload_routine_index"):
        orchestrator.reload_routine_index()


@router.get("/routines", dependencies=[Depends(_verify_token)])
async def get_routines():
    """List all saved routines / workspace focus modes."""
    from tools.workspace_modes import list_routines
    return {"status": "ok", "routines": list_routines()}


@router.post("/routines/compile", dependencies=[Depends(_verify_token)])
async def compile_routine(body: RoutineCompileRequest, request: Request):
    """Compile a plain-English routine prompt into a validated command chain."""
    from tools.workspace_modes import compile_routine_from_prompt, save_routine
    compiled = await compile_routine_from_prompt(
        title=body.title,
        triggers=body.triggers,
        prompt=body.prompt,
        focus_guard_enabled=body.focus_guard_enabled,
        duration_minutes=body.duration_minutes,
        blocked_keywords=body.blocked_keywords,
        allowed_keywords=body.allowed_keywords,
        include_in_checkin=body.include_in_checkin,
        mode_id=body.id,
    )
    if body.save:
        saved = save_routine(compiled)
        _sync_orchestrator_routines(request)
        return {"status": "ok", "saved": True, "routine": saved}
    return {"status": "ok", "saved": False, "routine": compiled}


@router.post("/routines", dependencies=[Depends(_verify_token)])
async def create_routine(body: RoutineSaveRequest, request: Request):
    """Create or save a routine and hot-reload the orchestrator trigger index."""
    from tools.workspace_modes import save_routine
    saved = save_routine(body.model_dump(exclude_none=True))
    _sync_orchestrator_routines(request)
    return {"status": "ok", "routine": saved}


@router.put("/routines/{routine_id}", dependencies=[Depends(_verify_token)])
async def update_routine(routine_id: str, body: RoutineSaveRequest, request: Request):
    """Update an existing routine by ID and hot-reload the orchestrator index."""
    from tools.workspace_modes import save_routine
    payload = body.model_dump(exclude_none=True)
    payload["id"] = routine_id
    saved = save_routine(payload)
    _sync_orchestrator_routines(request)
    return {"status": "ok", "routine": saved}


@router.delete("/routines/{routine_id}", dependencies=[Depends(_verify_token)])
async def remove_routine(routine_id: str, request: Request):
    """Delete a saved routine and hot-reload the orchestrator trigger index."""
    from tools.workspace_modes import delete_routine
    removed = delete_routine(routine_id)
    if not removed:
        raise HTTPException(status_code=404, detail=f"Routine '{routine_id}' not found")
    _sync_orchestrator_routines(request)
    return {"status": "ok", "deleted": routine_id}


@router.post("/routines/{routine_id}/run", dependencies=[Depends(_verify_token)])
async def run_routine(routine_id: str):
    """Immediately execute a saved routine and return step-by-step results."""
    from tools.workspace_modes import activate_workspace_mode
    try:
        res = await activate_workspace_mode(routine_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"status": "ok", "result": res}


@router.post("/routines/open-studio", dependencies=[Depends(_verify_token)])
async def open_routines_studio():
    """Open the spacious Routines Studio web UI directly in Brave."""
    from tools.tier1_tools import open_url
    settings = get_settings()
    studio_url = f"http://127.0.0.1:{settings.yui_port}/routines"
    res = await open_url(studio_url)
    return {"status": "ok", "url": studio_url, "browser_result": res}


# ── In-Place Highlight & Summon Endpoints ───────────────

class SummonRunRequest(BaseModel):
    action: str = "explain"
    text: str = ""
    custom_prompt: Optional[str] = None
    source_title: Optional[str] = None


class SummonReplaceRequest(BaseModel):
    source_hwnd: int = 0
    replacement_text: str


@router.post("/summon/capture", dependencies=[Depends(_verify_token)])
async def summon_capture():
    """Capture highlighted text from the active foreground window safely."""
    import asyncio
    from tools.summon_tools import capture_highlighted_text
    captured = await asyncio.to_thread(capture_highlighted_text)
    return {"status": "ok", **captured}


@router.post("/summon/run", dependencies=[Depends(_verify_token)])
async def summon_run(body: SummonRunRequest, request: Request):
    """Process a highlighted snippet silently (no TTS, no name-dropping)."""
    from tools.summon_tools import run_summon_action
    orchestrator = getattr(request.app.state, "orchestrator", None)
    out = await run_summon_action(
        action=body.action,
        text=body.text,
        custom_prompt=body.custom_prompt or "",
        source_title=body.source_title or "",
        orchestrator=orchestrator,
    )
    return {"status": "ok", **out}


@router.post("/summon/replace", dependencies=[Depends(_verify_token)])
async def summon_replace(body: SummonReplaceRequest):
    """Focus the source window and paste replacement_text via clipboard-safe Ctrl+V."""
    import asyncio
    from tools.summon_tools import replace_in_source_window
    res = await asyncio.to_thread(replace_in_source_window, body.source_hwnd, body.replacement_text)
    return res


class SummonSendToChatRequest(BaseModel):
    snippet: str = ""
    result: str = ""


@router.post("/summon/send-to-chat", dependencies=[Depends(_verify_token)])
async def summon_send_to_chat(body: SummonSendToChatRequest):
    """Push a Summon Pill snippet + response into Yui's main overlay chat panel."""
    from backend.routes.ws import broadcast
    if body.snippet.strip():
        await broadcast({"type": "user_transcript", "text": f"✨ Summon:\n{body.snippet.strip()}"})
    if body.result.strip():
        await broadcast({"type": "assistant_text", "text": body.result.strip(), "source": "local"})
    return {"status": "ok"}


# ── Ghost Playbooks & Watch-Me-Do-It Endpoints ───────────

class GhostTrainStartRequest(BaseModel):
    name: str
    description: str = ""
    sample_param: str = ""
    trigger_examples: Optional[list[str]] = None


@router.get("/ghost/playbooks", dependencies=[Depends(_verify_token)])
async def get_ghost_playbooks():
    """List learned Ghost Hands playbooks plus live training status."""
    from tools.ghost_playbooks import get_training_status, list_playbooks
    return {
        "status": "ok",
        "playbooks": list_playbooks(),
        "training": get_training_status(),
    }


@router.post("/ghost/train/start", dependencies=[Depends(_verify_token)])
async def ghost_train_start(body: GhostTrainStartRequest):
    """Start Watch-Me-Do-It recording for a new parameterized Ghost Hands playbook."""
    from tools.ghost_playbooks import start_ghost_training
    res = await start_ghost_training(
        name=body.name,
        description=body.description,
        sample_param=body.sample_param,
        trigger_examples=body.trigger_examples,
    )
    return {"status": "ok", **res}


@router.post("/ghost/train/stop", dependencies=[Depends(_verify_token)])
async def ghost_train_stop():
    """Stop active Watch-Me-Do-It training and save the playbook."""
    from tools.ghost_playbooks import stop_ghost_training
    res = await stop_ghost_training()
    return {"status": "ok", **res}


@router.delete("/ghost/playbooks/{playbook_id}", dependencies=[Depends(_verify_token)])
async def remove_ghost_playbook(playbook_id: str):
    """Delete a saved Ghost Hands playbook by ID."""
    from tools.ghost_playbooks import delete_playbook
    if not delete_playbook(playbook_id):
        raise HTTPException(status_code=404, detail=f"Playbook '{playbook_id}' not found")
    return {"status": "ok", "deleted": playbook_id}


# ── Memory Vault & Bulk Transplant Endpoints ─────────────

def _resolve_memory_stores(request: Request):
    from config.settings import PROJECT_ROOT

    orch = getattr(request.app.state, "orchestrator", None)
    vs = getattr(orch, "vector_store", None) if orch else None
    if vs is None or type(vs).__name__ == "_Unavailable":
        from memory.autonomous_memory import get_shared_vector_store
        vs = get_shared_vector_store()

    cs = getattr(orch, "chat_store", None) if orch else None
    if cs is None or type(cs).__name__ == "_Unavailable":
        from memory.chat_store import ChatStore
        cs = ChatStore()

    backup_dir_raw = getattr(orch, "memory_backup_dir", None) if orch else None
    from pathlib import Path
    backup_dir = Path(backup_dir_raw) if backup_dir_raw else (PROJECT_ROOT / "data" / "backups")

    diary_raw = getattr(orch, "diary_path", None) if orch else None
    diary_path = Path(diary_raw) if diary_raw else Path(get_settings().yui_diary_path)

    extractor_fn = getattr(orch, "transplant_extractor", None) if orch else None
    return vs, cs, backup_dir, diary_path, extractor_fn


def _find_latest_backup(backup_dir) -> Optional[dict]:
    if not backup_dir.exists():
        return None
    files = sorted(backup_dir.glob("memories_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return None
    latest = files[0]
    from datetime import datetime, timezone
    return {
        "filename": latest.name,
        "path": str(latest),
        "modified_at": datetime.fromtimestamp(latest.stat().st_mtime, tz=timezone.utc).isoformat(),
    }


class MemoryCreateRequest(BaseModel):
    text: str
    category: str = "general"
    pinned: bool = False


class MemoryUpdateRequest(BaseModel):
    text: Optional[str] = None
    category: Optional[str] = None
    pinned: Optional[bool] = None


class DiaryUpdateRequest(BaseModel):
    content: str


class TransplantCommitRequest(BaseModel):
    selected_indices: Optional[list[int]] = None
    pin_indices: Optional[list[int]] = None


@router.get("/memory", dependencies=[Depends(_verify_token)])
async def list_vault_memories(
    request: Request,
    category: Optional[str] = None,
    search: str = "",
    pinned_only: bool = False,
    limit: int = 100,
    offset: int = 0,
):
    """List, search, and filter long-term ChromaDB memories cleanly."""
    import asyncio
    vs, _, backup_dir, _, _ = _resolve_memory_stores(request)
    res = await asyncio.to_thread(
        vs.list_memories,
        category=category,
        search=search,
        pinned_only=pinned_only,
        limit=limit,
        offset=offset,
    )
    last_bk = await asyncio.to_thread(_find_latest_backup, backup_dir)
    return {
        "status": "ok",
        **res,
        "by_category": res.get("categories", {}),
        "last_backup": last_bk,
    }


@router.post("/memory", dependencies=[Depends(_verify_token)])
async def create_vault_memory(body: MemoryCreateRequest, request: Request):
    """Add a manual memory fact via contradiction hygiene & deduplication."""
    import asyncio
    vs, _, _, _, _ = _resolve_memory_stores(request)
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="Memory text cannot be empty")
    res = await asyncio.to_thread(
        vs.upsert_with_hygiene,
        body.text.strip(),
        category=body.category,
        source="manual",
        pinned=body.pinned,
    )
    return {"status": "ok", **res}


@router.post("/memory/backup", dependencies=[Depends(_verify_token)])
async def backup_vault_memories(request: Request):
    """Export a timestamped JSON snapshot of all stored memories to data/backups/."""
    import asyncio
    vs, _, backup_dir, _, _ = _resolve_memory_stores(request)
    meta = await asyncio.to_thread(vs.export_backup, backup_dir)
    return {"status": "ok", **meta}


@router.get("/memory/sessions", dependencies=[Depends(_verify_token)])
async def list_memory_sessions(request: Request, limit: int = 50):
    """List saved rolling cross-session summaries."""
    import asyncio
    _, cs, _, _, _ = _resolve_memory_stores(request)
    sessions = await asyncio.to_thread(cs.get_recent_session_summaries, None, max(1, min(200, limit)))
    return {"status": "ok", "sessions": sessions}


@router.delete("/memory/sessions/{session_id}", dependencies=[Depends(_verify_token)])
async def remove_memory_session(session_id: str, request: Request):
    """Prune a saved session continuity summary."""
    import asyncio
    _, cs, _, _, _ = _resolve_memory_stores(request)
    removed = await asyncio.to_thread(cs.delete_session_summary, session_id)
    if not removed:
        raise HTTPException(status_code=404, detail=f"Session summary '{session_id}' not found")
    return {"status": "ok", "deleted": session_id}


@router.get("/memory/diary", dependencies=[Depends(_verify_token)])
async def read_vault_diary(request: Request):
    """Read yuidiary.txt contents cleanly for editing inside Memory Vault."""
    import asyncio
    _, _, _, diary_path, _ = _resolve_memory_stores(request)

    def _read() -> tuple[str, bool]:
        if not diary_path.exists():
            return "", False
        return diary_path.read_text(encoding="utf-8", errors="replace"), True

    content, exists = await asyncio.to_thread(_read)
    return {"status": "ok", "path": str(diary_path), "exists": exists, "content": content}


@router.put("/memory/diary", dependencies=[Depends(_verify_token)])
async def save_vault_diary(body: DiaryUpdateRequest, request: Request):
    """Save updates to yuidiary.txt after creating a timestamped backup copy."""
    import asyncio
    from datetime import datetime
    _, _, backup_dir, diary_path, _ = _resolve_memory_stores(request)

    def _save() -> Optional[str]:
        backup_file: Optional[str] = None
        if diary_path.exists():
            backup_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            bk = backup_dir / f"yuidiary_{stamp}.txt"
            bk.write_text(diary_path.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
            backup_file = str(bk)
        diary_path.parent.mkdir(parents=True, exist_ok=True)
        diary_path.write_text(body.content, encoding="utf-8")
        return backup_file

    backup_file = await asyncio.to_thread(_save)
    return {"status": "ok", "path": str(diary_path), "backup_file": backup_file, "bytes": len(body.content.encode("utf-8"))}


@router.post("/memory/transplant", dependencies=[Depends(_verify_token)])
async def start_memory_transplant(request: Request):
    """Start a bulk memory transplant from multipart file upload or JSON text payload."""
    from memory.transplant import MemoryTransplantEngine, get_transplant_job, start_background_transplant

    vs, _, backup_dir, _, extractor_fn = _resolve_memory_stores(request)
    ctype = (request.headers.get("content-type") or "").lower()

    raw_bytes: bytes | str = ""
    filename = "paste.txt"
    mode = "local"
    dry_run = False
    run_sync = False

    if "multipart/form-data" in ctype or "application/x-www-form-urlencoded" in ctype:
        form = await request.form()
        uploaded = form.get("file")
        if uploaded is not None and hasattr(uploaded, "read"):
            raw_bytes = await uploaded.read()
            filename = getattr(uploaded, "filename", None) or "upload.txt"
        else:
            raw_bytes = str(form.get("text") or "")
            filename = str(form.get("filename") or "paste.txt")
        mode = str(form.get("mode") or "local").strip().lower()
        dry_run = str(form.get("dry_run") or "false").strip().lower() in {"1", "true", "yes"}
        run_sync = str(form.get("sync") or "false").strip().lower() in {"1", "true", "yes"}
    else:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Expected JSON object or multipart upload")
        raw_bytes = str(payload.get("text") or "")
        filename = str(payload.get("filename") or "paste.txt")
        mode = str(payload.get("mode") or "local").strip().lower()
        dry_run = bool(payload.get("dry_run", False))
        run_sync = bool(payload.get("sync", False))

    if not raw_bytes or (isinstance(raw_bytes, str) and not raw_bytes.strip()):
        raise HTTPException(status_code=400, detail="No file content or pasted text provided")

    if run_sync:
        engine = MemoryTransplantEngine(vector_store=vs, backup_dir=backup_dir, extractor_fn=extractor_fn)
        job = await engine.run_transplant(
            raw_content=raw_bytes,
            filename=filename,
            mode=mode,
            dry_run=dry_run,
        )
        return {"status": "ok", "job": job, "job_id": job["job_id"]}

    job_id = start_background_transplant(
        raw_content=raw_bytes,
        filename=filename,
        mode=mode,
        dry_run=dry_run,
        vector_store=vs,
        backup_dir=backup_dir,
        extractor_fn=extractor_fn,
    )
    return {"status": "ok", "job_id": job_id, "job": get_transplant_job(job_id)}


@router.get("/memory/transplant/{job_id}", dependencies=[Depends(_verify_token)])
async def get_transplant_status(job_id: str):
    """Poll live progress and extracted facts preview for a transplant job."""
    from memory.transplant import get_transplant_job
    job = get_transplant_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Transplant job '{job_id}' not found")
    return {"status": "ok", "job": job}


@router.post("/memory/transplant/{job_id}/commit", dependencies=[Depends(_verify_token)])
async def commit_transplant_job(job_id: str, request: Request, body: Optional[TransplantCommitRequest] = None):
    """Commit extracted facts from a dry-run preview job after backing up ChromaDB."""
    from memory.transplant import MemoryTransplantEngine
    vs, _, backup_dir, _, _ = _resolve_memory_stores(request)
    engine = MemoryTransplantEngine(vector_store=vs, backup_dir=backup_dir)
    try:
        job = await engine.commit_job(
            job_id,
            selected_indices=body.selected_indices if body else None,
            pin_indices=body.pin_indices if body else None,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Transplant job '{job_id}' not found")
    return {"status": "ok", "job": job}


@router.post("/memory/open-vault", dependencies=[Depends(_verify_token)])
async def open_memory_vault_browser():
    """Open the spacious dark-pastel Memory Vault UI directly in Brave."""
    from tools.tier1_tools import open_url
    settings = get_settings()
    vault_url = f"http://127.0.0.1:{settings.yui_port}/memory"
    res = await open_url(vault_url)
    return {"status": "ok", "url": vault_url, "browser_result": res}


@router.put("/memory/{memory_id}", dependencies=[Depends(_verify_token)])
async def edit_vault_memory(memory_id: str, body: MemoryUpdateRequest, request: Request):
    """Update a memory's text (re-embedding), category, or pinned state."""
    import asyncio
    vs, _, _, _, _ = _resolve_memory_stores(request)
    try:
        updated = await asyncio.to_thread(
            vs.update_memory,
            memory_id,
            text=body.text,
            category=body.category,
            pinned=body.pinned,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Memory '{memory_id}' not found")
    return {"status": "ok", "memory": updated}


@router.delete("/memory/{memory_id}", dependencies=[Depends(_verify_token)])
async def remove_vault_memory(memory_id: str, request: Request):
    """Delete a memory entry by ID."""
    import asyncio
    vs, _, _, _, _ = _resolve_memory_stores(request)
    deleted = await asyncio.to_thread(vs.delete_memory, memory_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Memory '{memory_id}' not found")
    return {"status": "ok", "deleted": memory_id}


# ── Cycle 15: Permanence, Proactive Briefings & Mobile Pairing ─────

class StartupToggleRequest(BaseModel):
    enabled: bool


class ProactiveConfigRequest(BaseModel):
    briefings_enabled: Optional[bool] = None
    dnd_enabled: Optional[bool] = None
    quiet_hours_start: Optional[str] = None
    quiet_hours_end: Optional[str] = None
    min_briefing_interval_hours: Optional[int] = None
    morning_briefing_time: Optional[str] = None
    morning_voice_wakeup: Optional[bool] = None
    night_owl_enabled: Optional[bool] = None
    night_owl_window_start: Optional[str] = None
    night_owl_window_end: Optional[str] = None
    night_owl_idle_minutes: Optional[int] = None
    night_owl_auto_lock: Optional[bool] = None


@router.get("/system/startup", dependencies=[Depends(_verify_token)])
async def get_system_startup():
    """Return Windows auto-start registration status."""
    import asyncio
    from tools.system_permanence import get_startup_status
    st = await asyncio.to_thread(get_startup_status)
    return {"status": "ok", **st}


@router.post("/system/startup", dependencies=[Depends(_verify_token)])
async def update_system_startup(body: StartupToggleRequest, request: Request):
    """Install or remove per-user Windows Startup entry (localhost only)."""
    import asyncio
    from backend.auth import is_local_request
    from tools.system_permanence import set_startup_enabled

    if not is_local_request(request):
        raise HTTPException(status_code=403, detail="Windows startup settings can only be changed locally")
    try:
        st = await asyncio.to_thread(set_startup_enabled, body.enabled)
        return {"status": "ok", **st}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/system/diagnostics", dependencies=[Depends(_verify_token)])
async def get_system_diagnostics(request: Request):
    """Return full local daemon health, hardware, startup & Tailscale diagnostics."""
    import asyncio
    from tools.system_permanence import collect_system_diagnostics
    orchestrator = getattr(request.app.state, "orchestrator", None)
    diag = await asyncio.to_thread(collect_system_diagnostics, orchestrator)
    return {"status": "ok", **diag}


@router.get("/proactive/config", dependencies=[Depends(_verify_token)])
async def get_proactive_config():
    """Return Proactive Desk Briefing and Do Not Disturb preferences."""
    from backend.proactive import ProactiveEngine
    return {"status": "ok", **ProactiveEngine().get_config()}


@router.post("/proactive/config", dependencies=[Depends(_verify_token)])
async def update_proactive_config(body: ProactiveConfigRequest):
    """Update DND, quiet hours, or briefing interval and broadcast to clients."""
    from backend.proactive import ProactiveEngine
    from backend.routes.ws import broadcast
    cfg = ProactiveEngine().update_config(body.model_dump(exclude_none=True))
    await broadcast({"type": "proactive_config", **cfg})
    return {"status": "ok", **cfg}


@router.get("/proactive/briefing", dependencies=[Depends(_verify_token)])
async def get_proactive_briefing():
    """Compile and return the latest verified desk briefing."""
    import asyncio
    from backend.proactive import ProactiveEngine
    briefing = await asyncio.to_thread(ProactiveEngine().build_desk_briefing)
    return {"status": "ok", "briefing": briefing}


@router.get("/remote/info")
async def get_remote_pairing_info(request: Request):
    """Return LAN + Tailscale URLs & local QR SVGs (strictly restricted to localhost)."""
    import asyncio
    from backend.auth import is_local_request
    from tools.network_tools import get_remote_access_info

    if not is_local_request(request):
        raise HTTPException(status_code=403, detail="Pairing credentials are only available on localhost")

    info = await asyncio.to_thread(get_remote_access_info, include_token=True)
    return {"status": "ok", **info}


class RemoteControlRequest(BaseModel):
    action: str
    volume: Optional[int] = None


@router.post("/remote/control", dependencies=[Depends(_verify_token)])
async def execute_remote_control(body: RemoteControlRequest):
    """Execute safe non-destructive volume/media controls from Mobile Companion without cluttering chat."""
    from tools.os_control import media_control, set_volume, toggle_mute

    act = (body.action or "").strip().lower()
    if act == "play_pause":
        res = await media_control("play_pause", target="auto")
        return {"status": "ok", **res}
    if act == "mute":
        res = await toggle_mute()
        return {"status": "ok", **res}
    if act == "set_volume":
        lvl = max(0, min(100, int(body.volume if body.volume is not None else 50)))
        res = await set_volume(lvl)
        return {"status": "ok", **res}
    raise HTTPException(status_code=400, detail=f"Unsupported remote action '{body.action}'")


@router.post("/remote/open-pairing", dependencies=[Depends(_verify_token)])
async def open_remote_pairing_browser():
    """Open the localhost Remote & Diagnostics pairing page directly in Brave."""
    from tools.tier1_tools import open_url
    settings = get_settings()
    remote_url = f"http://127.0.0.1:{settings.yui_port}/remote"
    res = await open_url(remote_url)
    return {"status": "ok", "url": remote_url, "browser_result": res}


class RemoteToggleRequest(BaseModel):
    enabled: bool


@router.post("/remote/toggle", dependencies=[Depends(_verify_token)])
async def toggle_remote_access(body: RemoteToggleRequest, request: Request):
    """Toggle YUI_REMOTE_ENABLED (0.0.0.0 vs 127.0.0.1) in .env and signal tray rebind."""
    import asyncio
    from backend.auth import is_local_request, set_remote_enabled
    from config.settings import PROJECT_ROOT

    if not is_local_request(request):
        raise HTTPException(status_code=403, detail="Remote LAN binding can only be toggled from localhost")

    res = await asyncio.to_thread(set_remote_enabled, body.enabled)
    # Signal yui_tray daemon watchdog to rebind uvicorn onto updated host cleanly
    rebind_flag = PROJECT_ROOT / "data" / ".rebind_requested"
    rebind_flag.parent.mkdir(parents=True, exist_ok=True)
    rebind_flag.write_text(str(res["bind_host"]), encoding="utf-8")

    port = int(get_settings().yui_port or 8321)
    fw_cmd = (
        f'New-NetFirewallRule -DisplayName "Project Yui LAN {port}" '
        f"-Direction Inbound -Protocol TCP -LocalPort {port} -Action Allow -Profile Private"
    )
    return {
        "status": "ok",
        **res,
        "rebind_signaled": True,
        "firewall_command": fw_cmd,
    }


@router.get("/planner/mirror", dependencies=[Depends(_verify_token)])
async def get_planner_mirror():
    """Return cached local planner quests from data/planner_mirror.json."""
    from tools.planner_tools import list_mirror_quests
    return {"status": "ok", "quests": list_mirror_quests()}


@router.post("/planner/mirror/clear-test", dependencies=[Depends(_verify_token)])
async def clear_planner_test_mirror():
    """Remove stale Cycle 12.5 test quests cleanly from planner_mirror.json."""
    from tools.planner_tools import clear_test_mirror_entries
    res = clear_test_mirror_entries()
    return {"status": "ok", **res}


@router.delete("/planner/mirror/{quest_id}", dependencies=[Depends(_verify_token)])
async def delete_planner_mirror_item(quest_id: str):
    """Delete a single stale quest from data/planner_mirror.json."""
    from tools.planner_tools import delete_mirror_quest
    if not delete_mirror_quest(quest_id):
        raise HTTPException(status_code=404, detail=f"Mirror quest '{quest_id}' not found")
    return {"status": "ok", "deleted": quest_id}


class ChiefCredentialsRequest(BaseModel):
    gmail_address: Optional[str] = None
    gmail_app_password: Optional[str] = None
    telegram_bot_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None


class TelegramDetectRequest(BaseModel):
    bot_token: Optional[str] = None


@router.get("/chief-of-staff/status", dependencies=[Depends(_verify_token)])
async def get_chief_of_staff_status():
    """Return masked Gmail/Telegram status, Night Owl config/state, last sweep & open tasks."""
    import asyncio
    from backend.proactive import ProactiveEngine
    from memory.comms_digest import CommsDigestStore
    from tools.telegram_push import mask_secret

    def _collect():
        s = get_settings()
        pe = ProactiveEngine()
        cfg = pe.get_config()
        st = pe.get_state()
        addr = (s.gmail_address or "").strip()
        gmail_ok = bool(addr and "YOUR_GMAIL" not in addr.upper() and s.gmail_app_password)
        store = CommsDigestStore()
        try:
            open_tasks = store.list_action_items(status="open", limit=40)
            last_sweep = store.get_last_sweep_run()
        finally:
            store.close()
        return {
            "status": "ok",
            "gmail": {
                "configured": gmail_ok,
                "address_masked": mask_secret(addr, 3, 10) if addr and "YOUR_GMAIL" not in addr.upper() else "(unset)",
                "has_password": bool(s.gmail_app_password),
            },
            "telegram": {
                "bot_configured": bool(s.telegram_bot_token),
                "chat_id_configured": bool(s.telegram_chat_id),
                "bot_token_masked": mask_secret(s.telegram_bot_token, 4, 4),
                "chat_id_masked": mask_secret(s.telegram_chat_id, 2, 3),
            },
            "proactive_config": cfg,
            "proactive_state": {
                "morning_last_sent_at": st.get("morning_last_sent_at"),
                "morning_last_mode": st.get("morning_last_mode"),
                "night_owl_last_run_at": st.get("night_owl_last_run_at"),
                "night_owl_last_status": st.get("night_owl_last_status"),
                "night_owl_last_lock_at": st.get("night_owl_last_lock_at"),
            },
            "last_sweep": last_sweep,
            "open_tasks": open_tasks,
        }

    return await asyncio.to_thread(_collect)


@router.post("/chief-of-staff/credentials", dependencies=[Depends(_verify_token)])
async def save_chief_credentials(body: ChiefCredentialsRequest, request: Request):
    """Save Gmail/Telegram credentials to .env cleanly (localhost only, NEVER returns raw secrets)."""
    import asyncio
    from backend.auth import is_local_request, update_env_vars
    from tools.gmail_reader import strip_app_password

    if not is_local_request(request):
        raise HTTPException(status_code=403, detail="Credentials can only be updated from localhost")

    updates: dict[str, str] = {}
    if body.gmail_address is not None and body.gmail_address.strip():
        updates["GMAIL_ADDRESS"] = body.gmail_address.strip()
    if body.gmail_app_password is not None and body.gmail_app_password.strip():
        updates["GMAIL_APP_PASSWORD"] = strip_app_password(body.gmail_app_password)
    if body.telegram_bot_token is not None and body.telegram_bot_token.strip():
        updates["TELEGRAM_BOT_TOKEN"] = body.telegram_bot_token.strip()
    if body.telegram_chat_id is not None and body.telegram_chat_id.strip():
        updates["TELEGRAM_CHAT_ID"] = body.telegram_chat_id.strip()

    if updates:
        await asyncio.to_thread(update_env_vars, updates)
    return {"status": "ok", "updated_keys": list(updates.keys())}


@router.post("/chief-of-staff/telegram/detect", dependencies=[Depends(_verify_token)])
async def detect_and_save_telegram_chat_id(body: TelegramDetectRequest, request: Request):
    """Auto-detect Telegram chat_id via Bot getUpdates and save it to .env (localhost only)."""
    import asyncio
    from backend.auth import is_local_request, update_env_vars
    from tools.telegram_push import detect_telegram_chat_id, mask_secret

    if not is_local_request(request):
        raise HTTPException(status_code=403, detail="Telegram detection can only be triggered from localhost")

    tok = (body.bot_token or "").strip() or None
    res = await asyncio.to_thread(detect_telegram_chat_id, tok)
    if res.get("ok") and res.get("chat_id"):
        updates = {"TELEGRAM_CHAT_ID": str(res["chat_id"])}
        if tok:
            updates["TELEGRAM_BOT_TOKEN"] = tok
        await asyncio.to_thread(update_env_vars, updates)
        return {
            "status": "ok",
            "ok": True,
            "chat_id_masked": mask_secret(str(res["chat_id"]), 2, 3),
            "username": res.get("username", ""),
            "error": "",
        }
    return {"status": "error", "ok": False, "chat_id_masked": "(unset)", "error": res.get("error", "Not found")}


@router.post("/chief-of-staff/sweep", dependencies=[Depends(_verify_token)])
async def trigger_chief_sweep():
    """Manually trigger full Gmail IMAP + Top-10 WhatsApp read-only sweep now."""
    from tools.comms_tools import run_comms_sweep
    return await run_comms_sweep(include_gmail=True, include_whatsapp=True, trigger_source="manual_ui")


@router.post("/chief-of-staff/telegram/test", dependencies=[Depends(_verify_token)])
async def trigger_telegram_test_push():
    """Compile latest morning briefing (or connection confirmation) and push via Telegram."""
    from tools.comms_tools import get_morning_briefing
    res = await get_morning_briefing(push_telegram=True)
    tg = res.get("telegram_push") or {}
    return {"status": "ok" if tg.get("ok") else "error", **tg}


@router.post("/chief-of-staff/tasks/{task_id}/done", dependencies=[Depends(_verify_token)])
async def complete_chief_task(task_id: int):
    """Mark an open rollover/briefing action item as done."""
    from tools.comms_tools import complete_briefing_task
    res = await complete_briefing_task(str(task_id))
    if res.get("status") != "ok":
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
    return res
