"""
Async wrapper around the Google Gemini Interactions API (``google-genai`` SDK).

Provides chat, tool-calling, vision, and streaming — all wired to the
BudgetTracker so every request is metered.
"""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator

from google import genai

from config.settings import get_settings

logger = logging.getLogger("yui.brain")


# ── Response dataclass ──────────────────────────────────


@dataclass
class GeminiResponse:
    """Structured result from a Gemini Interactions API call."""

    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    interaction_id: str = ""


# ── Client ──────────────────────────────────────────────


class GeminiClient:
    """High-level async interface to the Gemini cloud models."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        budget_tracker: Any | None = None,
    ) -> None:
        settings = get_settings()
        self.api_key = api_key if api_key is not None else settings.gemini_api_key
        self.model = model or settings.gemini_primary_model
        self.budget_tracker = budget_tracker
        self.last_ok: bool | None = None
        self.last_error: str | None = None

        if self.api_key and not self.api_key.startswith("your-"):
            # Clear conflicting GOOGLE_API_KEY only if it would shadow GEMINI_API_KEY
            self._client = genai.Client(
                api_key=self.api_key,
                http_options={"timeout": 10000},
            )
        else:
            self._client = None
            logger.warning("GEMINI_API_KEY not set — Gemini cloud client disabled")

    # ── Main chat endpoint ──────────────────────────────

    async def chat(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        system_prompt: str = "",
        model: str | None = None,
    ) -> GeminiResponse:
        """Send a chat request via the Interactions API.

        Parameters
        ----------
        messages:
            Conversation history.  The *last* user message is used as
            ``input``; earlier turns are encoded for context.
        tools:
            Optional list of function declarations for tool calling.
        system_prompt:
            Instruction prepended to every interaction.
        model:
            Override the default model for this request.

        Returns
        -------
        GeminiResponse with text, tool_calls, usage and interaction_id.
        """
        import asyncio
        settings = get_settings()
        target_model = model or self.model
        if self._client is None:
            raise RuntimeError("GEMINI_API_KEY not configured")

        # Build the input text from the latest user message
        user_input = self._extract_user_input(messages)

        candidates = [target_model]
        if target_model != settings.gemini_lite_model:
            candidates.append(settings.gemini_lite_model)

        last_exc: Exception | None = None
        for candidate in candidates:
            try:
                kwargs: dict[str, Any] = {
                    "model": candidate,
                    "input": user_input,
                    "generation_config": {"thinking_level": "low"},
                }
                if system_prompt:
                    kwargs["system_instruction"] = system_prompt
                if tools:
                    kwargs["tools"] = tools

                interaction = await asyncio.to_thread(
                    self._client.interactions.create, **kwargs
                )
                response = self._parse_interaction(interaction)
                self._track_usage(candidate, response.usage)
                self.last_ok = True
                self.last_error = None
                return response
            except Exception as exc:
                last_exc = exc
                self.last_ok = False
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.warning("Gemini chat failed (model=%s): %s", candidate, exc)

        raise RuntimeError(f"Gemini cloud unavailable: {last_exc}")

    # ── Tool-call loop ──────────────────────────────────

    async def chat_with_tool_loop(
        self,
        messages: list[dict],
        tools: list[dict],
        tool_executor: Any,
        system_prompt: str = "",
        model: str | None = None,
        max_rounds: int = 5,
    ) -> GeminiResponse:
        """Run the full tool-call loop until the model returns text.

        Parameters
        ----------
        tool_executor:
            Callable ``async (name, arguments) -> result_dict`` that
            executes a tool and returns its JSON-serialisable output.
        max_rounds:
            Safety limit on function-call round-trips.
        """
        import asyncio
        import json
        settings = get_settings()
        if self._client is None:
            raise RuntimeError("GEMINI_API_KEY not configured")

        target_model = model or self.model
        user_input = self._extract_user_input(messages)
        candidates = [target_model]
        if target_model != settings.gemini_lite_model:
            candidates.append(settings.gemini_lite_model)

        last_exc: Exception | None = None
        for candidate in candidates:
            try:
                kwargs: dict[str, Any] = {
                    "model": candidate,
                    "input": user_input,
                    "generation_config": {"thinking_level": "low"},
                }
                if system_prompt:
                    kwargs["system_instruction"] = system_prompt
                if tools:
                    kwargs["tools"] = tools

                interaction = await asyncio.to_thread(
                    self._client.interactions.create, **kwargs
                )
                response = self._parse_interaction(interaction)
                self._track_usage(candidate, response.usage)

                rounds = 0
                while response.tool_calls and rounds < max_rounds:
                    rounds += 1
                    function_results = []
                    for tc in response.tool_calls:
                        result = await tool_executor(tc["name"], tc["arguments"])
                        res_str = (
                            result if isinstance(result, str) else json.dumps(result, default=str)
                        )
                        function_results.append(
                            {
                                "type": "function_result",
                                "call_id": tc["id"],
                                "name": tc["name"],
                                "result": res_str,
                            }
                        )

                    followup_kwargs: dict[str, Any] = {
                        "model": candidate,
                        "input": function_results,
                        "previous_interaction_id": response.interaction_id,
                        "generation_config": {"thinking_level": "low"},
                    }
                    if system_prompt:
                        followup_kwargs["system_instruction"] = system_prompt
                    if tools:
                        followup_kwargs["tools"] = tools

                    interaction = await asyncio.to_thread(
                        self._client.interactions.create, **followup_kwargs
                    )
                    response = self._parse_interaction(interaction)
                    self._track_usage(candidate, response.usage)

                self.last_ok = True
                self.last_error = None
                return response

            except Exception as exc:
                last_exc = exc
                self.last_ok = False
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.warning("Gemini tool loop failed (model=%s): %s", candidate, exc)

        raise RuntimeError(f"Gemini tool loop unavailable: {last_exc}")

    # ── Streaming ───────────────────────────────────────

    async def stream_chat(
        self,
        messages: list[dict],
        system_prompt: str = "",
        model: str | None = None,
    ) -> AsyncGenerator[str, None]:
        """Yield text deltas from a streaming interaction."""
        target_model = model or self.model
        user_input = self._extract_user_input(messages)

        try:
            kwargs: dict[str, Any] = {
                "model": target_model,
                "input": user_input,
                "stream": True,
            }
            if system_prompt:
                kwargs["system_instruction"] = system_prompt

            stream = self._client.interactions.create(**kwargs)

            total_text = ""
            for event in stream:
                if hasattr(event, "delta") and event.delta:
                    total_text += event.delta
                    yield event.delta

        except Exception as exc:
            logger.error("Gemini stream failed: %s", exc)
            yield f"\n[Stream error: {exc}]"

    # ── Vision ──────────────────────────────────────────

    async def chat_with_vision(
        self,
        messages: list[dict],
        image_b64: str,
        mime_type: str = "image/png",
        system_prompt: str = "",
        model: str | None = None,
    ) -> str:
        """Send a screenshot / image for visual analysis.

        The image is included as inline data alongside the text prompt.
        """
        target_model = model or self.model
        user_text = self._extract_user_input(messages)

        try:
            # Build multimodal input
            image_bytes = base64.b64decode(image_b64)
            multimodal_input = [
                user_text,
                {
                    "type": "image",
                    "data": image_bytes,
                    "mime_type": mime_type,
                },
            ]

            interaction = self._client.interactions.create(
                model=target_model,
                input=multimodal_input,
                system_instruction=system_prompt or "Analyze this image.",
            )

            response = self._parse_interaction(interaction)
            self._track_usage(target_model, response.usage)
            return response.text

        except Exception as exc:
            logger.error("Gemini vision failed: %s", exc)
            return f"Vision analysis error: {exc}"

    # ── Internal helpers ────────────────────────────────

    @staticmethod
    def _extract_user_input(messages: list[dict]) -> str:
        """Pull the last user message text from the conversation list."""
        for msg in reversed(messages):
            if msg.get("role") == "user":
                return msg.get("content", "")
        return ""

    @staticmethod
    def _parse_interaction(interaction: Any) -> GeminiResponse:
        """Convert a raw Interaction object into a GeminiResponse."""
        text = getattr(interaction, "output_text", "") or ""
        tool_calls: list[dict] = []
        usage_dict: dict = {}
        interaction_id = getattr(interaction, "id", "") or ""

        # Extract tool calls from steps
        steps = getattr(interaction, "steps", []) or []
        for step in steps:
            step_type = getattr(step, "type", None)
            if step_type == "function_call":
                tool_calls.append(
                    {
                        "id": getattr(step, "id", ""),
                        "name": getattr(step, "name", ""),
                        "arguments": getattr(step, "arguments", {}),
                    }
                )

        # Extract usage
        raw_usage = getattr(interaction, "usage", None)
        if raw_usage:
            usage_dict = {
                "input_tokens": getattr(raw_usage, "input_tokens", 0),
                "output_tokens": getattr(raw_usage, "output_tokens", 0),
                "total_tokens": getattr(raw_usage, "total_tokens", 0),
            }

        return GeminiResponse(
            text=text,
            tool_calls=tool_calls,
            usage=usage_dict,
            interaction_id=interaction_id,
        )

    def _track_usage(self, model: str, usage: dict) -> None:
        """Report token usage to the budget tracker if one is attached."""
        if not self.budget_tracker or not usage:
            return
        input_tokens = usage.get("input_tokens", 0)
        output_tokens = usage.get("output_tokens", 0)
        if input_tokens or output_tokens:
            try:
                self.budget_tracker.record_usage(model, input_tokens, output_tokens)
            except Exception as exc:
                logger.warning("Budget tracking error: %s", exc)
