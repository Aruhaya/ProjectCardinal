"""
Continuous Cross-Session Memory ('Fresh Greeting, Zero Amnesia').

Generates compressed continuity briefs on session rotation and surfaces prior
session context silently to Main Chat and Live Co-Pilot without awkward recap dumps.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import re
from typing import Any, Optional

from config.settings import get_settings
from memory.chat_store import ChatStore
from memory.summarizer import Summarizer

logger = logging.getLogger("yui.continuity")


_IDLE_FLUFF_PATTERNS = (
    "initiated no actual tasks",
    "idle conversation",
    "idle greeting",
    "no actual technical tasks",
    "without concrete tasks",
    "no concrete tasks",
    "casual conversation",
    "greetings, casual",
    "no projects",
    "no pending",
    "nothing pending",
    "none, current",
    "looping greeting",
)


def _clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


def sanitize_continuity_text(text: str) -> str:
    """Strip accidental proper-name leaks and normalize continuity text cleanly."""
    cleaned = _clean_text(text)
    if not cleaned:
        return ""
    cleaned = re.sub(r"\b(?:User\s+)?Arghya(?:'s)?\b", "the user", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bAnanta(?:'s)?\b", "the user", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bOrange\s+Yui\b", "the user", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^the user\s+", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned


def is_trivial_idle_thread(text: str) -> bool:
    """True when an open_threads string is empty or useless placeholder chatter."""
    low = (text or "").strip().lower()
    if not low or low in {"none", "n/a", "null", "na", "nothing", "-"}:
        return True
    return any(pat in low for pat in _IDLE_FLUFF_PATTERNS)


def _deterministic_summary(messages: list[dict[str, Any]]) -> tuple[str, str, str]:
    base = sanitize_continuity_text(Summarizer.summarize_conversation(messages))
    user_msgs = [
        _clean_text(m.get("content", ""))
        for m in messages
        if m.get("role") == "user" and len(_clean_text(m.get("content", "")).split()) >= 3
    ]
    topics = sanitize_continuity_text(", ".join(user_msgs[-3:]))[:160]
    bullets = "\n".join(
        f"- {m.get('role', 'user').title()}: {sanitize_continuity_text(str(m.get('content', '')))[:140]}"
        for m in messages[-4:]
    )
    summary = f"- {base}\n{bullets}" if bullets else f"- {base}"
    last_u = sanitize_continuity_text(user_msgs[-1])[:160] if user_msgs else ""
    open_threads = "" if is_trivial_idle_thread(last_u) else last_u
    return summary, open_threads, topics


async def summarize_session(session_id: str, chat_store: ChatStore) -> dict[str, Any] | None:
    """Summarize a finished session into 3-5 dense continuity bullets in session_summaries."""
    if not chat_store or not session_id:
        return None

    messages = await asyncio.to_thread(chat_store.get_session_messages, session_id, 100)
    if not messages:
        return None

    started_at = str(messages[0].get("timestamp") or datetime.datetime.now(datetime.timezone.utc).isoformat())
    ended_at = str(messages[-1].get("timestamp") or datetime.datetime.now(datetime.timezone.utc).isoformat())
    turn_count = len([m for m in messages if m.get("role") == "user"])

    transcript = "\n".join(
        f"{m.get('role', 'user').upper()}: {_clean_text(m.get('content', ''))[:320]}"
        for m in messages[-30:]
    )
    prompt = (
        "Summarize this finished desktop assistant session into JSON ONLY (no markdown):\n"
        '{"bullets": ["bullet 1", ...], "open_threads": "unresolved tasks or follow-ups", "topics": "comma tags"}\n'
        "Keep 3 to 5 concise bullets capturing what was worked on, decisions made, files/tools used, and pending tasks. "
        "NEVER include the user's personal name (no 'Arghya' or 'User Arghya'). "
        "If the conversation only contained greetings or idle chatter with no concrete task, deadline, or decision, set open_threads to an empty string \"\".\n\n"
        f"{transcript}"
    )

    summary_text = ""
    open_threads = ""
    last_topics = ""
    settings = get_settings()

    # 1. Try gemini-3.5-flash-lite
    if settings.gemini_api_key and not settings.gemini_api_key.startswith("your-"):
        try:
            from google import genai
            client = genai.Client(api_key=settings.gemini_api_key)
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=getattr(settings, "gemini_lite_model", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite",
                    contents=prompt,
                ),
                timeout=12.0,
            )
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", (getattr(resp, "text", "") or "").strip(), flags=re.S).strip()
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed.get("bullets"):
                bullets = [f"- {str(b).strip()}" for b in parsed["bullets"][:5] if str(b).strip()]
                summary_text = "\n".join(bullets)
                open_threads = str(parsed.get("open_threads") or "").strip()
                last_topics = str(parsed.get("topics") or "").strip()
        except Exception as exc:
            logger.debug("Gemini session summary fell back (%s)", exc)

    # 2. Fallback to local Ollama
    if not summary_text:
        try:
            import httpx
            base = getattr(settings, "ollama_base_url", "http://localhost:11434").rstrip("/")
            async with httpx.AsyncClient(timeout=10.0) as hclient:
                resp = await hclient.post(
                    f"{base}/api/generate",
                    json={
                        "model": settings.ollama_banter_model,
                        "prompt": prompt,
                        "format": "json",
                        "stream": False,
                        "options": {"num_ctx": settings.ollama_num_ctx, "temperature": 0.2},
                    },
                )
                if resp.status_code == 200:
                    parsed = json.loads(resp.json().get("response", "{}"))
                    if isinstance(parsed, dict) and parsed.get("bullets"):
                        bullets = [f"- {str(b).strip()}" for b in parsed["bullets"][:5] if str(b).strip()]
                        summary_text = "\n".join(bullets)
                        open_threads = str(parsed.get("open_threads") or "").strip()
                        last_topics = str(parsed.get("topics") or "").strip()
        except Exception as exc:
            logger.debug("Ollama session summary fell back (%s)", exc)

    # 3. Deterministic offline fallback
    if not summary_text:
        summary_text, open_threads, last_topics = _deterministic_summary(messages)

    summary_text = "\n".join(
        ln for ln in (sanitize_continuity_text(x) for x in summary_text.splitlines()) if ln
    )
    open_threads = sanitize_continuity_text(open_threads)
    if is_trivial_idle_thread(open_threads):
        open_threads = ""
    last_topics = sanitize_continuity_text(last_topics)

    await asyncio.to_thread(
        chat_store.upsert_session_summary,
        session_id,
        started_at,
        ended_at,
        turn_count,
        summary_text,
        open_threads,
        last_topics,
    )
    logger.info("Persisted session summary for %s (%d user turns)", session_id, turn_count)
    return {
        "session_id": session_id,
        "started_at": started_at,
        "ended_at": ended_at,
        "turn_count": turn_count,
        "summary": summary_text,
        "open_threads": open_threads,
        "last_topics": last_topics,
    }


def get_continuity_context(
    chat_store: Optional[ChatStore],
    exclude_session_id: str | None = None,
    limit: int = 3,
) -> str:
    """Build silent continuity context from recent session summaries + immediately prior turns."""
    if not chat_store:
        return ""

    parts: list[str] = []
    summaries = chat_store.get_recent_session_summaries(exclude_session_id=exclude_session_id, limit=limit)
    if summaries:
        parts.append("Prior Session Summaries (use silently only if referenced):")
        for item in summaries:
            sid = item.get("session_id", "session")
            bullets = str(item.get("summary") or "").strip()
            open_t = str(item.get("open_threads") or "").strip()
            line = f"[{sid}]\n{bullets}"
            if open_t:
                line += f"\nOpen threads: {open_t}"
            parts.append(line)

    prev_sid, prev_msgs = chat_store.get_latest_previous_session_messages(
        exclude_session_id=exclude_session_id,
        max_messages=8,  # Last 4 user/assistant exchanges
    )
    if prev_msgs:
        parts.append(f"Last Exchanges From Immediately Preceding Session ({prev_sid}):")
        for m in prev_msgs:
            role = str(m.get("role", "user")).capitalize()
            content = _clean_text(str(m.get("content") or ""))[:220]
            if content:
                parts.append(f"- {role}: {content}")

    return "\n".join(parts).strip()


def should_auto_rotate_session(chat_store: Optional[ChatStore], idle_hours: float = 2.0) -> tuple[bool, str | None]:
    """Check if the most recent session has been idle > 2 hours and should auto-rotate on startup."""
    if not chat_store:
        return False, None
    last = chat_store.get_last_active_session()
    if not last or not last.get("last_timestamp"):
        return False, None
    try:
        last_dt = datetime.datetime.fromisoformat(str(last["last_timestamp"]))
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=datetime.timezone.utc)
        now_dt = datetime.datetime.now(datetime.timezone.utc)
        if (now_dt - last_dt).total_seconds() > (idle_hours * 3600.0):
            return True, str(last["session_id"])
    except Exception:
        pass
    return False, None


async def generate_fresh_greeting(ollama_client: Any = None) -> str:
    """Generate one crisp, time-aware opening greeting without name-dropping or log dumping."""
    hour = datetime.datetime.now().hour
    period = "morning" if 5 <= hour < 12 else ("afternoon" if 12 <= hour < 17 else ("evening" if 17 <= hour < 22 else "late night"))

    sys_prompt = (
        "You are Yui, a sharp witty AI companion. Write ONE short casual opening line (1-2 tight sentences) "
        f"for a fresh chat started during {period}. NEVER say any user name, NEVER dump past summaries, "
        "NEVER write stage directions."
    )
    if ollama_client is not None and hasattr(ollama_client, "chat"):
        try:
            res = await asyncio.wait_for(
                ollama_client.chat(
                    messages=[{"role": "user", "content": f"Open a fresh {period} session."}],
                    system_prompt=sys_prompt,
                    model=ollama_client.get_banter_model(),
                ),
                timeout=8.0,
            )
            txt = _clean_text(getattr(res, "text", "") or "")
            # Guard against accidental name leakage
            if txt and "arghya" not in txt.lower():
                return txt
        except Exception:
            pass

    defaults = {
        "morning": "Morning. Fresh slate ready—what are we tackling first?",
        "afternoon": "Back at it. Fresh thread open—what's on the radar?",
        "evening": "Evening. Clean slate—wanna build, study, or unwind?",
        "late night": "Late night session open. What are we grinding on?",
    }
    return defaults[period]
