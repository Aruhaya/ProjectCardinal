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
    expression: str | None = None


_SINGLE_ACTION_VERBS = (
    r"rolls?\s+eyes?|sighs?|winks?|smiles?|blushes?|chuckles?|laughs?|grins?|nods?|shrugs?|"
    r"yawns?|giggles?|smirks?|coughs?|groans?|pouts?|gasps?|stares?|waves?|scoffs?|"
    r"glances?|raises?\s+eyebrows?|tilts?\s+head|crosses?\s+arms|facepalms?"
)
_ASTERISK_ACTION_RE = re.compile(
    rf"\*(?:{_SINGLE_ACTION_VERBS})(?:\s+[^*\n]*)?\*|\*[^*\n\s]+(?:\s+[^*\n\s]+)+\*",
    flags=re.IGNORECASE,
)
_BARE_LEAD_TRAIL_ACTION_RE = re.compile(
    rf"(?:^\s*(?:{_SINGLE_ACTION_VERBS})\b[,.:;\s-]*)|(?:\s*\b(?:{_SINGLE_ACTION_VERBS})\s*$)",
    flags=re.IGNORECASE,
)
_PAREN_ACTION_RE = re.compile(
    rf"\(\s*(?:{_SINGLE_ACTION_VERBS})(?:\s+[^)\n]*)?\)",
    flags=re.IGNORECASE,
)


def _map_action_to_expression(action_text: str) -> str | None:
    low = action_text.lower()
    if "roll" in low and "eye" in low:
        return "eye_roll"
    if "sigh" in low:
        return "sigh"
    if "smirk" in low:
        return "smirk"
    if any(w in low for w in ("chuckle", "laugh", "giggle")):
        return "amused"
    if "shrug" in low:
        return "shrug"
    if "blush" in low:
        return "blush"
    if any(w in low for w in ("groan", "scoff", "facepalm")):
        return "annoyed"
    if "wink" in low:
        return "wink"
    if any(w in low for w in ("smile", "grin")):
        return "smile"
    if "nod" in low:
        return "nod"
    if any(w in low for w in ("eyebrow", "glance", "stare")):
        return "curious"
    return None


def extract_and_strip_actions(text: str) -> tuple[str, str | None]:
    """Strip all stage-direction emotes while preserving single-word *vocal stress*
    and returning an optional silent expression tag for avatar hooks."""
    if not text:
        return "", None

    found_expressions: list[str] = []

    def _capture_and_strip(match: re.Match[str]) -> str:
        expr = _map_action_to_expression(match.group(0))
        if expr and expr not in found_expressions:
            found_expressions.append(expr)
        return ""

    cleaned = _ASTERISK_ACTION_RE.sub(_capture_and_strip, text)
    cleaned = _PAREN_ACTION_RE.sub(_capture_and_strip, cleaned)
    cleaned = _BARE_LEAD_TRAIL_ACTION_RE.sub(_capture_and_strip, cleaned)
    cleaned = re.sub(r" {2,}", " ", cleaned).strip()
    return cleaned, (found_expressions[0] if found_expressions else None)


# ── Keyword / heuristic sets ────────────────────────────

_CLOUD_KEYWORDS: set[str] = {
    "analyze", "analyse", "screenshot", "explain code", "search",
    "summarize", "summarise", "translate", "debug", "refactor",
    "review", "diagram", "compare", "research", "plan",
    "write code", "generate code", "help me understand",
}

