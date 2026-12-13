"""
Async wrapper around the local Ollama server.

Enforces capability-safe tool calls (never passes `tools` to models marked
`supports_tools: false` in `data/model_capabilities.json`) and caps `num_ctx`
so 8B-9B models fit comfortably inside 8GB VRAM.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, AsyncGenerator, Union

import ollama

from config.settings import PROJECT_ROOT, get_settings

logger = logging.getLogger("yui.brain")

_CAPABILITIES_PATH = PROJECT_ROOT / "data" / "model_capabilities.json"


def load_model_capabilities(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load cached model capabilities keyed by model name."""
    target = path or _CAPABILITIES_PATH
    if not target.exists():
        return {}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        return {m["name"]: m for m in raw.get("models", []) if "name" in m}
    except Exception as exc:
        logger.warning("Failed to read model capabilities cache: %s", exc)
        return {}


class OllamaClient:
    """Thin async facade over the ``ollama`` Python package."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        num_ctx: int | None = None,
    ) -> None:
        settings = get_settings()
        self.base_url = base_url or settings.ollama_base_url
        self.model = model or settings.ollama_default_model
        self.num_ctx = num_ctx or getattr(settings, "ollama_num_ctx", 8192)
        self._client = ollama.AsyncClient(host=self.base_url)

    def supports_tools(self, model: str | None = None) -> bool:
        """Return True only if cached capabilities explicitly verify tool support."""
        target = model or self.model
        caps = load_model_capabilities()
        entry = caps.get(target)
        return bool(entry and entry.get("supports_tools") is True)

    def get_verified_tool_model(self) -> str | None:
        """Return the fastest/preferred local model verified for tool calling."""
        caps = load_model_capabilities()
        if not caps:
            return None
        preferred_order = (
            "granite4.1:8B",
            "chatgpt1/qwythos-9b-claude-mythos-5-1m-abliterated:latest",
            self.model,
        )
        for candidate in preferred_order:
            entry = caps.get(candidate)
            if entry and entry.get("supports_tools") is True and entry.get("generation_ok") is True:
                return candidate
        # Fallback to fastest verified tool-capable model
        verified = [
            entry for entry in caps.values()
            if entry.get("supports_tools") is True and entry.get("generation_ok") is True
        ]
        if verified:
            verified.sort(key=lambda e: float(e.get("tok_per_s") or 0.0), reverse=True)
            return verified[0]["name"]
        return None

    def get_banter_model(self) -> str:
        """Return the fastest verified abliterated/banter model, or fastest remaining."""
        settings = get_settings()
        caps = load_model_capabilities()
        primary = getattr(
            settings,
            "ollama_banter_model",
            "richardyoung/llama-3.1-8b-instruct-abliterated:latest",
        )
        fallback = getattr(
            settings,
            "ollama_banter_fallback_model",
            "llama3.1:8B",
        )
        for candidate in (primary, fallback):
            entry = caps.get(candidate)
            if entry and entry.get("generation_ok") is True:
                return candidate
        # Otherwise pick fastest available model
        ok_models = [e for e in caps.values() if e.get("generation_ok") is True]
        if ok_models:
            ok_models.sort(key=lambda e: float(e.get("tok_per_s") or 0.0), reverse=True)
            return ok_models[0]["name"]
        return self.model

    # ── Health check ────────────────────────────────────

    async def is_available(self) -> bool:
        """Ping the Ollama server. Returns *False* on any connection error."""
        try:
            await self._client.list()
            return True
        except Exception as exc:
            logger.warning("Ollama server unavailable at %s: %s", self.base_url, exc)
            return False

    # ── Chat ────────────────────────────────────────────

    async def chat(
        self,
        messages: list[dict],
        stream: bool = False,
        model: str | None = None,
        tools: list[dict] | None = None,
    ) -> Union[str, AsyncGenerator[str, None], None]:
        """Send a chat completion request.

        Never passes ``tools`` to a model that is not verified as
        ``supports_tools: true`` in ``data/model_capabilities.json``.
        """
        target_model = model or self.model
        options = {
            "num_ctx": self.num_ctx,
            "temperature": 0.85,
            "top_p": 0.92,
            "repeat_penalty": 1.12,
        }

        kwargs: dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "options": options,
        }
        if tools:
            if self.supports_tools(target_model):
                kwargs["tools"] = tools
            else:
                logger.warning(
                    "Stripped tools payload for model '%s' (supports_tools=false)",
                    target_model,
                )

        try:
            if stream:
                return self._stream_chat(messages, target_model, options)

            response = await self._client.chat(**kwargs)
            return response["message"]["content"]

        except Exception as exc:
            logger.warning(
                "Ollama chat failed (model=%s): %s", target_model, exc
            )
            return None

    async def _stream_chat(
        self, messages: list[dict], model: str, options: dict[str, Any]
    ) -> AsyncGenerator[str, None]:
        """Internal streaming helper."""
        try:
            stream = await self._client.chat(
                model=model,
                messages=messages,
                options=options,
                stream=True,
            )
            async for chunk in stream:
                token = chunk["message"]["content"]
                if token:
                    yield token
        except Exception as exc:
            logger.warning("Ollama stream error (model=%s): %s", model, exc)

    async def chat_with_tools(
        self,
        messages: list[dict],
        model: str | None = None,
        tools: list[dict] | None = None,
    ) -> dict[str, Any] | None:
        """Send a chat request and return the raw ``message`` dict (content + tool_calls)."""
        target_model = model or self.model
        options = {
            "num_ctx": self.num_ctx,
            "temperature": 0.85,
            "top_p": 0.92,
            "repeat_penalty": 1.12,
        }
        kwargs: dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "options": options,
        }
        if tools and self.supports_tools(target_model):
            # Convert Gemini flat declaration to Ollama tool schema if needed
            ollama_tools = []
            for t in tools:
                if "function" in t:
                    ollama_tools.append(t)
                else:
                    ollama_tools.append({
                        "type": "function",
                        "function": {
                            "name": t["name"],
                            "description": t.get("description", ""),
                            "parameters": t.get("parameters", {"type": "object", "properties": {}}),
                        },
                    })
            kwargs["tools"] = ollama_tools
        try:
            response = await self._client.chat(**kwargs)
            return dict(response["message"])
        except Exception as exc:
            logger.warning("Ollama chat_with_tools failed (model=%s): %s", target_model, exc)
            return None

    # ── Convenience ─────────────────────────────────────

    async def generate(self, prompt: str, model: str | None = None) -> str | None:
        """One-shot generation without chat history."""
        return await self.chat(
            messages=[{"role": "user", "content": prompt}],
            model=model,
        )
