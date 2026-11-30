"""
Health-check endpoint — fast liveness + readiness probe.
"""

import time
import logging

import httpx
from fastapi import APIRouter

from config.settings import get_settings
from config.constants import APP_VERSION

router = APIRouter(tags=["health"])
logger = logging.getLogger("yui.backend.health")

_BOOT_TIME: float = time.time()


async def _check_ollama() -> bool:
    """Return True if Ollama is reachable."""
    settings = get_settings()
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{settings.ollama_base_url}/api/tags")
            return resp.status_code == 200
    except Exception:
        return False


@router.get("/health")
async def health():
    """Liveness & readiness probe."""
    ollama_ok = await _check_ollama()
    return {
        "status": "ok",
        "version": APP_VERSION,
        "uptime_s": round(time.time() - _BOOT_TIME, 1),
        "ollama_available": ollama_ok,
    }
