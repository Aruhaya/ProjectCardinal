"""
Windows Boot Startup Management & Real-Time System Diagnostics for Project Yui.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

from config.settings import PROJECT_ROOT, get_settings

logger = logging.getLogger("yui.permanence")
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_TASK_NAME = "ProjectYuiAutostart"


def _startup_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "ProjectYui.lnk"


def get_startup_status(
    shortcut_path: Optional[Path] = None,
    check_task_scheduler: bool = True,
) -> dict[str, Any]:
    """Inspect whether Project Yui auto-start is configured via Task Scheduler or Startup shortcut."""
    lnk = shortcut_path or _startup_shortcut_path()
    has_shortcut = bool(lnk.is_file())
    has_task = False

    if check_task_scheduler:
        try:
            proc = subprocess.run(
                ["schtasks", "/Query", "/TN", _TASK_NAME],
                capture_output=True,
                text=True,
                timeout=2.0,
                creationflags=_CREATE_NO_WINDOW,
            )
            has_task = proc.returncode == 0
        except Exception:
            has_task = False

    method = "task_scheduler" if has_task else ("startup_shortcut" if has_shortcut else "disabled")
    return {
        "enabled": bool(has_task or has_shortcut),
        "method": method,
        "task_name": _TASK_NAME,
        "shortcut_path": str(lnk),
    }


def set_startup_enabled(enabled: bool) -> dict[str, Any]:
    """Install or remove per-user Windows Startup entry via hardened PowerShell scripts."""
    script_name = "install_startup.ps1" if enabled else "uninstall_startup.ps1"
    script_path = PROJECT_ROOT / "scripts" / script_name
    if not script_path.is_file():
        raise FileNotFoundError(f"Startup script missing: {script_path}")

    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=15.0,
        creationflags=_CREATE_NO_WINDOW,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"Exit {proc.returncode}").strip()
        raise RuntimeError(f"Startup script failed: {err}")

    st = get_startup_status()
    st["output"] = (proc.stdout or "").strip()
    return st


def collect_system_diagnostics(orchestrator: Any = None) -> dict[str, Any]:
    """Assemble live daemon uptime, watchdog restarts, models, audio, memory & Tailscale health."""
    import httpx
    settings = get_settings()

    uptime_seconds = 0.0
    if orchestrator is not None and getattr(orchestrator, "_boot_time", None):
        uptime_seconds = max(0.0, round(time.time() - float(orchestrator._boot_time), 1))

    # Restart count tracked softly in data/proactive_state.json
    restart_count = 0
    state_file = PROJECT_ROOT / "data" / "proactive_state.json"
    if state_file.is_file():
        try:
            st_data = json.loads(state_file.read_text(encoding="utf-8"))
            restart_count = int(st_data.get("backend_restart_count", 0) or 0)
        except Exception:
            pass

    # Ollama live reachability (fast local check)
    ollama_reachable = False
    try:
        r = httpx.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags", timeout=0.6)
        ollama_reachable = r.status_code == 200
    except Exception:
        ollama_reachable = False

    gem_key = (settings.gemini_api_key or "").strip()
    gemini_key_loaded = bool(gem_key and not gem_key.startswith("your-"))

    # Active WASAPI mic info
    active_mic: dict[str, Any] = {"name": "Default", "index": None, "wake_word_enabled": False}
    am = getattr(orchestrator, "audio_manager", None) if orchestrator else None
    if am is not None and type(am).__name__ != "_Unavailable":
        active_mic = {
            "index": getattr(am, "_input_device_index", None),
            "name": getattr(am, "active_mic_name", lambda: "Active Input")()
            if callable(getattr(am, "active_mic_name", None))
            else str(getattr(am, "_input_device_name", "Active Input")),
            "wake_word_enabled": bool(getattr(am, "wake_word_enabled", False)),
        }
    else:
        prefs_file = PROJECT_ROOT / "data" / "user_prefs.json"
        if prefs_file.is_file():
            try:
                prefs = json.loads(prefs_file.read_text(encoding="utf-8"))
                active_mic["index"] = prefs.get("input_device_index")
                active_mic["wake_word_enabled"] = bool(prefs.get("wake_word_enabled", False))
            except Exception:
                pass

    # Memory count (without mutating live store)
    memory_count = 0
    vs = getattr(orchestrator, "vector_store", None) if orchestrator else None
    if vs is not None and type(vs).__name__ != "_Unavailable" and hasattr(vs, "count"):
        try:
            memory_count = int(vs.count())
        except Exception:
            pass

    # Diary file metadata only (NEVER include diary contents in diagnostics)
    diary_raw = getattr(orchestrator, "diary_path", None) if orchestrator else None
    diary_path = Path(diary_raw) if diary_raw else Path(settings.yui_diary_path)
    diary_status = {"exists": False, "bytes": 0, "line_count": 0}
    if diary_path.is_file():
        try:
            raw_d = diary_path.read_text(encoding="utf-8", errors="replace")
            diary_status = {
                "exists": True,
                "bytes": len(raw_d.encode("utf-8")),
                "line_count": len(raw_d.splitlines()),
            }
        except Exception:
            pass

    # Planner mirror status
    mirror_path = PROJECT_ROOT / "data" / "planner_mirror.json"
    planner_status: dict[str, Any] = {"exists": False, "quest_count": 0, "updated_at": None}
    if mirror_path.is_file():
        try:
            mdata = json.loads(mirror_path.read_text(encoding="utf-8"))
            planner_status = {
                "exists": True,
                "quest_count": len(mdata.get("quests") or []),
                "updated_at": mdata.get("updatedAt"),
            }
        except Exception:
            pass

    from tools.network_tools import get_remote_access_info
    tailscale_info = get_remote_access_info(include_token=False)

    return {
        "uptime_seconds": uptime_seconds,
        "restart_count": restart_count,
        "ollama_status": {
            "reachable": ollama_reachable,
            "model": settings.ollama_banter_model,
            "num_ctx": settings.ollama_num_ctx,
        },
        "gemini_key_loaded": gemini_key_loaded,
        "gemini_primary_model": settings.gemini_primary_model,
        "active_mic": active_mic,
        "memory_count": memory_count,
        "diary_status": diary_status,
        "planner_mirror_status": planner_status,
        "startup": get_startup_status(),
        "tailscale": tailscale_info,
    }
