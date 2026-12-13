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
import re
import time
import uuid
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
    WS_MSG_ERROR,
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
        self.reminder_store: Any = None
        self._reminder_task: Optional[asyncio.Task] = None
        self._focus_guard_task: Optional[asyncio.Task] = None
        self._chief_of_staff_task: Optional[asyncio.Task] = None
        self.night_owl: Any = None
        self.live_copilot: Any = None
        self.last_error: str | None = None
        self.tts_muted: bool = False
        self._active_session_id: str = "default"
        self._pending_voice_followup: bool = False
        self._pending_routine_checkin_until: float = 0.0
        self._routine_modes_cache: dict[str, dict[str, Any]] = {}
        self._last_ghost_goal_by_session: dict[str, str] = {}
        self._speak_task: Optional[asyncio.Task] = None

        # Pending tool confirmations (request_id → asyncio.Future)
        self._pending_confirmations: Dict[str, asyncio.Future] = {}

    @property
    def active_session_id(self) -> str:
        return self._active_session_id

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
            self.audio_manager.on_audio_level(self._on_audio_level)
            self.audio_manager.on_state_change(self._on_audio_state_change)
            self.audio_manager.on_error(self._on_audio_error)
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
            from memory.autonomous_memory import set_shared_vector_store
            self.vector_store = VectorStore()
            set_shared_vector_store(self.vector_store)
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
            from tools.tier1_tools import register_tier1_tools
            from tools.tier2_tools import register_tier2_tools
            from tools.ghost_hands import register_ghost_hands_tools, set_ghost_hands_broadcaster
            from tools.ghost_playbooks import set_playbook_broadcaster
            self.tool_registry = ToolRegistry()
            register_tier1_tools(self.tool_registry)
            register_tier2_tools(self.tool_registry)
            register_ghost_hands_tools(self.tool_registry)
            set_ghost_hands_broadcaster(self._ws_broadcast_dict)
            set_playbook_broadcaster(self._ws_broadcast_dict)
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

        # -- Memory: Persistent Reminders + Ticker ------
        try:
            from memory.reminders import ReminderStore, register_reminder_tools
            self.reminder_store = ReminderStore()
            if self.tool_registry and not isinstance(self.tool_registry, _Unavailable):
                register_reminder_tools(self.tool_registry, self.reminder_store)
            self._reminder_task = asyncio.create_task(self._reminder_ticker_loop())
            logger.info("✓ ReminderStore & proactive ticker ready")
        except Exception as exc:
            self.reminder_store = _Unavailable("ReminderStore", str(exc))
            logger.warning("✗ ReminderStore unavailable: %s", exc)

        # -- Focus Guard + Live Co-Pilot ----------------
        try:
            from tools.workspace_modes import set_focus_guard_broadcaster, set_routine_reload_hook
            async def _fg_broadcast(st: dict) -> None:
                await self._ws_broadcast_dict({"type": "focus_guard_status", **st})

            set_focus_guard_broadcaster(_fg_broadcast)
            set_routine_reload_hook(self.reload_routine_index)
            self.reload_routine_index()
            self._focus_guard_task = asyncio.create_task(self._focus_guard_loop())
            logger.info("✓ FocusGuard monitor ready")
        except Exception as exc:
            logger.warning("✗ FocusGuard unavailable: %s", exc)

        # -- Chief-of-Staff Morning & Night Owl ---------
        try:
            from backend.night_owl import NightOwlController
            self.night_owl = NightOwlController(
                proactive_engine=self._get_proactive_engine(),
                broadcast_fn=self._ws_broadcast_dict,
            )
            self._chief_of_staff_task = asyncio.create_task(self._chief_of_staff_loop())
            logger.info("✓ Chief-of-Staff & Night Owl scheduler ready")
        except Exception as exc:
            logger.warning("✗ Chief-of-Staff scheduler unavailable: %s", exc)

        try:
            from brain.live_copilot import LiveCopilotSession
            self.live_copilot = LiveCopilotSession(
                audio_manager=self.audio_manager if not isinstance(self.audio_manager, _Unavailable) else None,
                broadcast_cb=self._ws_broadcast_dict,
                chat_store=self.chat_store if not isinstance(self.chat_store, _Unavailable) else None,
                vector_store=self.vector_store if not isinstance(self.vector_store, _Unavailable) else None,
                session_id_getter=lambda: self._active_session_id,
            )
            logger.info("✓ LiveCopilotSession ready")
        except Exception as exc:
            self.live_copilot = _Unavailable("LiveCopilotSession", str(exc))
            logger.warning("✗ LiveCopilotSession unavailable: %s", exc)

        # -- Phase 2: Auto-rotate session if idle > 2h --
        try:
            if self.chat_store and not isinstance(self.chat_store, _Unavailable):
                from memory.session_continuity import should_auto_rotate_session, summarize_session
                rotate, prev_sid = should_auto_rotate_session(self.chat_store, idle_hours=2.0)
                if rotate and prev_sid:
                    asyncio.create_task(summarize_session(prev_sid, self.chat_store))
                    self._active_session_id = f"sess-{int(time.time())}-{uuid.uuid4().hex[:4]}"
                    logger.info("Auto-rotated stale session %s -> %s", prev_sid, self._active_session_id)
                elif prev_sid and prev_sid != "default":
                    self._active_session_id = prev_sid
        except Exception as exc:
            logger.debug("Session continuity startup check skipped: %s", exc)

        elapsed = time.time() - self._boot_time
        logger.info(
            "Orchestrator startup complete in %.2fs — subsystems: %s",
            elapsed,
            self._subsystem_summary(),
        )

    def reload_routine_index(self) -> None:
        """Hot-reload workspace modes and custom routine triggers into memory."""
        try:
            from tools.workspace_modes import load_workspace_modes
            self._routine_modes_cache = load_workspace_modes()
            logger.info("Routine index reloaded (%d modes)", len(self._routine_modes_cache))
        except Exception:
            logger.debug("Routine index reload failed", exc_info=True)

    def _get_proactive_engine(self):
        pe = getattr(self, "proactive_engine", None)
        if pe is None:
            from backend.proactive import ProactiveEngine
            pe = ProactiveEngine()
            self.proactive_engine = pe
        return pe

    async def rotate_new_session(self, reason: str = "user") -> dict[str, Any]:
        """Rotate to a brand-new chat session, summarizing the outgoing one in background."""
        from memory.session_continuity import generate_fresh_greeting, summarize_session

        old_sid = self._active_session_id
        cs = self.chat_store if (self.chat_store and not isinstance(self.chat_store, _Unavailable)) else None
        if cs is not None and old_sid:
            asyncio.create_task(summarize_session(old_sid, cs))

        new_sid = f"sess-{int(time.time())}-{uuid.uuid4().hex[:4]}"
        self._active_session_id = new_sid
        greeting = await generate_fresh_greeting(
            self.ollama_client if not isinstance(self.ollama_client, _Unavailable) else None
        )
        briefing = None
        try:
            briefing = await asyncio.to_thread(
                self._get_proactive_engine().maybe_generate_briefing_on_session_start
            )
            if briefing is not None:
                asyncio.create_task(self._ws_broadcast_dict({"type": "briefing_card", "briefing": briefing}))
        except Exception:
            logger.debug("Session-start proactive briefing check skipped", exc_info=True)

        logger.info("Rotated chat session (%s): %s -> %s", reason, old_sid, new_sid)
        return {
            "session_id": new_sid,
            "previous_session_id": old_sid,
            "greeting": greeting,
            "briefing": briefing,
            "reason": reason,
        }

    @staticmethod
    def _matches_ghost_hands_intent(user_text: str) -> bool:
        """Detect explicit GUI visual automation requests that should gate via Tier 2 Ghost Hands."""
        import re

        low = " ".join((user_text or "").lower().strip().split())
        if not low:
            return False
        if "ghost hands" in low or "ghosthands" in low:
            return True
        if re.search(r"\bclick\s+(?:the\s+|on\s+)?.+\b(?:button|icon|tab|link|menu)\b.*\bon\s+(?:the\s+)?screen\b", low):
            return True
        if re.search(r"\bfill\s+out\s+.+", low) and not any(w in low for w in ("diary", "planner")):
            return True
        if re.search(r"\bnavigate\s+to\s+.+\s+inside\s+.+", low):
            return True
        return False

    @staticmethod
    def _is_short_ghost_followup(user_text: str) -> bool:
        """Detect concise retry / carry-over phrases referencing the prior actionable turn."""
        import re

        low = " ".join((user_text or "").lower().strip().split())
        if not low or len(low.split()) > 10:
            return False
        return bool(
            re.match(
                r"^(?:please\s+)?(?:try\s+again|do\s+it\s+again|you\s+did\s+it\s+again|retry(?:\s+that)?|run\s+it\s+again|use\s+(?:your\s+)?ghost\s*hands(?:\s+(?:again|to\s+do\s+that|for\s+that|please))?|with\s+(?:your\s+)?ghost\s*hands|try\s+again\s+with\s+(?:your\s+)?ghost\s*hands)[.!?]*$",
                low,
            )
        )

    def _find_prior_ghost_goal(self, history: list[dict], session_id: str, current_text: str = "") -> str:
        """Look up the most recent concrete GUI/browser goal from session memory or history."""
        cached = (self._last_ghost_goal_by_session.get(session_id) or "").strip()
        if cached and not self._is_short_ghost_followup(cached):
            return cached

        cur_norm = (current_text or "").strip().lower()
        for item in reversed(history or []):
            if str(item.get("role") or "").lower() != "user":
                continue
            cand = str(item.get("content") or "").strip()
            if not cand or cand.lower() == cur_norm:
                continue
            if self._is_short_ghost_followup(cand):
                continue
            cand_low = cand.lower()
            if (
                self._matches_ghost_hands_intent(cand)
                or any(kw in cand_low for kw in ("search", "click", "youtube", "brave", "chrome", "page", "open ", "play "))
            ):
                return cand
        return ""

    def _resolve_ghost_hands_request(
        self,
        user_text: str,
        history: list[dict],
        session_id: str,
    ) -> str | None:
        """Return concrete Ghost Hands goal string (carrying prior goal on short follow-ups), or None."""
        cleaned = (user_text or "").strip()
        if not cleaned:
            return None

        explicit = self._matches_ghost_hands_intent(cleaned)
        short_followup = self._is_short_ghost_followup(cleaned)

        if explicit and not short_followup:
            self._last_ghost_goal_by_session[session_id] = cleaned
            return cleaned

        if explicit or short_followup:
            prior = self._find_prior_ghost_goal(history, session_id, current_text=cleaned)
            if prior:
                return f"{prior} (Retry instruction: {cleaned})"
            if explicit:
                return cleaned
        return None

    @staticmethod
    def _is_whatsapp_send_intent(user_text: str) -> bool:
        """True when user asks to send/type/reply to a WhatsApp message (strictly gated)."""
        import re

        low = " ".join((user_text or "").lower().strip().split())
        if "whatsapp" not in low:
            return False
        if re.search(r"\b(?:send|reply\s+to|dm|type\s+(?:into|in))\b", low):
            return True
        if re.match(
            r"^(?:please\s+|can\s+you\s+|use\s+(?:your\s+)?ghost\s*hands\s+to\s+)?(?:text|message|msg)\s+(?!read|check|list|from\b|on\s+screen\b)[a-z0-9]",
            low,
        ):
            return True
        if re.search(r"\bwhatsapp\b.*\b(?:saying|message\s+saying)\b", low):
            return True
        return False

    @staticmethod
    def _format_mode_activation_reply(res: dict[str, Any]) -> str:
        """Format a concise spoken/text confirmation after activating a workspace routine."""
        title = str(res.get("title") or res.get("mode", "routine").replace("_", " ").title())
        dl = res.get("nearest_deadline")
        dl_note = f" Nearest deadline: {dl['title']} (due {dl['due']})." if dl else ""
        fg_note = " Focus Guard is armed." if res.get("focus_guard", {}).get("active") else ""
        vol_note = f" Volume at {res['volume']}%." if res.get("volume") is not None else ""
        notes = res.get("notes") or []
        extra = f" {' '.join(notes)}" if notes else ""
        return f"Activated {title}.{vol_note}{fg_note}{dl_note}{extra}"

    async def shutdown(self) -> None:
        """Gracefully tear down subsystems."""
        logger.info("Orchestrator shutting down …")

        if self._reminder_task and not self._reminder_task.done():
            self._reminder_task.cancel()
            try:
                await self._reminder_task
            except asyncio.CancelledError:
                pass

        if self._focus_guard_task and not self._focus_guard_task.done():
            self._focus_guard_task.cancel()
            try:
                await self._focus_guard_task
            except asyncio.CancelledError:
                pass

        if self._chief_of_staff_task and not self._chief_of_staff_task.done():
            self._chief_of_staff_task.cancel()
            try:
                await self._chief_of_staff_task
            except asyncio.CancelledError:
                pass

        if self.live_copilot and not isinstance(self.live_copilot, _Unavailable):
            try:
                await self.live_copilot.stop()
            except Exception:
                logger.exception("Error stopping LiveCopilotSession")

        if self.audio_manager and not isinstance(self.audio_manager, _Unavailable):
            try:
                await self.audio_manager.stop()
            except Exception:
                logger.exception("Error stopping AudioManager")

        if self.chat_store and not isinstance(self.chat_store, _Unavailable):
            try:
                if hasattr(self.chat_store, "close"):
                    res = self.chat_store.close()
                    if asyncio.iscoroutine(res):
                        await res
            except Exception:
                logger.exception("Error closing ChatStore")

        if self.vector_store and not isinstance(self.vector_store, _Unavailable):
            try:
                if hasattr(self.vector_store, "close"):
                    res = self.vector_store.close()
                    if asyncio.iscoroutine(res):
                        await res
            except Exception:
                logger.exception("Error closing VectorStore")

        # Cancel any pending confirmation futures
        for fut in self._pending_confirmations.values():
            if not fut.done():
                fut.cancel()
        self._pending_confirmations.clear()

        logger.info("Orchestrator shutdown complete")

    async def _reminder_ticker_loop(self) -> None:
        """Background ticker (every 15s) firing due reminders over WS + TTS."""
        from backend.routes.ws import broadcast, connected_clients
        while True:
            try:
                await asyncio.sleep(15)
                if not self.reminder_store or isinstance(self.reminder_store, _Unavailable):
                    continue
                due = await asyncio.to_thread(self.reminder_store.get_due_reminders)
                if not due:
                    continue
                clients = connected_clients()
                for rem in due:
                    await asyncio.to_thread(self.reminder_store.mark_notified, rem["id"])
                    if clients:
                        await broadcast({"type": "reminder_alert", "reminder": rem})
                        if self._get_proactive_engine().is_suppressed():
                            continue
                        if self.audio_manager and not isinstance(self.audio_manager, _Unavailable):
                            try:
                                await self.audio_manager.speak(f"Reminder: {rem['title']}")
                            except Exception:
                                logger.debug("TTS reminder speak skipped", exc_info=True)
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Error in reminder ticker loop")

    async def _ws_broadcast_dict(self, payload: dict) -> None:
        from backend.routes.ws import broadcast
        await broadcast(payload)

    async def _focus_guard_loop(self) -> None:
        """Poll active non-Yui window every 20s when Focus Guard is armed and roast slacking."""
        from tools.workspace_modes import get_focus_guard
        from tools.vision_tools import _active_non_yui_window_info

        while True:
            try:
                await asyncio.sleep(20)
                fg = get_focus_guard()
                if not fg.armed or fg.paused:
                    continue
                _, title = await asyncio.to_thread(_active_non_yui_window_info)
                check = fg.check_window_title(title)
                if not check.get("trigger"):
                    continue

                kw = check.get("keyword", "distraction")
                roast = f"Oi, why is {kw} open right now? Get back to studying before I roast you harder."
                if self.ollama_client and not isinstance(self.ollama_client, _Unavailable):
                    try:
                        msgs = [
                            {
                                "role": "system",
                                "content": (
                                    f"{self._system_prompt}\n\n"
                                    "You are triggering a Focus Guard alarm because the user drifted onto "
                                    f"a distraction window ('{title}', matched '{kw}') during {fg.mode}. "
                                    "Deliver a punchy, unfiltered 1-2 sentence sarcastic roast telling them "
                                    "to get back to work. NEVER address them by name."
                                ),
                            },
                            {"role": "user", "content": f"Focus Guard caught me on: {title}"},
                        ]
                        gen = await self.ollama_client.chat(
                            msgs, model=self.ollama_client.get_banter_model(), tools=None
                        )
                        if gen and gen.strip():
                            from brain.router import IntentRouter
                            roast = IntentRouter._clean_output(gen) or roast
                    except Exception:
                        logger.debug("Focus Guard LLM roast failed; using fallback line", exc_info=True)

                await self._ws_broadcast_dict({
                    "type": "focus_guard_alert",
                    "message": roast,
                    "window_title": title,
                    "keyword": kw,
                })
                await self._ws_broadcast_dict({"type": "focus_guard_status", **fg.status()})
                if (
                    not self.tts_muted
                    and self.audio_manager
                    and not isinstance(self.audio_manager, _Unavailable)
                    and not (self.live_copilot and not isinstance(self.live_copilot, _Unavailable) and self.live_copilot.active)
                ):
                    self._speak_task = asyncio.create_task(
                        self._speak_response(roast, [], trigger_followup=False)
                    )
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Error in Focus Guard loop")

    async def _chief_of_staff_loop(self) -> None:
        """Background loop checking Morning Wake-Up delivery and Night Owl idle sweep every 45s."""
        await asyncio.sleep(15)
        while True:
            try:
                pe = self._get_proactive_engine()
                if self.night_owl is not None:
                    await self.night_owl.maybe_run_night_owl()

                if pe.should_run_morning_wakeup():
                    async def _speak_wakeup(txt: str) -> None:
                        if (
                            not self.tts_muted
                            and self.audio_manager
                            and not isinstance(self.audio_manager, _Unavailable)
                            and not (self.live_copilot and not isinstance(self.live_copilot, _Unavailable) and self.live_copilot.active)
                        ):
                            self._speak_task = asyncio.create_task(
                                self._speak_response(txt, [], trigger_followup=False)
                            )

                    await pe.run_morning_wakeup_cycle(
                        speak_fn=_speak_wakeup,
                        broadcast_fn=self._ws_broadcast_dict,
                    )
                await asyncio.sleep(45)
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Error in Chief-of-Staff scheduler loop")
                await asyncio.sleep(45)

    # ── Core message processing ─────────────────────────

    @staticmethod
    def expects_voice_followup(reply_text: str) -> bool:
        """Return True ONLY when Yui's reply genuinely asks the user for a response."""
        s = (reply_text or "").strip()
        if not s:
            return False
        low = s.lower()
        # Closed action confirmations / terminal statements
        if not s.endswith("?") and low.startswith((
            "opened ", "toggled ", "volume set", "bumped volume", "turned volume",
            "audio ", "skipped ", "went back ", "reopened ", "closed ", "switched ",
            "refreshed ", "done —", "got it,", "searching brave",
        )):
            return False
        if s.endswith("?"):
            return True
        return any(
            q in low
            for q in ("which one?", "want me to", "should i", "what do you think", "do you want")
        )

    async def process_message(
        self,
        user_text: str,
        session_id: str = "default",
        ws_clients: Optional[list] = None,
        input_mode: str = "text",
        is_remote: bool = False,
    ) -> OrchestratorResponse:
        """Main JARVIS loop:
        text → memory context → LLM → (tool calls?) → response.
        """
        ws_clients = ws_clients or []
        effective_session = self._active_session_id if session_id == "default" else session_id
        mode = (input_mode or "text").strip().lower()
        is_voice_mode = mode == "voice"

        # Barge-in: cancel any ongoing TTS speech when a new message arrives
        self.stop_speaking()

        # 1. Broadcast "thinking" state
        await self._broadcast_state(STATE_THINKING, ws_clients)

        response_text = ""
        source = "local"
        started_tts = False
        try:
            # 2. Save user message to chat store
            if self.chat_store and not isinstance(self.chat_store, _Unavailable):
                try:
                    await asyncio.to_thread(
                        self.chat_store.save_message, effective_session, "user", user_text
                    )
                except Exception:
                    logger.exception("Failed to save user message")

            # 3. Retrieve memory context (bounded timeout)
            memory_context = await asyncio.wait_for(
                self._gather_memory_context(user_text, effective_session), timeout=15.0
            )

            # 4. Build conversation history
            history = await self._get_conversation_history(effective_session)

            # 5. Build system prompt + dynamic runtime context + memory context
            runtime_ctx = await self._build_runtime_context(session_id=effective_session)
            effective_system_prompt = self._system_prompt
            if runtime_ctx:
                effective_system_prompt = f"{effective_system_prompt}\n\n{runtime_ctx}"
            if memory_context:
                effective_system_prompt = (
                    f"{effective_system_prompt}\n\n=== MEMORY CONTEXT ===\n{memory_context}"
                )
            full_prompt = self._build_prompt(memory_context, history, user_text)

            # 6. Fast deterministic Tier 1 pre-router (stats, diary, planner & window control)
            pre_routed = await self._try_deterministic_tier1(
                user_text, history, effective_system_prompt, is_remote=is_remote
            )
            if pre_routed is not None:
                response_text, source = pre_routed
            elif (ghost_goal := self._resolve_ghost_hands_request(user_text, history, effective_session)) is not None:
                if is_remote:
                    response_text = (
                        "Action blocked on remote sessions: Ghost Hands visual desktop automation "
                        "can only be used from desktop."
                    )
                    source = "local"
                else:
                    gh_res = await asyncio.wait_for(
                        self._execute_single_tool(
                            "run_ghost_hands",
                            {"goal": ghost_goal, "max_steps": 20},
                            ws_clients,
                            is_remote=is_remote,
                        ),
                        timeout=180.0,
                    )
                    if isinstance(gh_res, dict) and gh_res.get("denied"):
                        response_text = "Cancelled Ghost Hands."
                    elif isinstance(gh_res, dict) and gh_res.get("error"):
                        response_text = f"Ghost Hands could not start: {gh_res['error']}"
                    elif isinstance(gh_res, dict):
                        response_text = str(gh_res.get("summary") or "Ghost Hands finished.")
                    else:
                        response_text = str(gh_res)
                    source = "cloud"
            else:
                # 7. Route through intent router with Phase 3 on-demand diary/memory lookup
                try:
                    from brain.knowledge_lookup import is_explicit_personal_request, run_with_on_demand_lookup

                    vs = self.vector_store if (self.vector_store and not isinstance(self.vector_store, _Unavailable)) else None
                    cs = self.chat_store if (self.chat_store and not isinstance(self.chat_store, _Unavailable)) else None
                    redact_flag = not is_explicit_personal_request(user_text)

                    if self.intent_router and not isinstance(self.intent_router, _Unavailable):
                        async def _tool_exec(name: str, arguments: dict) -> Any:
                            return await asyncio.wait_for(
                                self._execute_single_tool(name, arguments, ws_clients, is_remote=is_remote),
                                timeout=45.0,
                            )

                        decision = await self.intent_router.route(user_text, {"tools": False})
                        can_stream_local = (
                            is_voice_mode
                            and decision.target.value == "local"
                            and not self.tts_muted
                            and bool(ws_clients)
                            and self.ollama_client
                            and not isinstance(self.ollama_client, _Unavailable)
                            and self.audio_manager
                            and not isinstance(self.audio_manager, _Unavailable)
                        )

                        if can_stream_local:
                            response_text, started_tts = await asyncio.wait_for(
                                self._stream_local_with_tts(
                                    user_text,
                                    history,
                                    effective_system_prompt,
                                    decision.model,
                                    ws_clients,
                                ),
                                timeout=60.0,
                            )
                            source = "local"
                        else:
                            router_source = {"src": "local"}

                            async def _router_pass1(lookup_instr: str) -> str:
                                r = await asyncio.wait_for(
                                    self.intent_router.get_response(
                                        user_message=user_text,
                                        conversation_history=history,
                                        tools=self._get_tool_definitions(),
                                        system_prompt=f"{effective_system_prompt}\n\n{lookup_instr}",
                                        tool_executor=_tool_exec,
                                    ),
                                    timeout=60.0,
                                )
                                router_source["src"] = r.source
                                return r.text

                            async def _router_pass2(_lookup_instr: str, fetched_ctx: str) -> str:
                                r = await asyncio.wait_for(
                                    self.intent_router.get_response(
                                        user_message=user_text,
                                        conversation_history=history,
                                        tools=None,
                                        system_prompt=(
                                            f"{effective_system_prompt}\n\n=== VERIFIED ON-DEMAND PERSONAL LOOKUP ===\n"
                                            f"{fetched_ctx}"
                                        ),
                                        tool_executor=None,
                                    ),
                                    timeout=60.0,
                                )
                                router_source["src"] = r.source
                                return r.text

                            response_text, _checked = await run_with_on_demand_lookup(
                                user_query=user_text,
                                generate_pass1=_router_pass1,
                                generate_pass2=_router_pass2,
                                vector_store=vs,
                                chat_store=cs,
                                redact_pii=redact_flag,
                            )
                            source = router_source["src"]
                    elif self.ollama_client and not isinstance(self.ollama_client, _Unavailable):
                        bmodel = self.ollama_client.get_banter_model()

                        async def _ollama_pass1(lookup_instr: str) -> str:
                            return (
                                await asyncio.wait_for(
                                    self.ollama_client.generate(f"{full_prompt}\n\n{lookup_instr}", model=bmodel),
                                    timeout=45.0,
                                )
                                or ""
                            )

                        async def _ollama_pass2(_lookup_instr: str, fetched_ctx: str) -> str:
                            return (
                                await asyncio.wait_for(
                                    self.ollama_client.generate(
                                        f"{full_prompt}\n\n=== VERIFIED ON-DEMAND PERSONAL LOOKUP ===\n{fetched_ctx}",
                                        model=bmodel,
                                    ),
                                    timeout=45.0,
                                )
                                or ""
                            )

                        response_text, _ = await run_with_on_demand_lookup(
                            user_query=user_text,
                            generate_pass1=_ollama_pass1,
                            generate_pass2=_ollama_pass2,
                            vector_store=vs,
                            chat_store=cs,
                            redact_pii=redact_flag,
                        )
                        source = "local"
                    else:
                        response_text = (
                            "I'm sorry, none of my language backends are available right now."
                        )
                        source = "system"
                except Exception as exc:
                    self.last_error = f"{type(exc).__name__}: {exc}"
                    logger.exception("LLM routing error — attempting fallback")
                    await self._broadcast(ws_clients, {
                        "type": WS_MSG_ERROR,
                        "message": f"Backend error ({type(exc).__name__}): {str(exc)[:180]}",
                    })
                    response_text = await self._fallback_response(full_prompt, exc)
                    source = "local"

            # 8. Save assistant response
            if self.chat_store and not isinstance(self.chat_store, _Unavailable):
                try:
                    await asyncio.to_thread(
                        self.chat_store.save_message, effective_session, "assistant", response_text
                    )
                except Exception:
                    logger.exception("Failed to save assistant message")

            # 9. Autonomous long-term memory extraction (non-blocking, zero latency)
            asyncio.create_task(self._extract_and_store_memory(user_text, response_text))

            # 10. Auto-speak reply via Kokoro TTS ONLY in Voice Mode (never for typed text)
            if (
                is_voice_mode
                and not started_tts
                and not self.tts_muted
                and ws_clients
                and response_text.strip()
                and self.audio_manager
                and not isinstance(self.audio_manager, _Unavailable)
            ):
                started_tts = True
                followup = self.expects_voice_followup(response_text)
                self._speak_task = asyncio.create_task(
                    self._speak_response(response_text, ws_clients, trigger_followup=followup)
                )
            elif is_voice_mode and started_tts and self.expects_voice_followup(response_text):
                # Streamed local voice reply already started TTS task; attach follow-up trigger
                self._pending_voice_followup = True

            return OrchestratorResponse(text=response_text, source=source)

        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            logger.exception("Unhandled error in process_message")
            await self._broadcast(ws_clients, {
                "type": WS_MSG_ERROR,
                "message": f"Pipeline error: {str(exc)[:180]}",
            })
            return OrchestratorResponse(
                text=f"Hit a snag ({type(exc).__name__}): {exc}",
                source="system",
            )
        finally:
            # ALWAYS reset state to IDLE unless TTS speaking task is taking over
            if not started_tts:
                await self._broadcast_state(STATE_IDLE, ws_clients)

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

    async def _stream_local_with_tts(
        self,
        user_text: str,
        history: list[dict],
        system_prompt: str,
        model: str,
        ws_clients: list,
    ) -> tuple[str, bool]:
        """Stream local Ollama tokens directly into SmartClauseChunker -> pipelined TTS (lookup-tag safe)."""
        from audio.prosody import SmartClauseChunker
        from brain.knowledge_lookup import (
            LOOKUP_PROTOCOL_INSTRUCTION,
            _TAG_RE,
            is_explicit_personal_request,
            perform_knowledge_lookup,
            strip_lookup_tags,
        )
        from brain.router import IntentRouter

        clean_hist = [m for m in history if m.get("role") != "system"]
        sys_p1 = f"{system_prompt}\n\n{LOOKUP_PROTOCOL_INSTRUCTION}"
        messages = [
            {"role": "system", "content": sys_p1},
            *clean_hist,
            {"role": "user", "content": user_text},
        ]

        clause_queue: asyncio.Queue[Optional[str]] = asyncio.Queue()
        chunker = SmartClauseChunker()
        self._speak_task = asyncio.create_task(
            self._speak_stream_task(clause_queue, ws_clients)
        )

        full_raw = ""
        in_think = False
        prefix_buf = ""
        prefix_decided = False
        intercepted_lookup = False

        stream = await self.ollama_client.chat(messages, stream=True, model=model)
        if stream is None:
            await clause_queue.put(None)
            return ("Local Ollama server is unavailable.", True)

        async for token in stream:
            full_raw += token
            if "<think>" in token:
                in_think = True
            if "</think>" in token:
                in_think = False
                continue
            if in_think:
                continue

            if not prefix_decided:
                prefix_buf += token
                stripped = prefix_buf.lstrip()
                if stripped.startswith("[") and "]" not in stripped and len(stripped) < 48:
                    continue
                if _TAG_RE.search(prefix_buf):
                    intercepted_lookup = True
                    prefix_decided = True
                    continue
                prefix_decided = True
                for clause in chunker.feed(prefix_buf):
                    cleaned_clause = IntentRouter._clean_output(strip_lookup_tags(clause))
                    if cleaned_clause:
                        await clause_queue.put(cleaned_clause)
                continue

            if intercepted_lookup:
                continue

            for clause in chunker.feed(token):
                cleaned_clause = IntentRouter._clean_output(strip_lookup_tags(clause))
                if cleaned_clause:
                    await clause_queue.put(cleaned_clause)

        if not prefix_decided and prefix_buf:
            if _TAG_RE.search(prefix_buf):
                intercepted_lookup = True
            else:
                for clause in chunker.feed(prefix_buf):
                    cleaned_clause = IntentRouter._clean_output(strip_lookup_tags(clause))
                    if cleaned_clause:
                        await clause_queue.put(cleaned_clause)

        if intercepted_lookup:
            match = _TAG_RE.search(full_raw)
            tag = match.group(1).upper() if match else "CHECK_BOTH"
            arg = (match.group(2) or "").strip() if match else user_text
            need_diary = tag in {"CHECK_DIARY", "CHECK_BOTH"}
            need_memory = tag in {"CHECK_MEMORY", "CHECK_BOTH"}
            vs = self.vector_store if (self.vector_store and not isinstance(self.vector_store, _Unavailable)) else None
            cs = self.chat_store if (self.chat_store and not isinstance(self.chat_store, _Unavailable)) else None
            ctx, _ = await perform_knowledge_lookup(
                need_diary=need_diary,
                need_memory=need_memory,
                memory_query=arg or user_text,
                vector_store=vs,
                chat_store=cs,
                redact_pii=not is_explicit_personal_request(user_text),
            )
            full_raw = ""
            in_think = False
            messages2 = [
                {"role": "system", "content": system_prompt},
                *clean_hist,
                {"role": "user", "content": f"Verified Personal Context:\n{ctx}\n\n{user_text}"},
            ]
            stream2 = await self.ollama_client.chat(messages2, stream=True, model=model)
            if stream2 is not None:
                async for tok in stream2:
                    full_raw += tok
                    if "<think>" in tok:
                        in_think = True
                    if "</think>" in tok:
                        in_think = False
                        continue
                    if in_think:
                        continue
                    for clause in chunker.feed(tok):
                        cleaned_clause = IntentRouter._clean_output(strip_lookup_tags(clause))
                        if cleaned_clause:
                            await clause_queue.put(cleaned_clause)

        for rem in chunker.flush():
            cleaned_rem = IntentRouter._clean_output(strip_lookup_tags(rem))
            if cleaned_rem:
                await clause_queue.put(cleaned_rem)

        await clause_queue.put(None)
        final_text = IntentRouter._clean_output(strip_lookup_tags(full_raw))
        if not final_text:
            return ("Local Ollama server is unavailable.", True)
        return (final_text, True)

    async def _speak_stream_task(
        self, clause_queue: asyncio.Queue[Optional[str]], ws_clients: list
    ) -> None:
        self._pending_voice_followup = False
        try:
            await self._broadcast_state(STATE_SPEAKING, ws_clients)
            await self.audio_manager.speak_stream(clause_queue)
        except asyncio.CancelledError:
            self._pending_voice_followup = False
        except Exception:
            self._pending_voice_followup = False
            logger.exception("Pipelined TTS stream failed")
        finally:
            if getattr(self, "_pending_voice_followup", False) and getattr(self.audio_manager, "wake_word_enabled", False):
                self._pending_voice_followup = False
                await asyncio.sleep(0.35)
                self.audio_manager.start_followup_listening(timeout_s=6.0)
            else:
                await self._broadcast_state(STATE_IDLE, ws_clients)

    def stop_speaking(self) -> None:
        """Stop active TTS playback and cancel any pending speak task."""
        self._pending_voice_followup = False
        if self._speak_task and not self._speak_task.done():
            self._speak_task.cancel()
        if self.audio_manager and not isinstance(self.audio_manager, _Unavailable):
            try:
                self.audio_manager.stop_speaking()
            except Exception:
                pass

    async def _speak_response(
        self, text: str, ws_clients: list, trigger_followup: bool = False
    ) -> None:
        """Play Kokoro TTS for *text* and optionally open 6s follow-up mic."""
        cancelled = False
        try:
            await self._broadcast_state(STATE_SPEAKING, ws_clients)
            await self.audio_manager.speak(text)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            logger.exception("TTS playback failed")
        finally:
            if (
                not cancelled
                and trigger_followup
                and getattr(self.audio_manager, "wake_word_enabled", False)
            ):
                await asyncio.sleep(0.35)
                self.audio_manager.start_followup_listening(timeout_s=6.0)
            else:
                await self._broadcast_state(STATE_IDLE, ws_clients)

    async def _on_audio_level(self, level: float) -> None:
        from backend.routes.ws import connected_clients
        clients = connected_clients()
        if clients:
            await self._broadcast(clients, {"type": "audio_level", "level": round(level, 3)})

    async def _on_audio_state_change(self, state: str) -> None:
        from backend.routes.ws import connected_clients
        clients = connected_clients()
        if clients:
            await self._broadcast_state(state, clients)

    async def _on_audio_error(self, message: str) -> None:
        from backend.routes.ws import connected_clients
        clients = connected_clients()
        if clients:
            await self._broadcast(clients, {"type": WS_MSG_ERROR, "message": message})

    async def _on_voice_utterance(self, text: str) -> None:
        """Callback from AudioManager when a voice utterance is transcribed."""
        from backend.routes.ws import connected_clients, broadcast
        from config.constants import WS_MSG_ASSISTANT_TEXT

        ws_list = connected_clients()
        await broadcast({"type": "user_transcript", "text": text})
        response = await self.process_message(text, self._active_session_id, ws_list, input_mode="voice")

        payload = {
            "type": WS_MSG_ASSISTANT_TEXT,
            "text": response.text,
            "source": response.source,
        }
        if getattr(response, "expression", None):
            payload["expression"] = response.expression
        await broadcast(payload)

    # ── Tool handling ───────────────────────────────────

    async def _try_instant_os_control(self, user_text: str, lower: str) -> str | None:
        """Execute instant Tier 1 OS/Media/Window/Brave Tab/Clipboard commands in <150ms."""
        import re
        from tools.os_control import (
            adjust_volume,
            browser_tab,
            manage_window,
            media_control,
            read_clipboard,
            set_volume,
            toggle_mute,
        )

        # Volume exact: "volume to 50", "set volume 30"
        m_vol = re.search(r"\b(?:set\s+)?volume\s+(?:to\s+|at\s+)?(\d{1,3})\b", lower)
        if m_vol:
            lvl = int(m_vol.group(1))
            res = await set_volume(lvl)
            return f"Volume set to {res['volume']}%."

        if any(p in lower for p in ("volume up", "turn up the volume", "louder")):
            res = await adjust_volume(15)
            return f"Bumped volume up to {res['volume']}%."
        if any(p in lower for p in ("volume down", "turn down the volume", "quieter")):
            res = await adjust_volume(-15)
            return f"Turned volume down to {res['volume']}%."
        if lower in {"mute", "unmute"} or any(p in lower for p in ("mute audio", "mute volume", "unmute audio", "toggle mute")):
            res = await toggle_mute()
            state_lbl = "muted" if res.get("muted") is True else ("unmuted" if res.get("muted") is False else "toggled")
            return f"Audio {state_lbl}."

        # Media playback
        if any(p in lower for p in ("pause my video", "pause video", "pause youtube", "resume video", "resume my video", "play video", "play my video", "resume youtube", "pause the video")):
            res = await media_control("play_pause", target="youtube")
            if res.get("status") == "not_found":
                return "No open YouTube video window found in Brave."
            return "Toggled your YouTube video in Brave."
        if any(p in lower for p in ("pause music", "play music", "pause the music", "resume music", "play pause", "play/pause")):
            res = await media_control("play_pause", target="auto")
            if res.get("method") == "brave_youtube_k":
                return "Toggled your YouTube video in Brave."
            return "Toggled playback."
        if any(p in lower for p in ("next song", "next track", "skip song", "skip track")):
            await media_control("next")
            return "Skipped to the next track."
        if any(p in lower for p in ("previous song", "prev song", "previous track", "last song")):
            await media_control("previous")
            return "Went back to the previous track."

        # Brave tabs
        if "reopen" in lower and "tab" in lower:
            await browser_tab("reopen_tab")
            return "Reopened your last closed tab in Brave."
        if "close" in lower and "tab" in lower:
            await browser_tab("close_tab")
            return "Closed the current Brave tab."
        if "new tab" in lower:
            await browser_tab("new_tab")
            return "Opened a new tab in Brave."
        if "next tab" in lower:
            await browser_tab("next_tab")
            return "Switched to the next tab in Brave."
        if ("previous tab" in lower or "prev tab" in lower):
            await browser_tab("prev_tab")
            return "Switched to the previous tab in Brave."
        if "refresh" in lower and "tab" in lower:
            await browser_tab("refresh")
            return "Refreshed the active Brave tab."

        # Phase 6: Deterministic single-step window minimize/maximize/focus/close (<100ms, never Ghost Hands)
        if re.match(r"^(?:please\s+)?minimize(?:\s+(?:this|the|active|current)?\s*window)?[.!?]*$", lower):
            res = await manage_window("minimize", "")
            return f"Minimized {res.get('window_title', 'the window')}."
        if re.match(r"^(?:please\s+)?maximize(?:\s+(?:this|the|active|current)?\s*window)?[.!?]*$", lower):
            res = await manage_window("maximize", "")
            return f"Maximized {res.get('window_title', 'the window')}."

        m_close = re.match(r"^(?:please\s+)?close\s+(.+?)[.!?]*$", user_text.strip(), flags=re.IGNORECASE)
        if m_close and "tab" not in lower:
            app_target = m_close.group(1).strip()
            if app_target.lower() in {"this", "window", "this window", "the window", "active window", "current window"}:
                from tools.ghost_hands import window_action
                wres = await window_action("close", "")
                return f"Closed {wres.get('title', 'the active window')}."
            from tools.tier2_tools import close_app
            cres = await close_app(app_target)
            closed = cres.get("closed_targets") or cres.get("terminated_pids")
            if closed:
                return f"Closed {app_target}."
            return f"Couldn't find an open window for {app_target}."

        m_win = re.match(
            r"^(?:please\s+)?(focus|minimize|maximize|snap left|snap right)\s+(.+?)[.!?]*$",
            user_text.strip(),
            flags=re.IGNORECASE,
        )
        if m_win:
            raw_act = m_win.group(1).lower().replace(" ", "_")
            app = m_win.group(2).strip()
            if app.lower() in {"this", "window", "this window", "the window", "active window", "current window", "it"}:
                app = ""
            try:
                res = await manage_window(raw_act, app)
                return f"Done — {raw_act.replace('_', ' ')} on {res['window_title']}."
            except Exception as exc:
                return f"Couldn't {raw_act.replace('_', ' ')} {app or 'window'}: {exc}"

        # Clipboard
        if any(p in lower for p in ("what's on my clipboard", "whats on my clipboard", "read clipboard", "check clipboard")):
            res = await read_clipboard()
            txt = res.get("text", "")
            return f"Clipboard ({res.get('length', 0)} chars): {txt}" if txt else "Your clipboard is currently empty."

        return None

    async def _try_deterministic_tier1(
        self,
        user_text: str,
        history: list[dict],
        effective_system_prompt: str,
        is_remote: bool = False,
    ) -> tuple[str, str] | None:
        """Fast deterministic Tier 1 pre-router for system stats & diary ops (<500ms)."""
        import json
        import re
        lower = user_text.lower().strip()
        verified_payload: str | None = None

        is_stats = any(
            kw in lower
            for kw in (
                "system stats", "system usage", "pc usage", "cpu", "ram", "memory",
                "disk", "gpu", "temp", "temperature", "how hot", "overheating",
                "battery", "specs", "hardware specs", "pc specs", "vitals",
            )
        )
        is_diary_write = any(
            kw in lower
            for kw in (
                "write in diary", "write in your diary", "write a note in your diary",
                "add to diary", "add to your diary", "note in diary", "note in your diary",
                "append to diary", "save to diary", "log in diary",
            )
        )
        is_diary_read = not is_diary_write and any(
            kw in lower
            for kw in (
                "read diary", "read your diary", "read the diary",
                "in your diary", "check diary", "check yuidiary", "my diary",
            )
        )

        # Cycle 15: Quiet Proactive Desk Briefings & Do Not Disturb controls
        q_brief = re.sub(r"[.!?,]+$", "", lower).strip()
        if any(p in q_brief for p in ("give me my briefing", "daily briefing", "desk briefing", "status report")):
            pe = self._get_proactive_engine()
            briefing = await asyncio.to_thread(pe.build_desk_briefing)
            asyncio.create_task(self._ws_broadcast_dict({"type": "briefing_card", "briefing": briefing}))
            return (briefing["summary_text"], "local")
        if any(p in q_brief for p in ("turn on do not disturb", "enable do not disturb", "dnd on", "do not disturb on")):
            pe = self._get_proactive_engine()
            cfg = await asyncio.to_thread(pe.update_config, {"dnd_enabled": True})
            asyncio.create_task(self._ws_broadcast_dict({"type": "proactive_config", **cfg}))
            return ("Do Not Disturb is on. Proactive briefings and spoken alerts are silenced.", "local")
        if any(p in q_brief for p in ("turn off do not disturb", "disable do not disturb", "dnd off", "do not disturb off")):
            pe = self._get_proactive_engine()
            cfg = await asyncio.to_thread(pe.update_config, {"dnd_enabled": False})
            asyncio.create_task(self._ws_broadcast_dict({"type": "proactive_config", **cfg}))
            return ("Do Not Disturb is off.", "local")

        # Cycle 13.0: Watch-Me-Do-It Playbook training & listing voice/chat triggers
        q_norm = re.sub(r"[.!?,]+$", "", lower).strip()
        if any(p in q_norm for p in ("stop learning", "finish learning", "done teaching", "stop recording playbook")):
            try:
                from tools.ghost_playbooks import stop_ghost_training
                res = await stop_ghost_training()
                if res.get("saved"):
                    pb = res["playbook"]
                    return (
                        f"Saved '{pb['name']}' with {len(pb.get('steps') or [])} steps. Next time you ask for it, I'll replay it cleanly.",
                        "local",
                    )
                if res.get("status") == "empty":
                    return ("Stopped watching, but I didn't capture any clicks or typing outside Yui.", "local")
                return ("I wasn't recording any playbook.", "local")
            except Exception as exc:
                logger.exception("Deterministic stop_ghost_training failed")
                return (f"Couldn't stop training ({type(exc).__name__}: {exc}).", "local")

        if any(p in q_norm for p in ("list learned playbooks", "list ghost playbooks", "show ghost playbooks", "show learned playbooks", "what skills have you learned")):
            from tools.ghost_playbooks import list_playbooks
            pbs = list_playbooks()
            if not pbs:
                return ("No Ghost Hands playbooks learned yet. Tell me 'watch how I do this' or teach one in Routines Studio.", "local")
            names = [f"{p['name']} ({len(p.get('steps') or [])} steps)" for p in pbs[:8]]
            return (f"Learned Ghost playbooks ({len(pbs)}): " + ", ".join(names) + ".", "local")

        m_learn = (
            re.match(r"^(?:please\s+)?learn\s+how\s+to\s+(.+?)[.!?]*$", user_text.strip(), flags=re.IGNORECASE)
            or re.match(r"^(?:please\s+)?(?:watch\s+how\s+i\s+do\s+this|watch\s+me\s+do\s+this|record\s+how\s+i\s+do\s+this)(?:\s+(?:for|to)\s+(.+?))?[.!?]*$", user_text.strip(), flags=re.IGNORECASE)
        )
        if m_learn:
            if is_remote:
                return (
                    "Action blocked on remote sessions: Ghost Hands Watch-Me-Do-It recording can only run on desktop.",
                    "local",
                )
            try:
                from tools.ghost_playbooks import start_ghost_training
                skill_name = (m_learn.group(1) or "").strip() if m_learn.lastindex else ""
                if not skill_name:
                    skill_name = "Custom Desktop Skill"
                await start_ghost_training(name=skill_name, description=f"Learned workflow: {skill_name}")
                return (
                    f"Watching your clicks and keys now to learn '{skill_name}'. Do it once on screen, then press Esc or tell me 'stop learning' when done.",
                    "local",
                )
            except Exception as exc:
                logger.exception("Deterministic start_ghost_training failed")
                return (f"Couldn't start watching ({type(exc).__name__}: {exc}).", "local")

        # Cycle 13.0 Task 2: Direct Brave YouTube search bypass unless user explicitly requests Ghost Hands
        explicit_ghost = any(k in lower for k in ("ghost hands", "using ghost", "using mouse", "via mouse", "click "))
        if not explicit_ghost:
            yt_match = (
                re.match(r"^(?:please\s+)?(?:search(?:\s+for)?|look\s+up|find)\s+(.+?)\s+on\s+youtube(?:\s+(?:in|on)\s+brave)?[.!?]*$", user_text.strip(), flags=re.IGNORECASE)
                or re.match(r"^(?:please\s+)?(?:search|look\s+up)\s+youtube\s+(?:for\s+)?(.+?)[.!?]*$", user_text.strip(), flags=re.IGNORECASE)
            )
            if yt_match:
                try:
                    from tools.tier1_tools import search_brave
                    raw_q = yt_match.group(1).strip()
                    res = await search_brave(query=raw_q, engine="youtube")
                    return (f"Searching YouTube in Brave for {res['query']}.", "local")
                except Exception as exc:
                    logger.exception("Deterministic YouTube search failed")
                    return (f"Couldn't search YouTube ({type(exc).__name__}: {exc}).", "local")

        # Fast-route Brave URL / web search requests (Tier 1 auto-approved)
        search_match = re.match(
            r"^(?:please\s+)?(?:search(?:\s+for)?|look\s+up|google)\s+(.+?)\s+(?:in|on)\s+brave(?:\s+(search|browser))?[.!?]*$",
            user_text.strip(),
            flags=re.IGNORECASE,
        ) or re.match(
            r"^(?:please\s+)?search\s+brave\s+(?:for\s+)?(.+?)[.!?]*$",
            user_text.strip(),
            flags=re.IGNORECASE,
        )
        if search_match:
            try:
                from tools.tier1_tools import search_brave
                raw_query = search_match.group(1).strip()
                use_brave_engine = "brave search" in lower or "search brave" in lower
                res = await search_brave(query=raw_query, engine="brave" if use_brave_engine else "google")
                verified_payload = f"Opened Brave search for '{res['query']}' via {res['engine']}: {res['url']}"
                is_stats = False
                is_diary_write = False
                is_diary_read = False
            except Exception as exc:
                logger.exception("Deterministic search_brave failed")
                return (f"Couldn't open Brave search ({type(exc).__name__}: {exc}).", "local")
        else:
            open_url_match = re.match(
                r"^(?:please\s+)?(?:open|go\s+to|launch|visit)\s+(.+?)(?:\s+(?:in|on)\s+brave)?[.!?]*$",
                user_text.strip(),
                flags=re.IGNORECASE,
            )
            if open_url_match:
                target_raw = open_url_match.group(1).strip()
                target_clean = re.sub(r"\s+(?:in|on)\s+brave$", "", target_raw, flags=re.IGNORECASE).strip()
                planner_url = (get_settings().yui_site_url or "https://project-yui.vercel.app").strip()
                known_sites = {
                    "youtube": "https://www.youtube.com",
                    "github": "https://github.com",
                    "google": "https://www.google.com",
                    "gmail": "https://mail.google.com",
                    "reddit": "https://www.reddit.com",
                    "vercel": "https://vercel.com",
                    "project-yui": planner_url,
                    "planner": planner_url,
                    "my website": planner_url,
                    "my site": planner_url,
                    "my planner": planner_url,
                    "student planner": planner_url,
                    "survival hud": planner_url,
                    "survival-hud": planner_url,
                    "college planner": planner_url,
                    "college website": planner_url,
                    "chatgpt": "https://chatgpt.com",
                }
                looks_like_url = (
                    target_clean.lower().startswith(("http://", "https://"))
                    or ("." in target_clean and " " not in target_clean)
                    or target_clean.lower() in known_sites
                    or "in brave" in lower
                    or "on brave" in lower
                )
                if looks_like_url and target_clean.lower() != "brave":
                    try:
                        from tools.tier1_tools import open_url
                        mapped_url = known_sites.get(target_clean.lower(), target_clean)
                        res = await open_url(mapped_url)
                        site_title = res.get("site_title") or target_clean
                        browser_label = "Brave" if res.get("browser") == "brave" else "your browser"
                        return (f"Opened {site_title} in {browser_label}.", "local")
                    except Exception as exc:
                        logger.exception("Deterministic open_url failed")
                        return (f"Couldn't open {target_clean} ({type(exc).__name__}: {exc}).", "local")
                # If not a URL, continue to normal routing

        if search_match:
            return (f"Searching Brave for {raw_query}.", "local")

        if lower in {"quit", "exit"}:
            return None

        # Cycle 11.5: Voice/text stop live mode command
        if lower in {"stop live mode", "exit live mode", "quit live mode", "turn off live mode", "end live mode"}:
            if self.live_copilot and hasattr(self.live_copilot, "stop") and getattr(self.live_copilot, "active", False):
                await self.live_copilot.stop()
                return ("Live Co-Pilot stopped.", "local")

        # Cycle 11.5: Pending "I'm home" Check-In follow-up resolution (90s window)
        from tools.workspace_modes import (
            activate_workspace_mode,
            control_focus_guard,
            load_workspace_modes,
            match_routine_trigger,
            resolve_mode_key,
        )
        modes_catalog = self._routine_modes_cache or load_workspace_modes()
        q_clean = re.sub(r"[.!?,]+$", "", lower).strip()
        if self._pending_routine_checkin_until > 0:
            if time.monotonic() <= self._pending_routine_checkin_until:
                cancel_phrases = {
                    "none", "nothing", "neither", "just chilling", "no", "no thanks",
                    "skip", "nevermind", "never mind",
                }
                if q_clean in cancel_phrases:
                    self._pending_routine_checkin_until = 0.0
                    return ("Alright, taking it easy. Let me know if you need anything.", "local")

                follow_key = resolve_mode_key(q_clean, modes_catalog)
                if follow_key:
                    self._pending_routine_checkin_until = 0.0
                    res = await activate_workspace_mode(follow_key)
                    return (self._format_mode_activation_reply(res), "local")

                if len(q_clean.split()) > 4:
                    self._pending_routine_checkin_until = 0.0
            else:
                self._pending_routine_checkin_until = 0.0

        # Cycle 11.5: Conversational "I'm home" check-in trigger
        checkin_clean = re.sub(r"^(?:hey\s+yui|hi\s+yui|yui|hey|hi)\s+", "", q_clean).strip()
        if checkin_clean in {"i'm home", "im home", "i am home", "i'm back", "im back", "i am back", "just got home", "just got back", "back home"}:
            self._pending_routine_checkin_until = time.monotonic() + 90.0
            checkin_modes = [m for m in modes_catalog.values() if m.get("include_in_checkin")]
            short_labels: list[str] = []
            short_map = {
                "gaming": "game",
                "mechanics_study": "study",
                "game_jam": "code",
                "chill": "chill",
            }
            for m in checkin_modes:
                mid = str(m.get("id") or "")
                short_labels.append(short_map.get(mid, str(m.get("title") or mid).lower()))
            if not short_labels:
                return ("Welcome back. What are we jumping into?", "local")
            if len(short_labels) == 1:
                opts_str = short_labels[0]
            elif len(short_labels) == 2:
                opts_str = f"{short_labels[0]} or {short_labels[1]}"
            else:
                opts_str = ", ".join(short_labels[:-1]) + f", or {short_labels[-1]}"
            return (f"Welcome back. Wanna {opts_str}?", "local")

        # Cycle 11: Workspace Modes & Focus Guard fast pre-router
        if "focus guard" in lower:
            if any(w in lower for w in ("stop", "off", "disable")):
                res = await control_focus_guard("stop")
                return ("Focus Guard stopped. You're off the leash.", "local")
            if "pause" in lower:
                res = await control_focus_guard("pause")
                return ("Focus Guard paused.", "local")
            if "status" in lower or "check" in lower:
                res = await control_focus_guard("status")
                state_txt = "active" if res["active"] else ("paused" if res["paused"] else "off")
                return (f"Focus Guard is currently {state_txt}.", "local")
            res = await control_focus_guard("start")
            return ("Focus Guard armed for 60 minutes. Stay locked in.", "local")

        matched_routine = match_routine_trigger(user_text, modes=modes_catalog)
        if matched_routine:
            res = await activate_workspace_mode(matched_routine)
            return (self._format_mode_activation_reply(res), "local")

        # WhatsApp outbound messaging safety guardrail (NEVER fake-send via local LLM or Ghost Hands)
        if self._is_whatsapp_send_intent(user_text):
            if not getattr(get_settings(), "allow_whatsapp_send", False):
                return (
                    "WhatsApp sending is locked for safety (read-only mode). I cannot type or send messages in WhatsApp automatically.",
                    "local",
                )

        # Exact WhatsApp app-launch precedence
        if re.match(
            r"^(?:please\s+)?(?:open|launch|start)\s+(?:the\s+)?whatsapp(?:\s+(?:app|application|desktop))?[.!?]*$",
            user_text.strip(),
            flags=re.IGNORECASE,
        ):
            try:
                from tools.tier2_tools import launch_app
                res = await launch_app("whatsapp")
                return (f"Opened {res.get('launched', 'WhatsApp')}.", "local")
            except Exception as exc:
                logger.exception("Deterministic launch_app('whatsapp') failed")
                return (f"Couldn't open WhatsApp ({type(exc).__name__}: {exc}).", "local")

        # Cycle 15.6: Chief-of-Staff Comms Sweeper, Morning Briefing & Rollover Task Completion
        if any(
            p in lower
            for p in (
                "sweep my mail and whatsapp", "sweep mail and whatsapp", "sweep my comms",
                "comms sweep", "check my emails", "check my email", "check gmail", "sweep gmail",
                "read top whatsapp chats", "top 10 whatsapp", "sweep top whatsapp", "sweep whatsapp",
            )
        ):
            try:
                from tools.comms_tools import run_comms_sweep
                wants_gmail = any(w in lower for w in ("mail", "gmail", "comms")) or ("whatsapp" not in lower)
                wants_wa = any(w in lower for w in ("whatsapp", "comms")) or ("mail" not in lower and "gmail" not in lower)
                res = await run_comms_sweep(
                    include_gmail=wants_gmail,
                    include_whatsapp=wants_wa,
                    top_chats=10,
                    msgs_per_chat=35,
                    trigger_source="manual",
                )
                g = res.get("gmail", {})
                w = res.get("whatsapp", {})
                parts: list[str] = []
                if wants_gmail:
                    if g.get("ok"):
                        parts.append(f"Gmail: {g.get('fetched_count', 0)} scanned ({g.get('stored_count', 0)} new)")
                    else:
                        parts.append(f"Gmail failed ({g.get('error', 'not configured')})")
                if wants_wa:
                    if w.get("ok"):
                        parts.append(f"WhatsApp: {w.get('chats_swept', 0)} chats, {w.get('messages_seen', 0)} messages")
                    else:
                        parts.append(f"WhatsApp failed ({w.get('error', 'unavailable')})")
                parts.append(f"Action items extracted: {res.get('items_extracted', 0)}")
                return ("Sweep complete — " + "; ".join(parts) + ".", "cloud" if res.get("items_extracted") else "local")
            except Exception as exc:
                logger.exception("Deterministic run_comms_sweep failed")
                return (f"Comms sweep failed ({type(exc).__name__}: {exc}).", "local")

        if any(
            p in lower
            for p in (
                "morning briefing", "chief of staff briefing", "what's left over from yesterday",
                "whats left over from yesterday", "leftover tasks", "rollover tasks", "yesterday's leftovers",
            )
        ):
            try:
                from tools.comms_tools import get_morning_briefing
                res = await get_morning_briefing(push_telegram="telegram" in lower)
                return (str(res.get("summary_text") or "No morning briefing data available yet."), "local")
            except Exception as exc:
                logger.exception("Deterministic get_morning_briefing failed")
                return (f"Couldn't build morning briefing ({type(exc).__name__}: {exc}).", "local")

        m_done = re.match(
            r"^(?:please\s+)?(?:mark|complete|finish)\s+(?:briefing\s+|rollover\s+)?task\s+[\"']?(.+?)[\"']?(?:\s+(?:as\s+)?done)?[.!?]*$",
            user_text.strip(),
            flags=re.IGNORECASE,
        )
        if m_done:
            try:
                from tools.comms_tools import complete_briefing_task
                target = m_done.group(1).strip()
                res = await complete_briefing_task(target)
                if res.get("status") == "ok" and res.get("updated"):
                    return (f"Marked task done: {res['updated']['title']}.", "local")
                return (f"No open rollover task matched '{target}'.", "local")
            except Exception as exc:
                return (f"Couldn't complete task ({type(exc).__name__}: {exc}).", "local")

        # Hard deterministic Tier 1 pre-router for WhatsApp & Student Planner sync
        has_whatsapp_ctx = any(
            kw in lower
            for kw in ("whatsapp", "college group", "college groups", "group chat", "group chats", "unread chat", "unread chats")
        )
        has_planner_ctx = any(
            kw in lower
            for kw in (
                "deadline", "deadlines", "update my website", "sync planner",
                "student planner", "planner", "my website", "survival-hud", "project-yui.vercel.app",
                "winter arc", "attendance",
            )
        )
        is_whatsapp_sync = (has_whatsapp_ctx and has_planner_ctx) or any(
            kw in lower for kw in ("sync whatsapp", "scan whatsapp", "whatsapp deadlines")
        )
        is_whatsapp_list = has_whatsapp_ctx and not has_planner_ctx and any(
            kw in lower for kw in ("list whatsapp", "unread whatsapp", "what whatsapp groups", "show whatsapp chats")
        )
        is_whatsapp_read = (
            (has_whatsapp_ctx and not has_planner_ctx and not is_whatsapp_list)
            or any(kw in lower for kw in ("read old messages", "old messages", "last 5 messages", "last 10 messages", "what did "))
        ) and not has_planner_ctx

        if is_whatsapp_sync:
            try:
                from tools.planner_tools import sync_whatsapp_deadlines
                res = await sync_whatsapp_deadlines()
                if res.get("status") == "error":
                    visible = res.get("visible_chats") or []
                    vis_note = f" Visible sidebar chats: {', '.join(visible)}." if visible else ""
                    return (
                        f"Couldn't read any WhatsApp deadlines right now ({res.get('error', 'unknown error')}).{vis_note}",
                        "local",
                    )
                if res.get("extracted", 0) > 0 and not res.get("cloud_synced", False):
                    err = res.get("error") or f"HTTP {res.get('http_status', 0)}"
                    return (
                        f"Saved {res.get('added', 0)} deadlines to the local mirror, but the live website sync failed ({err}).",
                        "local",
                    )
                verified_payload = "Verified WhatsApp & Planner Sync Result:\n" + json.dumps(res, ensure_ascii=False)
                is_stats = False
                is_diary_write = False
                is_diary_read = False
            except Exception as exc:
                logger.exception("Deterministic sync_whatsapp_deadlines failed")
                return (f"WhatsApp deadline sync failed ({type(exc).__name__}: {exc}).", "local")
        elif is_whatsapp_list:
            try:
                from tools.whatsapp_reader import list_whatsapp_chats
                res = await list_whatsapp_chats(limit=15)
                verified_payload = "Verified WhatsApp Chats:\n" + json.dumps(res, ensure_ascii=False)
                is_stats = False
                is_diary_write = False
                is_diary_read = False
            except Exception as exc:
                logger.exception("Deterministic list_whatsapp_chats failed")
                return (f"Couldn't read WhatsApp chats ({type(exc).__name__}: {exc}).", "local")
        elif is_whatsapp_read:
            try:
                from tools.whatsapp_reader import read_whatsapp_messages
                lim_match = re.search(r"\b(?:last|recent|top)\s+(\d{1,2})\b", lower)
                limit = int(lim_match.group(1)) if lim_match else 10
                grp_match = re.search(
                    r"(?:from|in|on)\s+(?:the\s+)?([a-zA-Z0-9\s_-]{2,40}?)(?:\s+(?:group|chat|channel|on whatsapp))?[.!?]*$",
                    user_text.strip(),
                    flags=re.IGNORECASE,
                )
                chat_name = grp_match.group(1).strip() if grp_match else ""
                if chat_name.lower() in {"whatsapp", "whatsapp desktop"}:
                    chat_name = ""
                res = await read_whatsapp_messages(chat_name=chat_name, limit=limit)
                if res.get("status") == "error":
                    return (f"Couldn't read WhatsApp messages ({res.get('error', 'unknown error')}).", "local")
                if not res.get("messages"):
                    return (f"Opened {res.get('active_chat', 'WhatsApp')}, but no visible messages were found on screen.", "local")
                verified_payload = "Verified WhatsApp Messages:\n" + json.dumps(res, ensure_ascii=False)
                is_stats = False
                is_diary_write = False
                is_diary_read = False
            except Exception as exc:
                logger.exception("Deterministic read_whatsapp_messages failed")
                return (f"Couldn't read WhatsApp messages ({type(exc).__name__}: {exc}).", "local")
        elif has_planner_ctx and any(
            kw in lower
            for kw in (
                "check", "what", "list", "show", "my deadlines", "upcoming",
                "add ", "create ", "delete ", "remove ", "complete ", "mark ",
                "finish ", "update ", "edit ", "change ", "attendance", "winter",
            )
        ):
            planner_reply = await self._handle_planner_intent(user_text, lower)
            if planner_reply is not None:
                return (planner_reply, "local")
            try:
                from tools.planner_tools import get_planner_deadlines
                res = await get_planner_deadlines()
                if not res.get("cloud_synced") and res.get("error"):
                    verified_payload = (
                        f"Student Planner Note: Cloud GET failed ({res['error']}). Showing local mirror data:\n"
                        + json.dumps(res, ensure_ascii=False)
                    )
                else:
                    verified_payload = "Verified Student Planner Deadlines:\n" + json.dumps(res, ensure_ascii=False)
                is_stats = False
                is_diary_write = False
                is_diary_read = False
            except Exception as exc:
                logger.exception("Deterministic get_planner_deadlines failed")
                return (f"Couldn't read your Student Planner ({type(exc).__name__}: {exc}).", "local")
        else:
            # Big Gun 1: Live Screen Vision
            vision_phrases = (
                "look at my screen", "what's on my screen", "whats on my screen",
                "read my screen", "see my screen", "check this error",
                "what am i looking at", "help me with what's on screen", "help me with whats on screen",
            )
            if any(vp in lower for vp in vision_phrases):
                try:
                    from tools.vision_tools import analyze_screen
                    scope = "active_window" if "active window" in lower or "this window" in lower else "full_screen"
                    res = await analyze_screen(question=user_text, scope=scope)
                    return (res["findings"], "cloud")
                except Exception as exc:
                    logger.exception("Deterministic analyze_screen failed")
                    return (f"Couldn't inspect the screen ({type(exc).__name__}: {exc}).", "local")

            # Big Gun 2: Fast OS, Media, Window, Brave Tab, Clipboard controls (<150ms)
            os_reply = await self._try_instant_os_control(user_text, lower)
            if os_reply is not None:
                return (os_reply, "local")

            # Big Gun 3: Explicit long-term memory recall / remember
            if any(k in lower for k in ("what do you remember about", "recall ", "do you remember ")):
                try:
                    from tools.tier1_tools import recall_memories
                    q = re.sub(r"^(?:what do you remember about|do you remember|recall)\s+", "", lower).strip(" ?.")
                    res = await recall_memories(q or user_text)
                    verified_payload = "Verified Long-Term Memories:\n" + json.dumps(res, ensure_ascii=False)
                    is_stats = False
                    is_diary_write = False
                    is_diary_read = False
                except Exception as exc:
                    logger.exception("Deterministic recall_memories failed")
                    return (f"Memory lookup failed ({type(exc).__name__}: {exc}).", "local")
            elif lower.startswith(("remember that ", "remember ")) and "diary" not in lower:
                try:
                    from tools.tier1_tools import remember_fact
                    fact_text = re.sub(r"^remember(?:\s+that)?\s+", "", user_text.strip(), flags=re.IGNORECASE).strip()
                    res = await remember_fact(fact_text)
                    return (
                        f"Got it, locked into memory: {fact_text}" if res.get("stored") else f"I already remember that: {fact_text}",
                        "local",
                    )
                except Exception as exc:
                    logger.exception("Deterministic remember_fact failed")
                    return (f"Couldn't store memory ({type(exc).__name__}: {exc}).", "local")
            elif not (is_stats or is_diary_write or is_diary_read):
                return None

        if is_stats:
            try:
                from tools.tier1_tools import get_system_stats
                stats = await get_system_stats()
                lines = [
                    "Live System Vitals:",
                    f"- CPU Usage: {stats.get('cpu_percent')}%",
                    f"- RAM Usage: {stats.get('ram_used_gb')} GB / {stats.get('ram_total_gb')} GB ({stats.get('ram_percent')}%)",
                    f"- Uptime: {stats.get('uptime_hours')} hours",
                ]
                for drv, dinfo in (stats.get("disks") or {}).items():
                    lines.append(f"- Drive {drv}: {dinfo['used_gb']} / {dinfo['total_gb']} GB ({dinfo['percent']}%)")
                if stats.get("gpu_name"):
                    lines.append(f"- GPU: {stats['gpu_name']}")
                    lines.append(f"- GPU Load: {stats.get('gpu_util_percent')}%")
                    lines.append(f"- GPU VRAM: {stats.get('gpu_mem_used_mb')} / {stats.get('gpu_mem_total_mb')} MB")
                    lines.append(f"- GPU Temperature: {stats.get('gpu_temp_c')} C")
                if stats.get("cpu_temp_c") is not None:
                    lines.append(f"- CPU Temperature: {stats['cpu_temp_c']} C")
                else:
                    lines.append("- CPU Temperature: Unavailable without admin/OMEN Hub sensor access")
                if stats.get("battery_percent") is not None:
                    lines.append(f"- Battery: {stats['battery_percent']}% (plugged={stats.get('battery_plugged')})")
                verified_payload = "\n".join(lines)
            except Exception as exc:
                logger.exception("Deterministic get_system_stats failed")
                return (f"Couldn't read system stats ({type(exc).__name__}: {exc}).", "local")
        elif is_diary_write:
            try:
                from tools.tier1_tools import append_diary
                m = re.search(r"(?:that|:)\s*(.+)$", user_text, flags=re.IGNORECASE | re.DOTALL)
                entry_text = m.group(1).strip() if m else user_text.strip()
                res = await append_diary(entry=entry_text, topic="NOTE")
                verified_payload = f"Diary write succeeded: {entry_text}"
            except Exception as exc:
                logger.exception("Deterministic append_diary failed")
                return (f"Diary write failed ({type(exc).__name__}: {exc}).", "local")
        elif is_diary_read:
            try:
                from tools.tier1_tools import read_diary
                content = await read_diary()
                if "currently empty" in content.lower():
                    marker = "The diary is currently empty."
                else:
                    wants_pii = any(k in lower for k in ("address", "dob", "birthday", "birth", "phone", "pin"))
                    if wants_pii:
                        marker = content
                    else:
                        # Redact raw PII blocks unless explicitly requested
                        filtered_lines = []
                        skip_next = False
                        for ln in content.splitlines():
                            u = ln.strip().upper()
                            if u.startswith(("ADDRESS:", "PERSONAL INFORMATION:", "DATE OF BIRTH:", "PHONE:")):
                                skip_next = u.endswith(":")
                                continue
                            if skip_next:
                                skip_next = False
                                continue
                            filtered_lines.append(ln)
                        marker = "\n".join(filtered_lines).strip() or "Only private personal info is stored right now."
                verified_payload = f"Diary Contents:\n{marker}"
            except Exception as exc:
                logger.exception("Deterministic read_diary failed")
                return (f"Couldn't read the diary ({type(exc).__name__}: {exc}).", "local")

        # Format the verified tool output in Yui's voice using the fast local banter model
        if self.ollama_client and not isinstance(self.ollama_client, _Unavailable):
            banter_model = self.ollama_client.get_banter_model()
            clean_hist = [m for m in history if m.get("role") != "system"]
            extra_rules = (
                "Reply in Yui's voice in 2-3 tight sentences using ONLY the exact numbers/facts above. "
                "NEVER output raw variable names or ALL_CAPS tokens like GPU_TEMP_C or CPU_TEMP_C. "
                "NEVER repeat the same fact twice. "
            )
            if is_diary_read:
                extra_rules += (
                    "Summarize notes/projects naturally; DO NOT dump sensitive personal info "
                    "(full street address, phone numbers, PINs/IDs, exact date of birth) or raw D:\\ file paths "
                    "unless the user specifically asked for that exact detail."
                )
            else:
                extra_rules += (
                    "If CPU Temperature is unavailable, say so plainly—never invent or guess a temperature."
                )
            msgs = [
                {"role": "system", "content": effective_system_prompt},
                *clean_hist,
                {
                    "role": "user",
                    "content": f"User request: {user_text}\n\n{verified_payload}\n\n{extra_rules}",
                },
            ]
            reply = await self.ollama_client.chat(msgs, model=banter_model, tools=None)
            if reply:
                from brain.router import IntentRouter
                return (IntentRouter._clean_output(reply), "local")

        return (verified_payload or "Done.", "local")

    async def _handle_planner_intent(self, user_text: str, lower: str) -> str | None:
        """Deterministically run Student Planner mutations with Zero Silent Failures."""
        from tools.planner_tools import (
            add_planner_deadline,
            complete_planner_deadline,
            delete_planner_deadline,
            update_planner_attendance,
            update_planner_deadline,
            update_planner_winter_arc,
        )

        def _fmt_sync(action_label: str, res: dict[str, Any]) -> str:
            if res.get("cloud_synced"):
                return f"{action_label} Synced to the live website cleanly."
            err = res.get("error") or f"HTTP {res.get('http_status', 0)}"
            return f"{action_label} Saved locally, but the live website failed ({err})."

        if any(k in lower for k in ("winter arc", "pullup", "pull-up", "dumbbell", "db weight", "codeforces", "cp rating", "cp solved")):
            nums = [int(n) for n in re.findall(r"\b\d+\b", lower)]
            if not nums:
                return None
            kwargs: dict[str, Any] = {}
            if "pullup" in lower or "pull-up" in lower:
                kwargs["pullups"] = nums[0]
            elif "db" in lower or "dumbbell" in lower:
                kwargs["db_weight"] = nums[0]
            elif "rating" in lower:
                kwargs["cp_rating"] = nums[0]
            elif "solved" in lower or "codeforces" in lower or "cp" in lower:
                kwargs["cp_solved"] = nums[0]
            if kwargs:
                res = await update_planner_winter_arc(**kwargs)
                return _fmt_sync("Updated Winter Arc.", res)

        if "attendance" in lower:
            m_ratio = re.search(r"\b(\d+)\s*(?:/|out of)\s*(\d+)\b", lower)
            from tools.planner_tools import map_subject_key
            subj = None
            for tok in re.findall(r"[a-zA-Z0-9]+(?:\s+[a-zA-Z0-9]+)?", lower):
                mapped = map_subject_key(tok)
                if mapped:
                    subj = mapped
                    break
            if not subj:
                return None
            if m_ratio:
                res = await update_planner_attendance(subj, attended=int(m_ratio.group(1)), total=int(m_ratio.group(2)))
                return _fmt_sync(f"Updated {subj} attendance to {m_ratio.group(1)}/{m_ratio.group(2)}.", res)
            if any(w in lower for w in ("attended", "present", "+1")):
                res = await update_planner_attendance(subj, attended_delta=1, total_delta=1)
                return _fmt_sync(f"Marked +1 attended for {subj}.", res)
            if any(w in lower for w in ("missed", "absent", "bunked")):
                res = await update_planner_attendance(subj, attended_delta=0, total_delta=1)
                return _fmt_sync(f"Marked +1 missed class for {subj}.", res)
            return None

        if any(k in lower for k in ("delete ", "remove ")) and any(k in lower for k in ("deadline", "quest", "task", "planner", "website", "assignment")):
            m_del = re.search(r"(?:delete|remove)\s+(?:the\s+)?(?:deadline|quest|task|assignment)?\s*['\"]?(.+?)['\"]?(?:\s+(?:from|on)\s+(?:my\s+)?(?:website|student\s+planner|planner))?[.!?]*$", user_text.strip(), flags=re.I)
            target = (m_del.group(1) if m_del else user_text).strip()
            target = re.sub(r"\b(?:from|on)\s+(?:my\s+)?(?:website|student\s+planner|planner)\b.*$", "", target, flags=re.I).strip()
            if target:
                res = await delete_planner_deadline(target)
                return _fmt_sync(f"Deleted '{target}' locally ({res.get('removed_local', 0)} matched).", res)

        if any(k in lower for k in ("complete ", "mark ", "finish ")) and any(k in lower for k in ("done", "complete", "finished", "deadline", "quest", "planner", "website")):
            m_cmp = re.search(r"(?:complete|mark|finish)\s+(?:the\s+)?(?:deadline|quest|task|assignment)?\s*['\"]?(.+?)['\"]?(?:\s+as\s+done|\s+(?:on|in)\s+(?:my\s+)?(?:website|planner))?[.!?]*$", user_text.strip(), flags=re.I)
            target = re.sub(r"\s+as\s+done.*$", "", (m_cmp.group(1) if m_cmp else user_text), flags=re.I).strip()
            if target:
                res = await complete_planner_deadline(target)
                return _fmt_sync(f"Marked '{target}' as done.", res)

        if any(k in lower for k in ("add ", "create ")) and any(k in lower for k in ("deadline", "quest", "assignment", "exam", "lab", "planner", "website")):
            m_date = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", user_text)
            due = m_date.group(1) if m_date else "2026-12-31"
            from tools.planner_tools import map_subject_key
            subj = "bsc12"
            for tok in re.findall(r"[a-zA-Z0-9]+(?:\s+[a-zA-Z0-9]+)?", lower):
                mapped = map_subject_key(tok)
                if mapped:
                    subj = mapped
                    break
            cat = "exam" if any(k in lower for k in ("exam", "mse", "ese", "quiz")) else ("lab" if "lab" in lower else "assignment")
            cleaned_title = re.sub(r"^(?:please\s+)?(?:add|create)\s+(?:a\s+)?(?:new\s+)?(?:deadline|quest|assignment|exam|lab)?\s*", "", user_text.strip(), flags=re.I)
            cleaned_title = re.sub(r"\s+(?:to|on)\s+(?:my\s+)?(?:website|student\s+planner|planner).*$", "", cleaned_title, flags=re.I)
            cleaned_title = re.sub(r"\s+due\s+\d{4}-\d{2}-\d{2}", "", cleaned_title, flags=re.I).strip(" :.-") or "Planner Task"
            res = await add_planner_deadline(subject=subj, title=cleaned_title, due_date=due, category=cat)
            return _fmt_sync(f"Added '{cleaned_title}' (due {due}).", res)

        if any(k in lower for k in ("update ", "edit ", "change ")) and any(k in lower for k in ("deadline", "quest", "planner", "website")):
            m_date = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", user_text)
            if m_date:
                target = re.sub(r"^(?:please\s+)?(?:update|edit|change)\s+", "", user_text.strip(), flags=re.I)
                target = re.sub(r"\s+(?:to|due)\s+\d{4}-\d{2}-\d{2}.*$", "", target, flags=re.I).strip()
                if target:
                    res = await update_planner_deadline(target, due_date=m_date.group(1))
                    return _fmt_sync(f"Updated '{target}' to due {m_date.group(1)}.", res)

        return None

    async def _build_runtime_context(self, session_id: str = "default") -> str:
        """Inject live date/time, active window, and silent cross-session continuity (NO blind yuidiary.txt dump)."""
        from datetime import datetime
        lines = [f"=== LIVE RUNTIME CONTEXT ===\nCurrent Time: {datetime.now().strftime('%Y-%m-%d %I:%M %p (%A)')}"]
        try:
            from tools.tier1_tools import get_active_window
            win = await get_active_window()
            if win and win.get("title"):
                lines.append(f"Active Window: {win.get('title')} ({win.get('process_name', 'unknown')})")
        except Exception:
            logger.debug("Active window unavailable for runtime context", exc_info=True)

        try:
            if self.vector_store and not isinstance(self.vector_store, _Unavailable) and hasattr(self.vector_store, "get_pinned_memories"):
                pinned = await asyncio.to_thread(self.vector_store.get_pinned_memories, 12)
                if pinned:
                    p_lines = [f"- [{p.get('category', 'general')}] {p.get('text', '')}" for p in pinned if p.get("text")]
                    if p_lines:
                        lines.append("\n=== PINNED LONG-TERM MEMORIES ===\n" + "\n".join(p_lines))
        except Exception:
            logger.debug("Pinned memories unavailable for runtime context", exc_info=True)

        try:
            if self.chat_store and not isinstance(self.chat_store, _Unavailable):
                from memory.session_continuity import get_continuity_context
                cont = await asyncio.to_thread(get_continuity_context, self.chat_store, session_id, 3)
                if cont:
                    lines.append(f"\n=== CROSS-SESSION CONTINUITY ===\n{cont}")
        except Exception:
            logger.debug("Session continuity context unavailable", exc_info=True)

        return "\n".join(lines)

    async def _execute_single_tool(
        self, name: str, arguments: dict, ws_clients: list, is_remote: bool = False
    ) -> Any:
        """Execute a tool via ToolRegistry (hands-free unless delete action, guarded for remote sessions)."""
        if is_remote:
            from backend.auth import is_tool_blocked_remote
            blocked, reason = is_tool_blocked_remote(name, arguments)
            if blocked:
                logger.warning("Blocked remote tool execution: %s (%s)", name, reason)
                return {"error": reason, "blocked_remote": True}

        if not self.tool_registry or isinstance(self.tool_registry, _Unavailable):
            return {"error": "ToolRegistry unavailable"}
        res = await self.tool_registry.execute(name, arguments, confirmed=False)
        if not res.needs_confirmation:
            if ws_clients:
                label = "Running: Ghost Hands" if name == "run_ghost_hands" else f"Executed: {name}"
                await self._broadcast(ws_clients, {
                    "type": "tool_executed",
                    "tool_name": name,
                    "label": label,
                    "success": bool(res.success),
                })
            return res.data if res.success else {"error": res.error}

        # Tier 2 confirmation flow over WebSocket
        tool_def = self.tool_registry.get_by_name(name)
        if not tool_def or not self.confirmation_gate or isinstance(self.confirmation_gate, _Unavailable):
            return {"error": "Confirmation gate unavailable"}
        if not ws_clients:
            return {"error": "Tier 2 action requires UI confirmation (no WS client connected)"}

        async def _confirmed_handler(**kw):
            r = await self.tool_registry.execute(name, kw, confirmed=True)
            return r.data if r.success else {"error": r.error}

        req_id = self.confirmation_gate.create_request(
            name, arguments, res.confirmation_description or f"Execute {name}", handler=_confirmed_handler
        )
        fut = asyncio.get_running_loop().create_future()
        self._pending_confirmations[req_id] = fut
        await self._broadcast(ws_clients, {
            "type": WS_MSG_TOOL_REQUEST,
            "request_id": req_id,
            "tool_name": name,
            "description": res.confirmation_description or f"Execute {name}",
            "arguments": arguments,
        })
        try:
            approved = await asyncio.wait_for(fut, timeout=60.0)
        except asyncio.TimeoutError:
            self._pending_confirmations.pop(req_id, None)
            return {"error": "Confirmation timed out"}
        if approved:
            gate_res = await self.confirmation_gate.confirm(req_id)
            await self._broadcast(ws_clients, {
                "type": WS_MSG_TOOL_RESULT,
                "request_id": req_id,
                "success": gate_res.success,
                "data": gate_res.data,
            })
            return gate_res.data if gate_res.success else {"error": gate_res.error}
        await self.confirmation_gate.deny(req_id)
        return {"denied": True, "message": "User denied the action"}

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

            # Look up tool metadata & delete-only confirmation gate
            tool_meta = None
            needs_confirm = False
            if self.tool_registry and not isinstance(self.tool_registry, _Unavailable):
                tool_meta = self.tool_registry.get(tool_name)
                if hasattr(self.tool_registry, "requires_confirmation"):
                    needs_confirm = self.tool_registry.requires_confirmation(tool_name, tool_args)
                elif tool_meta:
                    needs_confirm = getattr(tool_meta, "tier", 1) >= TIER_CONFIRM

            if needs_confirm:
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
                    t_res = await self.tool_registry.execute(tool_name, tool_args, confirmed=needs_confirm)
                    val = t_res.data if t_res.success else t_res.error
                    all_tool_results.append({
                        "id": request_id,
                        "name": tool_name,
                        "success": t_res.success,
                        "data": val,
                    })
                    if not needs_confirm and ws_clients:
                        label = "Running: Ghost Hands" if tool_name == "run_ghost_hands" else f"Executed: {tool_name}"
                        await self._broadcast(ws_clients, {
                            "type": "tool_executed",
                            "tool_name": tool_name,
                            "label": label,
                            "success": bool(t_res.success),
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
                return self.tool_registry.get_gemini_declarations()
            except Exception:
                logger.exception("Failed to get tool definitions")
        return []

    # ── Memory context ──────────────────────────────────

    async def _gather_memory_context(self, query: str, session_id: str) -> str:
        """Assemble memory context from all available memory subsystems."""
        if not self.memory_retriever or isinstance(self.memory_retriever, _Unavailable):
            return ""

        try:
            return await asyncio.to_thread(
                self.memory_retriever.get_full_context,
                session_id,
                query,
            )
        except Exception:
            logger.exception("Error gathering memory context")
            return ""

    async def _get_conversation_history(self, session_id: str) -> list[dict]:
        """Fetch recent conversation history from chat store."""
        if not self.chat_store or isinstance(self.chat_store, _Unavailable):
            return []
        try:
            rows = await asyncio.to_thread(
                self.chat_store.get_session_messages, session_id, WORKING_CONTEXT_TURNS
            )
            return [{"role": r["role"], "content": r["content"]} for r in rows]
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
        """Legacy hook retained for compatibility."""
        if not self.memory_retriever or isinstance(self.memory_retriever, _Unavailable):
            return
        if hasattr(self.memory_retriever, "extract_facts_if_due"):
            try:
                await self.memory_retriever.extract_facts_if_due(session_id)
            except Exception:
                logger.debug("Fact extraction skipped: %s", session_id, exc_info=True)

    async def _extract_and_store_memory(self, user_msg: str, assistant_reply: str) -> None:
        """Non-blocking background task that extracts and deduplicates durable facts into ChromaDB."""
        if not self.vector_store or isinstance(self.vector_store, _Unavailable):
            return
        try:
            from memory.autonomous_memory import extract_and_store_memory
            cs = self.chat_store if (self.chat_store and not isinstance(self.chat_store, _Unavailable)) else None
            await extract_and_store_memory(self.vector_store, user_msg, assistant_reply, chat_store=cs)
        except Exception:
            logger.debug("Autonomous memory extraction failed cleanly", exc_info=True)

    # ── Fallback ────────────────────────────────────────

    async def _fallback_response(self, prompt: str, original_error: Exception) -> str:
        """Try Ollama as a last resort when the primary route fails."""
        if self.ollama_client and not isinstance(self.ollama_client, _Unavailable):
            try:
                banter_model = self.ollama_client.get_banter_model()
                text = await self.ollama_client.generate(prompt, model=banter_model)
                if text:
                    return f"(Cloud unavailable, using local model) {text}"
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
