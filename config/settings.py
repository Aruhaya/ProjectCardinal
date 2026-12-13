"""
Centralized configuration — loads from .env, validates with Pydantic.
Every module imports `get_settings()` instead of reading env vars directly.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Ensure .env is loaded from project root
_env_path = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    # ── Server ──────────────────────────────────────
    yui_host: str = "127.0.0.1"
    yui_port: int = 8321
    yui_log_level: str = "INFO"
    yui_api_token: str = ""
    yui_remote_enabled: bool = False

    # ── API Keys ────────────────────────────────────
    gemini_api_key: str = ""

    # ── Budget ──────────────────────────────────────
    yui_monthly_budget_inr: float = 2000.0
    yui_budget_warning_percent: float = 80.0

    # ── Ollama ──────────────────────────────────────
    ollama_base_url: str = "http://localhost:11434"
    ollama_default_model: str = "richardyoung/llama-3.1-8b-instruct-abliterated:latest"
    ollama_banter_model: str = "richardyoung/llama-3.1-8b-instruct-abliterated:latest"
    ollama_banter_fallback_model: str = "llama3.1:8B"
    ollama_num_ctx: int = 8192

    # ── Gemini Cloud ────────────────────────────────
    gemini_primary_model: str = "gemini-3.5-flash-lite"
    gemini_lite_model: str = "gemini-3.5-flash-lite"
    gemini_deep_model: str = "gemini-4-hydrogen"
    gemini_live_model: str = "gemini-3.8-live"

    # ── Audio ───────────────────────────────────────
    yui_wake_word: str = "hey_jarvis"
    yui_wakeword_model_path: str = ""
    yui_stt_model: str = "small"
    yui_stt_device: str = "cpu"
    yui_stt_compute: str = "int8"
    yui_kokoro_model_path: str = r"D:\Ollama\python scripts\kokoro-v1.0.onnx"
    yui_kokoro_voices_path: str = r"D:\Ollama\python scripts\voices-v1.0.bin"

    # ── Memory ──────────────────────────────────────
    yui_chroma_path: str = str(PROJECT_ROOT / "data" / "chroma")
    yui_memory_embedding_model: str = "all-MiniLM-L6-v2"
    yui_diary_path: str = r"D:\Ollama\python scripts\yuidiary.txt"

    # ── Security ────────────────────────────────────
    yui_workspace_root: str = str(PROJECT_ROOT)
    hands_free_auto_approve: bool = True
    allow_whatsapp_send: bool = False
    confirm_only_tools: Annotated[List[str], NoDecode] = Field(
        default_factory=lambda: ["delete_file"]
    )
    yui_allowed_shell_commands: Annotated[List[str], NoDecode] = Field(
        default_factory=lambda: [
            "Get-Process", "Get-Date", "Get-ChildItem",
            "Get-Content", "systeminfo",
        ]
    )

    # ── Planner Sync ────────────────────────────────
    yui_site_url: str = "https://project-yui.vercel.app"
    yui_site_secret: str = ""

    # ── Comms Sweeper, Telegram & Morning Wake-Up ──
    gmail_address: str = ""
    gmail_app_password: str = ""
    gmail_max_messages: int = 40
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    morning_briefing_time: str = "07:30"
    morning_voice_wakeup: bool = True

    @field_validator("gmail_app_password", mode="before")
    @classmethod
    def _strip_gmail_password_spaces(cls, v: Any) -> str:
        return "".join(str(v or "").split())

    @field_validator("yui_allowed_shell_commands", mode="before")
    @classmethod
    def _parse_allowed_commands(cls, v: Any) -> List[str]:
        if isinstance(v, str):
            return [item.strip() for item in v.split(",") if item.strip()]
        return v

    model_config = {
        "env_file": str(_env_path),
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }


@lru_cache()
def get_settings() -> Settings:
    return Settings()
