"""
Orchestrator — the central brain of Project Yui.

Wires audio → brain → memory → tools into a single JARVIS-style loop.
Every subsystem is imported defensively: if a dependency is missing the
server starts in *degraded* mode (text-only, no memory, etc.) rather
than crashing.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from config.settings import get_settings, PROJECT_ROOT
from config.constants import (
    APP_VERSION,
    WORKING_CONTEXT_TURNS,
    EPISODIC_WINDOW_DAYS,
    SEMANTIC_TOP_K,
    TIER_CONFIRM,
    STATE_IDLE,
    STATE_THINKING,
    STATE_SPEAKING,
    WS_MSG_STATE_CHANGE,
    WS_MSG_TOOL_REQUEST,
    WS_MSG_TOOL_RESULT,
)

logger = logging.getLogger("yui.backend.orchestrator")


# ── Lightweight response container ──────────────────────

@dataclass
class OrchestratorResponse:
    """What *process_message* hands back to the caller."""
    text: str
    source: str = "ollama"  # "ollama" | "gemini"


# ── Subsystem stubs (used when real import fails) ───────

class _Unavailable:
    """Placeholder for a subsystem that failed to import."""

    def __init__(self, name: str, error: str) -> None:
        self._name = name
        self._error = error

    def __repr__(self) -> str:
        return f"<{self._name} unavailable: {self._error}>"

    def __bool__(self) -> bool:
        return False


# ── Orchestrator ────────────────────────────────────────

class Orchestrator:
    """Central coordinator that owns every subsystem reference.

    Usage::

        orch = Orchestrator()
        await orch.startup()
        response = await orch.process_message("Hello!", "sess-1", ws_list)
        await orch.shutdown()
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._boot_time = time.time()
        self._system_prompt: str = ""

        # ── Subsystem handles (populated in startup) ────
        self.audio_manager: Any = None
        self.intent_router: Any = None
        self.ollama_client: Any = None
        self.gemini_client: Any = None
        self.budget_tracker: Any = None
        self.conversation_manager: Any = None
        self.memory_retriever: Any = None
        self.vector_store: Any = None
        self.chat_store: Any = None
        self.tool_registry: Any = None
        self.confirmation_gate: Any = None

        # Pending tool confirmations (request_id → asyncio.Future)
        self._pending_confirmations: Dict[str, asyncio.Future] = {}

    # ── Lifecycle ───────────────────────────────────────

    async def startup(self) -> None:
        """Initialise every subsystem.  Import errors are caught per-subsystem
        so the server **always** boots."""
        logger.info("Orchestrator starting up …")

        # -- Load system prompt -------------------------
        prompt_path = PROJECT_ROOT / "config" / "system_prompt.txt"
        try:
            self._system_prompt = prompt_path.read_text(encoding="utf-8")
            logger.info("System prompt loaded (%d chars)", len(self._system_prompt))
        except FileNotFoundError:
            logger.warning("system_prompt.txt not found — using empty prompt")

        # -- Audio --------------------------------------
        try:
            from audio.audio_manager import AudioManager
            self.audio_manager = AudioManager()
            await self.audio_manager.start()
            self.audio_manager.on_utterance(self._on_voice_utterance)
            logger.info("✓ AudioManager ready")
        except Exception as exc:
            self.audio_manager = _Unavailable("AudioManager", str(exc))
            logger.warning("✗ AudioManager unavailable: %s", exc)

        # -- Brain: Ollama ------------------------------
        try:
            from brain.ollama_client import OllamaClient
            self.ollama_client = OllamaClient()
            logger.info("✓ OllamaClient ready")
        except Exception as exc:
            self.ollama_client = _Unavailable("OllamaClient", str(exc))
            logger.warning("✗ OllamaClient unavailable: %s", exc)

        # -- Brain: Gemini ------------------------------
        try:
            from brain.gemini_client import GeminiClient
            self.gemini_client = GeminiClient()
            logger.info("✓ GeminiClient ready")
        except Exception as exc:
            self.gemini_client = _Unavailable("GeminiClient", str(exc))
            logger.warning("✗ GeminiClient unavailable: %s", exc)

        # -- Brain: Intent Router -----------------------
        try:
            from brain.router import IntentRouter
            self.intent_router = IntentRouter(
                ollama=self.ollama_client if self.ollama_client else None,
                gemini=self.gemini_client if self.gemini_client else None,
                budget=self.budget_tracker,  # may be None, set below
            )
            logger.info("✓ IntentRouter ready")
        except Exception as exc:
            self.intent_router = _Unavailable("IntentRouter", str(exc))
            logger.warning("✗ IntentRouter unavailable: %s", exc)

        # -- Brain: Budget Tracker ----------------------
        try:
            from brain.budget_tracker import BudgetTracker
            self.budget_tracker = BudgetTracker()
            # Wire budget into router if router loaded first
            if self.intent_router and not isinstance(self.intent_router, _Unavailable):
                self.intent_router.budget = self.budget_tracker
            logger.info("✓ BudgetTracker ready")
        except Exception as exc:
            self.budget_tracker = _Unavailable("BudgetTracker", str(exc))
            logger.warning("✗ BudgetTracker unavailable: %s", exc)

        # -- Brain: Conversation Manager ----------------
        try:
            from brain.conversation import ConversationManager
            self.conversation_manager = ConversationManager()
            logger.info("✓ ConversationManager ready")
        except Exception as exc:
            self.conversation_manager = _Unavailable("ConversationManager", str(exc))
            logger.warning("✗ ConversationManager unavailable: %s", exc)

        # -- Memory: Vector Store -----------------------
        try:
            from memory.vector_store import VectorStore
            self.vector_store = VectorStore()
            logger.info("✓ VectorStore ready")
        except Exception as exc:
            self.vector_store = _Unavailable("VectorStore", str(exc))
            logger.warning("✗ VectorStore unavailable: %s", exc)

        # -- Memory: Chat Store -------------------------
        try:
            from memory.chat_store import ChatStore
            self.chat_store = ChatStore()
            logger.info("✓ ChatStore ready")
        except Exception as exc:
            self.chat_store = _Unavailable("ChatStore", str(exc))
            logger.warning("✗ ChatStore unavailable: %s", exc)

        # -- Memory: Retriever --------------------------
        try:
            from memory.retriever import MemoryRetriever
            self.memory_retriever = MemoryRetriever(
                vector_store=self.vector_store if self.vector_store else None,
                chat_store=self.chat_store if self.chat_store else None,
            )
            logger.info("✓ MemoryRetriever ready")
        except Exception as exc:
            self.memory_retriever = _Unavailable("MemoryRetriever", str(exc))
            logger.warning("✗ MemoryRetriever unavailable: %s", exc)

        # -- Tools: Registry ----------------------------
        try:
            from tools.registry import ToolRegistry
            self.tool_registry = ToolRegistry()
            logger.info("✓ ToolRegistry ready (%d tools)", len(self.tool_registry))
        except Exception as exc:
            self.tool_registry = _Unavailable("ToolRegistry", str(exc))
            logger.warning("✗ ToolRegistry unavailable: %s", exc)

        # -- Tools: Confirmation Gate -------------------
        try:
            from tools.confirmation import ConfirmationGate
            self.confirmation_gate = ConfirmationGate()
            logger.info("✓ ConfirmationGate ready")
        except Exception as exc:
            self.confirmation_gate = _Unavailable("ConfirmationGate", str(exc))
            logger.warning("✗ ConfirmationGate unavailable: %s", exc)

        elapsed = time.time() - self._boot_time
        logger.info(
            "Orchestrator startup complete in %.2fs — subsystems: %s",
            elapsed,
            self._subsystem_summary(),
        )

    async def shutdown(self) -> None:
        """Gracefully tear down subsystems."""
        logger.info("Orchestrator shutting down …")

        if self.audio_manager and not isinstance(self.audio_manager, _Unavailable):
            try:
                await self.audio_manager.stop()
            except Exception:
                logger.exception("Error stopping AudioManager")

        if self.chat_store and not isinstance(self.chat_store, _Unavailable):
            try:
                await self.chat_store.close()
            except Exception:
                logger.exception("Error closing ChatStore")

        if self.vector_store and not isinstance(self.vector_store, _Unavailable):
            try:
                await self.vector_store.close()
            except Exception:
                logger.exception("Error closing VectorStore")

        # Cancel any pending confirmation futures
        for fut in self._pending_confirmations.values():
            if not fut.done():
                fut.cancel()
        self._pending_confirmations.clear()

        logger.info("Orchestrator shutdown complete")

    # ── Core message processing ─────────────────────────

    async def process_message(
        self,
        user_text: str,
        session_id: str = "default",
        ws_clients: Optional[list] = None,
    ) -> OrchestratorResponse:
        """Main JARVIS loop:
        text → memory context → LLM → (tool calls?) → response.
        """
        ws_clients = ws_clients or []

        # 1. Broadcast "thinking" state
        await self._broadcast_state(STATE_THINKING, ws_clients)

        # 2. Save user message to chat store
        if self.chat_store and not isinstance(self.chat_store, _Unavailable):
            try:
                await self.chat_store.save_message(session_id, "user", user_text)
            except Exception:
                logger.exception("Failed to save user message")

        # 3. Retrieve memory context
        memory_context = await self._gather_memory_context(user_text, session_id)

        # 4. Build conversation history
        history = await self._get_conversation_history(session_id)

        # 5. Build full prompt
        full_prompt = self._build_prompt(memory_context, history, user_text)

        # 6. Route through intent router → get response
        response_text = ""
        source = "ollama"
        try:
            if self.intent_router and not isinstance(self.intent_router, _Unavailable):
                result = await self.intent_router.route(
                    prompt=full_prompt,
                    tools=self._get_tool_definitions(),
                )
                response_text = result.text
                source = result.source

                # 7. Handle tool calls if present
                if result.tool_calls:
                    response_text, source = await self._execute_tool_loop(
                        result, full_prompt, session_id, ws_clients
                    )
            elif self.ollama_client and not isinstance(self.ollama_client, _Unavailable):
                # Fallback: direct Ollama call
                response_text = await self.ollama_client.generate(full_prompt)
                source = "ollama"
            else:
                response_text = (
                    "I'm sorry, but none of my language backends are available "
                    "right now. Please check that Ollama is running."
                )
                source = "system"
        except Exception as exc:
            logger.exception("LLM routing error — attempting fallback")
            response_text = await self._fallback_response(full_prompt, exc)
            source = "ollama"

        # 8. Save assistant response
        if self.chat_store and not isinstance(self.chat_store, _Unavailable):
            try:
                await self.chat_store.save_message(session_id, "assistant", response_text)
            except Exception:
                logger.exception("Failed to save assistant message")

        # 9. Periodically extract facts
        asyncio.create_task(self._maybe_extract_facts(session_id))

        # 10. Broadcast "idle" state
        await self._broadcast_state(STATE_IDLE, ws_clients)

        return OrchestratorResponse(text=response_text, source=source)

    # ── Voice pipeline ──────────────────────────────────

    async def process_voice(
        self,
        audio_data: Any,
        session_id: str = "default",
        ws_clients: Optional[list] = None,
    ) -> str:
        """STT → process_message → TTS → stream audio to clients."""
        ws_clients = ws_clients or []

        # 1. Speech-to-text
        text = ""
        if self.audio_manager and not isinstance(self.audio_manager, _Unavailable):
            try:
                from audio.stt import transcribe
                text = transcribe(audio_data)
            except Exception:
                logger.exception("STT failed")
                return "Sorry, I couldn't understand the audio."

        if not text:
            return ""

        # 2. Process as text
        response = await self.process_message(text, session_id, ws_clients)

        # 3. TTS → stream audio chunks to clients
        if self.audio_manager and not isinstance(self.audio_manager, _Unavailable):
            try:
                await self.audio_manager.speak(response.text)
            except Exception:
                logger.exception("TTS playback failed")

        return response.text

    async def _on_voice_utterance(self, text: str) -> None:
        """Callback from AudioManager when a voice utterance is transcribed."""
        from backend.routes.ws import connected_clients, broadcast
        from config.constants import WS_MSG_ASSISTANT_TEXT

        ws_list = connected_clients()
        response = await self.process_message(text, "voice", ws_list)

        # Broadcast the response to all WS clients
        await broadcast({
            "type": WS_MSG_ASSISTANT_TEXT,
            "text": response.text,
            "source": response.source,
        })

        # Speak the response
        if self.audio_manager and not isinstance(self.audio_manager, _Unavailable):
            try:
                await self.audio_manager.speak(response.text)
            except Exception:
                logger.exception("TTS playback failed for voice response")

    # ── Tool handling ───────────────────────────────────

    async def handle_tool_confirmation(self, request_id: str, approved: bool) -> None:
        """Called when a user approves/denies a Tier-2 tool execution."""
        future = self._pending_confirmations.pop(request_id, None)
        if future and not future.done():
            future.set_result(approved)
            logger.info("Tool %s %s by user", request_id, "approved" if approved else "denied")

    async def _execute_tool_loop(
        self,
        router_result: Any,
        full_prompt: str,
        session_id: str,
        ws_clients: list,
    ) -> tuple[str, str]:
        """Execute tool calls, handling Tier-2 confirmation gate, then loop
        back to get a final natural-language response."""
        all_tool_results = []

        for tool_call in router_result.tool_calls:
            tool_name = tool_call.get("name", "")
            tool_args = tool_call.get("arguments", {})
            request_id = tool_call.get("id", "")

            # Look up tool metadata
            tool_meta = None
            if self.tool_registry and not isinstance(self.tool_registry, _Unavailable):
                tool_meta = self.tool_registry.get(tool_name)

            # Tier-2 confirmation gate
            if tool_meta and getattr(tool_meta, "tier", 1) >= TIER_CONFIRM:
                # Ask user for confirmation via WebSocket
                await self._broadcast(ws_clients, {
                    "type": WS_MSG_TOOL_REQUEST,
                    "request_id": request_id,
                    "tool_name": tool_name,
                    "description": getattr(tool_meta, "description", ""),
                    "arguments": tool_args,
                })

                # Wait for user response
                loop = asyncio.get_running_loop()
                future: asyncio.Future[bool] = loop.create_future()
                self._pending_confirmations[request_id] = future

                try:
                    approved = await asyncio.wait_for(future, timeout=120.0)
                except asyncio.TimeoutError:
                    approved = False
                    logger.warning("Tool confirmation timed out for %s", request_id)

                if not approved:
                    all_tool_results.append({
                        "id": request_id,
                        "name": tool_name,
                        "success": False,
                        "data": "User denied execution.",
                    })
                    # Broadcast denial
                    await self._broadcast(ws_clients, {
                        "type": WS_MSG_TOOL_RESULT,
                        "request_id": request_id,
                        "success": False,
                        "data": "Denied by user",
                    })
                    continue

            # Execute the tool
            try:
                if self.tool_registry and not isinstance(self.tool_registry, _Unavailable):
                    result = await self.tool_registry.execute(tool_name, tool_args)
                    all_tool_results.append({
                        "id": request_id,
                        "name": tool_name,
                        "success": True,
                        "data": result,
                    })
                else:
                    all_tool_results.append({
                        "id": request_id,
                        "name": tool_name,
                        "success": False,
                        "data": "Tool registry unavailable",
                    })
            except Exception as exc:
                logger.exception("Tool execution error: %s", tool_name)
                all_tool_results.append({
                    "id": request_id,
                    "name": tool_name,
                    "success": False,
                    "data": str(exc),
                })

            # Broadcast result to WS clients
            await self._broadcast(ws_clients, {
                "type": WS_MSG_TOOL_RESULT,
                "request_id": request_id,
                "success": all_tool_results[-1]["success"],
                "data": all_tool_results[-1]["data"],
            })

        # Loop back to LLM with tool results for final response
        try:
            if self.intent_router and not isinstance(self.intent_router, _Unavailable):
                final = await self.intent_router.followup(
                    prompt=full_prompt,
                    tool_results=all_tool_results,
                )
                return final.text, final.source
        except Exception:
            logger.exception("Error getting final response after tool execution")

        # Fallback: summarize tool results
        summary = "; ".join(
            f"{r['name']}: {'✓' if r['success'] else '✗'} {r['data']}"
            for r in all_tool_results
        )
        return summary, router_result.source

    def _get_tool_definitions(self) -> list[dict]:
        """Return tool definitions for the LLM, or empty list if unavailable."""
        if self.tool_registry and not isinstance(self.tool_registry, _Unavailable):
            try:
                return self.tool_registry.definitions()
            except Exception:
                logger.exception("Failed to get tool definitions")
        return []

    # ── Memory context ──────────────────────────────────

    async def _gather_memory_context(self, query: str, session_id: str) -> str:
        """Assemble memory context from all available memory subsystems."""
        parts: list[str] = []

        if not self.memory_retriever or isinstance(self.memory_retriever, _Unavailable):
            return ""

        try:
            # Working memory (recent turns)
            working = await self.memory_retriever.get_working_context(
                session_id, limit=WORKING_CONTEXT_TURNS
            )
            if working:
                parts.append(f"[Recent conversation]\n{working}")

            # Episodic memory (past few days)
            episodic = await self.memory_retriever.get_episodic(
                query, days=EPISODIC_WINDOW_DAYS
            )
            if episodic:
                parts.append(f"[Past conversations]\n{episodic}")

            # Semantic recall (vector search)
            semantic = await self.memory_retriever.get_semantic(
                query, top_k=SEMANTIC_TOP_K
            )
            if semantic:
                parts.append(f"[Related knowledge]\n{semantic}")

            # User facts
            facts = await self.memory_retriever.get_facts()
            if facts:
                facts_text = "\n".join(f"- {f}" for f in facts)
                parts.append(f"[Known facts about user]\n{facts_text}")

        except Exception:
            logger.exception("Error gathering memory context")

        return "\n\n".join(parts)

    async def _get_conversation_history(self, session_id: str) -> list[dict]:
        """Fetch recent conversation history from chat store."""
        if not self.chat_store or isinstance(self.chat_store, _Unavailable):
            return []
        try:
            return await self.chat_store.get_history(session_id, limit=WORKING_CONTEXT_TURNS)
        except Exception:
            logger.exception("Failed to get conversation history")
            return []

    # ── Prompt building ─────────────────────────────────

    def _build_prompt(
        self,
        memory_context: str,
        history: list[dict],
        user_text: str,
    ) -> str:
        """Compose the full prompt sent to the LLM."""
        sections = [self._system_prompt]

        if memory_context:
            sections.append(f"=== MEMORY CONTEXT ===\n{memory_context}")

        if history:
            convo_lines = []
            for msg in history:
                role = msg.get("role", "user")
                content = msg.get("content", "")
                convo_lines.append(f"{role}: {content}")
            sections.append("=== CONVERSATION ===\n" + "\n".join(convo_lines))

        sections.append(f"user: {user_text}")

        return "\n\n".join(sections)

    # ── Fact extraction ─────────────────────────────────

    async def _maybe_extract_facts(self, session_id: str) -> None:
        """Periodically extract personal facts from conversation. Fire-and-forget."""
        if not self.memory_retriever or isinstance(self.memory_retriever, _Unavailable):
            return
        try:
            await self.memory_retriever.extract_facts_if_due(session_id)
        except Exception:
            logger.debug("Fact extraction skipped: %s", session_id, exc_info=True)

    # ── Fallback ────────────────────────────────────────

    async def _fallback_response(self, prompt: str, original_error: Exception) -> str:
        """Try Ollama as a last resort when the primary route fails."""
        if self.ollama_client and not isinstance(self.ollama_client, _Unavailable):
            try:
                text = await self.ollama_client.generate(prompt)
                return (
                    f"(Cloud unavailable, using local model) {text}"
                )
            except Exception:
                logger.exception("Ollama fallback also failed")
        return (
            "I'm sorry, I'm having trouble processing your request right now. "
            f"Error: {original_error}"
        )

    # ── WebSocket helpers ───────────────────────────────

    async def _broadcast_state(self, state: str, ws_clients: list) -> None:
        """Broadcast a state-change message to WS clients."""
        await self._broadcast(ws_clients, {
            "type": WS_MSG_STATE_CHANGE,
            "state": state,
        })

    @staticmethod
    async def _broadcast(ws_clients: list, data: dict) -> None:
        """Send JSON to a list of WebSocket connections."""
        for ws in ws_clients:
            try:
                await ws.send_json(data)
            except Exception:
                pass  # Dead connections are cleaned up by the WS handler

    # ── Status / introspection ──────────────────────────

    def subsystem_status(self) -> dict:
        """Return a dict of subsystem → available boolean."""
        subsystems = {
            "audio": self.audio_manager,
            "ollama": self.ollama_client,
            "gemini": self.gemini_client,
            "intent_router": self.intent_router,
            "budget_tracker": self.budget_tracker,
            "conversation": self.conversation_manager,
            "memory_retriever": self.memory_retriever,
            "vector_store": self.vector_store,
            "chat_store": self.chat_store,
            "tool_registry": self.tool_registry,
            "confirmation_gate": self.confirmation_gate,
        }
        return {
            name: not isinstance(obj, _Unavailable) and obj is not None
            for name, obj in subsystems.items()
        }

    def _subsystem_summary(self) -> str:
        """Human-readable one-liner of subsystem availability."""
        status = self.subsystem_status()
        up = [k for k, v in status.items() if v]
        down = [k for k, v in status.items() if not v]
        parts = []
        if up:
            parts.append(f"UP[{', '.join(up)}]")
        if down:
            parts.append(f"DOWN[{', '.join(down)}]")
        return " | ".join(parts)
