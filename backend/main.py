"""
FastAPI application factory for Project Yui.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from config.settings import PROJECT_ROOT, get_settings
from config.constants import APP_NAME, APP_VERSION
from config.logging_setup import get_uvicorn_log_config, install_asyncio_exception_handler, setup_logging
from backend.orchestrator import Orchestrator

# Routes
from backend.routes.health import router as health_router
from backend.routes.ws import router as ws_router
from backend.routes.api import router as api_router

logger = logging.getLogger("yui.backend")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown lifecycle manager."""
    setup_logging()
    install_asyncio_exception_handler()
    logger.info("Starting %s v%s …", APP_NAME, APP_VERSION)

    try:
        from backend.auth import ensure_api_token
        ensure_api_token()
    except Exception:
        logger.debug("API token check skipped during startup", exc_info=True)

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

    # ── Production UI Bundle (ui/dist) ──────────────────
    dist_dir = PROJECT_ROOT / "ui" / "dist"
    if dist_dir.exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="ui-assets")

        index_html = dist_dir / "index.html"

        @app.get("/", include_in_schema=False)
        async def serve_ui_root():
            return FileResponse(str(index_html))

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_ui_spa(full_path: str):
            if full_path.startswith(("api/", "ws", "health")):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (dist_dir / full_path).resolve()
            if candidate.is_file() and candidate.is_relative_to(dist_dir.resolve()):
                return FileResponse(str(candidate))
            return FileResponse(str(index_html))

    return app


# The app instance that uvicorn / gunicorn discovers
app = create_app()


if __name__ == "__main__":
    settings = get_settings()
    uvicorn.run(
        "backend.main:app",
        host=settings.yui_host,
        port=settings.yui_port,
        reload=False,
        use_colors=False,
        log_config=get_uvicorn_log_config(),
    )
