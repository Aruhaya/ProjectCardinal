"""
Centralized configuration — loads from .env, validates with Pydantic.
Every module imports `get_settings()` instead of reading env vars directly.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings
from pydantic import Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Ensure .env is loaded from project root
_env_path = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    # ── Server ──────────────────────────────────────
    yui_host: str = "127.0.0.1"
    yui_port: int = 8321
    yui_log_level: str = "INFO"

    # ── API Keys ────────────────────────────────────
    gemini_api_key: str = ""

    # ── Budget ──────────────────────────────────────
    yui_monthly_budget_inr: float = 2000.0
    yui_budget_warning_percent: float = 80.0

    # ── Ollama ──────────────────────────────────────
    ollama_base_url: str = "http://localhost:11434"
    ollama_default_model: str = "qwen3.5:4b"

    # ── Gemini Cloud ────────────────────────────────
    gemini_primary_model: str = "gemini-3.8-flash"
    gemini_lite_model: str = "gemini-3.5-flash-lite"

    # ── Audio ───────────────────────────────────────
    yui_wake_word: str = "hey_yui"
    yui_stt_model: str = "small"
    yui_stt_device: str = "cuda"
    yui_stt_compute: str = "int8"

    # ── Memory ──────────────────────────────────────
    yui_chroma_path: str = str(PROJECT_ROOT / "data" / "chroma")
    yui_memory_embedding_model: str = "all-MiniLM-L6-v2"

    # ── Security ────────────────────────────────────
    yui_workspace_root: str = str(PROJECT_ROOT)
    yui_allowed_shell_commands: List[str] = Field(
        default_factory=lambda: [
            "Get-Process", "Get-Date", "Get-ChildItem",
            "Get-Content", "systeminfo",
        ]
    )

    model_config = {
        "env_file": str(_env_path),
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }


@lru_cache()
def get_settings() -> Settings:
    return Settings()