_ACTION_TOOL_KEYWORDS: set[str] = {
    "diary", "yuidiary", "note in your diary", "remember", "recall",
    "open ", "launch ", "close ", "cpu", "ram", "battery", "gpu",
    "system stats", "active window", "screen", "screenshot",
    "reminder", "remind me", "search file", "find file", "read file",
    "list file", "what time", "current time",
    "whatsapp", "deadline", "deadlines", "planner", "website", "sync",
    "volume", "mute", "clipboard", "tab", "minimize", "maximize", "focus",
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
                model=self.ollama.get_banter_model(),
                reason="Monthly budget exceeded — using local model only.",
            )

        gemini_ready = self._is_gemini_ready()

        # 2. Vision data in context → cloud if available, else local
        if context.get("has_vision") or context.get("image"):
            if gemini_ready:
                deep_model = getattr(settings, "gemini_deep_model", settings.gemini_primary_model)
                return RoutingDecision(
                    target=RouteTarget.CLOUD,
                    model=deep_model,
                    reason="Vision data requires cloud model.",
                )
            return RoutingDecision(
                target=RouteTarget.LOCAL,
                model=settings.ollama_default_model,
                reason="Vision requested without valid Gemini key — local fallback.",
            )

        # 3. Tool calls needed → cloud if available, else verified tool-capable local model
        if context.get("tools") or any(kw in msg_lower for kw in _ACTION_TOOL_KEYWORDS):
            if gemini_ready:
                return RoutingDecision(
                    target=RouteTarget.CLOUD,
                    model=settings.gemini_primary_model,
                    reason="Tool calling routed to cloud model.",
                )
            tool_model = self.ollama.get_verified_tool_model()
            if tool_model:
                return RoutingDecision(
                    target=RouteTarget.LOCAL,
                    model=tool_model,
                    reason="Tool calling routed to verified local tool model.",
                )
            return RoutingDecision(
                target=RouteTarget.LOCAL,
                model=self.ollama.get_banter_model(),
                reason="No cloud key or tool-capable local model — text-only local fallback.",
            )

        # 4. Explicit cloud keywords
        if gemini_ready and any(kw in msg_lower for kw in _CLOUD_KEYWORDS):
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
        if gemini_ready and (word_count > 50 or tech_count >= 3):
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
                model=self.ollama.get_banter_model(),
                reason="Budget at warning level — routing locally.",
            )

        # 7. Simple greeting / chitchat → fast abliterated banter model
        if msg_lower in _LOCAL_GREETINGS or any(
            msg_lower.startswith(g) for g in _LOCAL_GREETINGS
        ):
            return RoutingDecision(
                target=RouteTarget.LOCAL,
                model=self.ollama.get_banter_model(),
                reason="Casual greeting — handled locally by banter model.",
            )

        # 8. Short non-technical message (<20 words) → fast abliterated banter model
        if word_count < 20 and tech_count == 0:
            return RoutingDecision(
                target=RouteTarget.LOCAL,
                model=self.ollama.get_banter_model(),
                reason="Short, simple message — handled locally by banter model.",
            )

        # 9. Default → ALWAYS local abliterated banter model (keep cloud for tools/vision/heavy tech)
        return RoutingDecision(
            target=RouteTarget.LOCAL,
            model=self.ollama.get_banter_model(),
            reason="Default casual/conversational turn routed locally.",
        )

    def _is_gemini_ready(self) -> bool:
        key = (self.gemini.api_key or "").strip()
        return bool(key and not key.startswith("your-") and self.gemini._client is not None)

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
        ctx = dict(context or {})
        is_actionable = any(kw in user_message.lower() for kw in _ACTION_TOOL_KEYWORDS)
        if tools and (is_actionable or ctx.get("tools")):
            ctx["tools"] = True

        decision = await self.route(user_message, ctx)
        logger.info(
            "Routing → %s (%s): %s",
            decision.target.value,
            decision.model,
            decision.reason,
        )

        # Build messages list: ALWAYS inject system prompt first, never dropped by trimming
        clean_history = [m for m in conversation_history if m.get("role") != "system"]
        messages: list[dict] = [{"role": "system", "content": effective_prompt}]
        messages.extend(clean_history)
        messages.append({"role": "user", "content": user_message})

        # ── BLOCKED: fall back to local with a budget warning ──
        if decision.target == RouteTarget.BLOCKED:
            return await self._respond_local(
                messages,
                model=decision.model,
                prefix="⚠️ Budget exceeded — running locally. ",
                system_prompt=effective_prompt,
            )

        # ── LOCAL (Ollama) ──
        if decision.target == RouteTarget.LOCAL:
            use_tools = tools if (is_actionable or ctx.get("tools")) and self.ollama.supports_tools(decision.model) else None
            return await self._respond_local(
                messages,
                model=decision.model,
                tools=use_tools,
                tool_executor=tool_executor,
                system_prompt=effective_prompt,
            )

        # ── CLOUD (Gemini) ──
        return await self._respond_cloud(
            messages,
            tools=tools,
            system_prompt=effective_prompt,
            model=decision.model,
            tool_executor=tool_executor,
        )

    # ── Backend helpers ─────────────────────────────────

    @staticmethod
    def _clean_output(text: str) -> str:
        """Strip <think> blocks, stage-direction roleplay, and raw schema tokens,
        while preserving single/short-span vocal stress *italics*."""
        cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
        cleaned = re.sub(r"\(\s*[A-Z0-9_]{3,}\s*\)", "", cleaned)
        cleaned = re.sub(r"\b(?:GPU_TEMP_C|CPU_TEMP_C|gpu_temp_c|cpu_temp_c|RAM_PERCENT)\b", "", cleaned)
        cleaned, _ = extract_and_strip_actions(cleaned)
        return cleaned

    async def _respond_local(
        self,
        messages: list[dict],
        prefix: str = "",
        model: str | None = None,
        tools: list[dict] | None = None,
        tool_executor: Any | None = None,
        system_prompt: str | None = None,
    ) -> AssistantResponse:
        """Get a response from the local Ollama model (with multi-step tool loop)."""
        executed_tools: list[dict] = []

        if tools and tool_executor and self.ollama.supports_tools(model):
            working_msgs = list(messages)
            for _round in range(4):
                msg_dict = await self.ollama.chat_with_tools(
                    working_msgs, model=model, tools=tools
                )
                if msg_dict is None:
                    text = None
                    break
                tcalls = msg_dict.get("tool_calls") or []
                if not tcalls:
                    raw_text = msg_dict.get("content") or ""
                    _, expr = extract_and_strip_actions(raw_text)
                    text = self._clean_output(raw_text)
                    return AssistantResponse(
                        text=prefix + text,
                        source="local",
                        tool_calls=executed_tools,
                        expression=expr,
                    )
                working_msgs.append(msg_dict)
                for tc in tcalls:
                    fn = tc.get("function", {})
                    fname = fn.get("name", "")
                    args = fn.get("arguments", {})
                    if isinstance(args, str):
                        import json
                        try:
                            args = json.loads(args)
                        except Exception:
                            args = {}
                    res = await tool_executor(fname, args)
                    executed_tools.append({"name": fname, "arguments": args, "result": res})
                    working_msgs.append({
                        "role": "tool",
                        "content": str(res),
                        "name": fname,
                    })
            text = await self.ollama.chat(working_msgs, model=model)
            if not executed_tools:
                logger.error("Anti-hallucination guard: tool-routed request executed 0 tools")
                return AssistantResponse(
                    text=prefix + "Tool execution failed — I couldn't run that action cleanly, so I'm not guessing the result.",
                    source="local",
                    tool_calls=[],
                )
        else:
            if tools:
                logger.error("Anti-hallucination guard: tools requested for non-tool model '%s'", model)
                return AssistantResponse(
                    text=prefix + "Tool execution failed — no tool-capable backend succeeded.",
                    source="local",
                    tool_calls=[],
                )
            text = await self.ollama.chat(messages, model=model, tools=None)

        if text is None:
            # Ollama unreachable — try cloud only if Gemini key is configured
            if not self._is_gemini_ready():
                return AssistantResponse(
                    text=prefix + "Local Ollama server is unavailable and no cloud API key is configured.",
                    source="local",
                )
            logger.warning("Ollama unreachable, falling back to Gemini lite.")
            settings = get_settings()
            response = await self.gemini.chat(
                messages,
                system_prompt=system_prompt or self._system_prompt,
                model=settings.gemini_lite_model,
            )
            _, expr = extract_and_strip_actions(response.text)
            return AssistantResponse(
                text=self._clean_output(response.text),
                source="cloud-fallback",
                tokens_used=response.usage,
                expression=expr,
            )

        _, expr = extract_and_strip_actions(text)
        return AssistantResponse(
            text=prefix + self._clean_output(text),
            source="local",
            tool_calls=executed_tools,
            expression=expr,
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

            _, expr = extract_and_strip_actions(response.text)
            return AssistantResponse(
                text=self._clean_output(response.text),
                source="cloud",
                tool_calls=response.tool_calls,
                tokens_used=response.usage,
                expression=expr,
            )

        except Exception as exc:
            logger.error("Cloud response failed, falling back to local: %s", exc)
            tool_model = self.ollama.get_verified_tool_model() if tools else self.ollama.get_banter_model()
            return await self._respond_local(
                messages,
                model=tool_model,
                tools=tools if (tools and tool_model and self.ollama.supports_tools(tool_model)) else None,
                tool_executor=tool_executor,
                system_prompt=system_prompt,
            )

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
