"""
Intent router — decides whether a user message should be handled locally
(Ollama) or in the cloud (Gemini), based on simple heuristic rules and
the current budget status.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from config.settings import get_settings, PROJECT_ROOT

from brain.ollama_client import OllamaClient
from brain.gemini_client import GeminiClient, GeminiResponse
from brain.budget_tracker import BudgetTracker

logger = logging.getLogger("yui.brain")


# ── Data models ─────────────────────────────────────────


class RouteTarget(str, Enum):
    LOCAL = "local"
    CLOUD = "cloud"
    BLOCKED = "blocked"


@dataclass
class RoutingDecision:
    target: RouteTarget
    model: str
    reason: str


@dataclass
class AssistantResponse:
    text: str
    source: str                           # "local" | "cloud"
    tool_calls: list[dict] = field(default_factory=list)
    tokens_used: dict = field(default_factory=dict)


# ── Keyword / heuristic sets ────────────────────────────

_CLOUD_KEYWORDS: set[str] = {
    "analyze", "analyse", "screenshot", "explain code", "search",
    "summarize", "summarise", "translate", "debug", "refactor",
    "review", "diagram", "compare", "research", "plan",
    "write code", "generate code", "help me understand",
}

_LOCAL_GREETINGS: set[str] = {
    "hi", "hello", "hey", "yo", "sup", "howdy",
    "good morning", "good evening", "good night",
    "thanks", "thank you", "bye", "goodbye", "see ya",
}

_TECHNICAL_TERMS: set[str] = {
    "api", "function", "class", "async", "error", "exception",
    "database", "query", "deploy", "server", "docker",
    "kubernetes", "git", "merge", "branch", "pipeline",
    "algorithm", "regex", "json", "yaml", "config",
    "oauth", "token", "endpoint", "webhook", "cron",
}


# ── Router ──────────────────────────────────────────────


class IntentRouter:
    """Heuristic router that picks a backend for each user turn."""

    def __init__(
        self,
        ollama: OllamaClient,
        gemini: GeminiClient,
        budget: BudgetTracker,
    ) -> None:
        self.ollama = ollama
        self.gemini = gemini
        self.budget = budget
        self._system_prompt = self._load_system_prompt()

    # ── Routing decision ────────────────────────────────

    async def route(
        self, user_message: str, context: dict | None = None
    ) -> RoutingDecision:
        """Classify a message and return a RoutingDecision."""
        context = context or {}
        settings = get_settings()
        msg_lower = user_message.lower().strip()
        word_count = len(user_message.split())

        # 1. Budget hard-block → fall back to local with warning
        if self.budget.should_block():
            return RoutingDecision(
                target=RouteTarget.BLOCKED,
                model=settings.ollama_default_model,
                reason="Monthly budget exceeded — using local model only.",
            )

        # 2. Vision data in context → always cloud
        if context.get("has_vision") or context.get("image"):
            return RoutingDecision(
                target=RouteTarget.CLOUD,
                model=settings.gemini_primary_model,
                reason="Vision data requires cloud model.",
            )

        # 3. Tool calls needed → cloud
        if context.get("tools"):
            return RoutingDecision(
                target=RouteTarget.CLOUD,
                model=settings.gemini_primary_model,
                reason="Tool calling requires cloud model.",
            )

        # 4. Explicit cloud keywords
        if any(kw in msg_lower for kw in _CLOUD_KEYWORDS):
            model = (
                settings.gemini_lite_model
                if self.budget.should_downgrade()
                else settings.gemini_primary_model
            )
            return RoutingDecision(
                target=RouteTarget.CLOUD,
                model=model,
                reason="Message contains cloud-triggering keywords.",
            )

        # 5. Complex message (>50 words or many technical terms)
        tech_count = sum(1 for t in _TECHNICAL_TERMS if t in msg_lower)
        if word_count > 50 or tech_count >= 3:
            model = (
                settings.gemini_lite_model
                if self.budget.should_downgrade()
                else settings.gemini_primary_model
            )
            return RoutingDecision(
                target=RouteTarget.CLOUD,
                model=model,
                reason=f"Complex message ({word_count} words, {tech_count} tech terms).",
            )

        # 6. Budget is in warning zone → prefer local
        if self.budget.should_downgrade():
            return RoutingDecision(
                target=RouteTarget.LOCAL,
                model=settings.ollama_default_model,
                reason="Budget at warning level — routing locally.",
            )

        # 7. Simple greeting / chitchat
        if msg_lower in _LOCAL_GREETINGS or any(
            msg_lower.startswith(g) for g in _LOCAL_GREETINGS
        ):
            return RoutingDecision(
                target=RouteTarget.LOCAL,
                model=settings.ollama_default_model,
                reason="Casual greeting — handled locally.",
            )

        # 8. Short non-technical message (<20 words)
        if word_count < 20 and tech_count == 0:
            return RoutingDecision(
                target=RouteTarget.LOCAL,
                model=settings.ollama_default_model,
                reason="Short, simple message — handled locally.",
            )

        # 9. Default → cloud (better safe than sorry)
        return RoutingDecision(
            target=RouteTarget.CLOUD,
            model=settings.gemini_primary_model,
            reason="Default routing to cloud.",
        )

    # ── Full response pipeline ──────────────────────────

    async def get_response(
        self,
        user_message: str,
        conversation_history: list[dict],
        tools: list[dict] | None = None,
        system_prompt: str | None = None,
        tool_executor: Any | None = None,
        context: dict | None = None,
    ) -> AssistantResponse:
        """Route, call the appropriate backend, and return a response.

        Parameters
        ----------
        tool_executor:
            ``async (name, args) -> dict`` for executing tool calls.
            Required when *tools* is not None.
        context:
            Extra routing hints (``has_vision``, ``image``, etc.).
        """
        effective_prompt = system_prompt or self._system_prompt
        ctx = context or {}
        if tools:
            ctx["tools"] = True

        decision = await self.route(user_message, ctx)
        logger.info(
            "Routing → %s (%s): %s",
            decision.target.value,
            decision.model,
            decision.reason,
        )

        # Build messages list including history
        messages = list(conversation_history)
        messages.append({"role": "user", "content": user_message})

        # ── BLOCKED: fall back to local with a budget warning ──
        if decision.target == RouteTarget.BLOCKED:
            return await self._respond_local(
                messages,
                prefix="⚠️ Budget exceeded — running locally. ",
            )

        # ── LOCAL (Ollama) ──
        if decision.target == RouteTarget.LOCAL:
            return await self._respond_local(messages)

        # ── CLOUD (Gemini) ──
        return await self._respond_cloud(
            messages,
            tools=tools,
            system_prompt=effective_prompt,
            model=decision.model,
            tool_executor=tool_executor,
        )

    # ── Backend helpers ─────────────────────────────────

    async def _respond_local(
        self, messages: list[dict], prefix: str = ""
    ) -> AssistantResponse:
        """Get a response from the local Ollama model."""
        text = await self.ollama.chat(messages)

        if text is None:
            # Ollama unreachable — try cloud as last resort
            logger.warning("Ollama unreachable, falling back to Gemini lite.")
            settings = get_settings()
            response = await self.gemini.chat(
                messages,
                system_prompt=self._system_prompt,
                model=settings.gemini_lite_model,
            )
            return AssistantResponse(
                text=response.text,
                source="cloud-fallback",
                tokens_used=response.usage,
            )

        return AssistantResponse(
            text=prefix + text,
            source="local",
        )

    async def _respond_cloud(
        self,
        messages: list[dict],
        tools: list[dict] | None,
        system_prompt: str,
        model: str,
        tool_executor: Any | None = None,
    ) -> AssistantResponse:
        """Get a response from the Gemini cloud model."""
        try:
            if tools and tool_executor:
                response = await self.gemini.chat_with_tool_loop(
                    messages=messages,
                    tools=tools,
                    tool_executor=tool_executor,
                    system_prompt=system_prompt,
                    model=model,
                )
            else:
                response = await self.gemini.chat(
                    messages=messages,
                    tools=tools,
                    system_prompt=system_prompt,
                    model=model,
                )

            return AssistantResponse(
                text=response.text,
                source="cloud",
                tool_calls=response.tool_calls,
                tokens_used=response.usage,
            )

        except Exception as exc:
            logger.error("Cloud response failed, falling back to local: %s", exc)
            return await self._respond_local(messages, prefix="⚠️ Cloud error — ")

    # ── System prompt loader ────────────────────────────

    @staticmethod
    def _load_system_prompt() -> str:
        """Load the system prompt from ``config/system_prompt.txt``."""
        prompt_path = PROJECT_ROOT / "config" / "system_prompt.txt"
        try:
            return prompt_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            logger.warning("System prompt file not found at %s", prompt_path)
            return "You are Yui, a helpful AI assistant."
