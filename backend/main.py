"""
FastAPI application factory for Project Yui.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from config.settings import get_settings
from config.constants import APP_NAME, APP_VERSION
from backend.logging_config import setup_logging
from backend.orchestrator import Orchestrator

# Routes
from backend.routes.health import router as health_router
from backend.routes.ws import router as ws_router
from backend.routes.api import router as api_router

logger = logging.getLogger("yui.backend")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown lifecycle manager."""
    root_logger = setup_logging()
    logger.info("Starting %s v%s …", APP_NAME, APP_VERSION)

    orchestrator = Orchestrator()
    await orchestrator.startup()
    app.state.orchestrator = orchestrator

    yield

    logger.info("Shutting down %s …", APP_NAME)
    await orchestrator.shutdown()


def create_app() -> FastAPI:
    """Build and return the configured FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title=APP_NAME,
        version=APP_VERSION,
        lifespan=lifespan,
    )

    # ── CORS ────────────────────────────────────────────
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],            # tighten in production
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── Routes ──────────────────────────────────────────
    app.include_router(health_router)
    app.include_router(ws_router)
    app.include_router(api_router)

    return app


# The app instance that uvicorn / gunicorn discovers
app = create_app()


if __name__ == "__main__":
    settings = get_settings()
    uvicorn.run(
        "backend.main:app",
        host=settings.yui_host,
        port=settings.yui_port,
        reload=True,
        log_level=settings.yui_log_level.lower(),
    )
