"""
Async wrapper around the local Ollama server.

Falls back gracefully (returns None) when the server is unreachable,
so the IntentRouter can reroute to Gemini automatically.
"""

from __future__ import annotations

import logging
from typing import AsyncGenerator, Union

import ollama

from config.settings import get_settings

logger = logging.getLogger("yui.brain")


class OllamaClient:
    """Thin async facade over the ``ollama`` Python package."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
    ) -> None:
        settings = get_settings()
        self.base_url = base_url or settings.ollama_base_url
        self.model = model or settings.ollama_default_model
        self._client = ollama.AsyncClient(host=self.base_url)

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
    ) -> Union[str, AsyncGenerator[str, None], None]:
        """Send a chat completion request.

        Parameters
        ----------
        messages:
            OpenAI-style ``[{"role": ..., "content": ...}]`` list.
        stream:
            When *True*, return an async generator that yields text chunks.
        model:
            Override the default model for this single request.

        Returns
        -------
        ``str`` (non-streaming), ``AsyncGenerator[str, None]`` (streaming),
        or ``None`` if the server is unreachable.
        """
        target_model = model or self.model

        try:
            if stream:
                return self._stream_chat(messages, target_model)

            response = await self._client.chat(
                model=target_model,
                messages=messages,
            )
            return response["message"]["content"]

        except Exception as exc:
            logger.warning(
                "Ollama chat failed (model=%s): %s", target_model, exc
            )
            return None

    async def _stream_chat(
        self, messages: list[dict], model: str
    ) -> AsyncGenerator[str, None]:
        """Internal streaming helper."""
        try:
            stream = await self._client.chat(
                model=model,
                messages=messages,
                stream=True,
            )
            async for chunk in stream:
                token = chunk["message"]["content"]
                if token:
                    yield token
        except Exception as exc:
            logger.warning("Ollama stream error (model=%s): %s", model, exc)

    # ── Convenience ─────────────────────────────────────

    async def generate(self, prompt: str, model: str | None = None) -> str | None:
        """One-shot generation without chat history."""
        return await self.chat(
            messages=[{"role": "user", "content": prompt}],
            model=model,
        )
