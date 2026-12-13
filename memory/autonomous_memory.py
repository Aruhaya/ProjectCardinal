"""
Autonomous Long-Term Memory: heuristic gating, atomic fact extraction,
cosine deduplication, and explicit recall/remember helpers.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from config.settings import get_settings

logger = logging.getLogger("yui.memory")

_TRIVIAL_MESSAGES = {
    "hi", "hey", "hello", "yo", "sup", "ok", "okay", "k", "kk", "thanks",
    "thank you", "cool", "nice", "lol", "lmao", "yes", "no", "yep", "nope",
    "bye", "goodnight", "gm", "gn",
}

_DURABLE_SIGNALS = (
    "i'm ", "i am ", "im ", "my ", "we're ", "we are ", "building", "working on",
    "team", "exam", "quiz", "submission", "deadline", "project", "game jam",
    "prefer", "favorite", "favourite", "love ", "hate ", "birthday", "live in",
    "studying", "goal", "want to ", "planning to ", "tomorrow", "next week",
)

_SHARED_VECTOR_STORE: Any = None


def set_shared_vector_store(vs: Any) -> None:
    global _SHARED_VECTOR_STORE
    _SHARED_VECTOR_STORE = vs


def get_shared_vector_store():
    global _SHARED_VECTOR_STORE
    if _SHARED_VECTOR_STORE is None:
        from memory.vector_store import VectorStore
        _SHARED_VECTOR_STORE = VectorStore()
    return _SHARED_VECTOR_STORE


def should_extract_memory(user_msg: str) -> bool:
    """Fast heuristic gate: skip greetings & pure OS commands."""
    raw = (user_msg or "").strip()
    if not raw:
        return False
    low = re.sub(r"[.!?,]+$", "", raw.lower()).strip()
    if low in _TRIVIAL_MESSAGES:
        return False

    words = low.split()
    if len(words) < 4:
        return False
    if words[0] in {"open", "close", "mute", "unmute", "pause", "play", "next", "focus", "minimize", "maximize"}:
        return False

    return any(sig in low for sig in _DURABLE_SIGNALS) or len(words) >= 8


def _parse_facts_json(raw_text: str) -> list[dict[str, str]]:
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
    s = cleaned.find("[")
    e = cleaned.rfind("]")
    if s != -1 and e != -1 and e >= s:
        cleaned = cleaned[s : e + 1]
    data = json.loads(cleaned)
    if not isinstance(data, list):
        return []
    out: list[dict[str, str]] = []
    for item in data:
        if isinstance(item, dict) and str(item.get("fact", "")).strip():
            out.append({
                "fact": str(item["fact"]).strip(),
                "category": str(item.get("category") or "personal").strip().lower(),
            })
    return out


async def extract_atomic_facts(user_msg: str, assistant_reply: str) -> list[dict[str, str]]:
    """Extract concise durable atomic facts using Gemini 3.5 Flash Lite (Ollama fallback)."""
    settings = get_settings()
    prompt = (
        "Extract ONLY durable personal facts, projects, teammates, upcoming exam dates, "
        "long-term goals, or preferences about Arghya from this exchange.\n"
        "Skip temporary chatter, greetings, generic OS commands, or assistant filler.\n"
        "Return STRICT JSON ONLY: a JSON array of objects "
        '[{"fact": "Arghya is ...", "category": "project|exam|personal|preference|goal|deadline"}].\n'
        "Return [] if nothing durable was shared.\n\n"
        f"User: {user_msg}\nAssistant: {assistant_reply[:400]}"
    )

    if settings.gemini_api_key:
        try:
            import asyncio
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=settings.gemini_api_key)
            resp = await asyncio.to_thread(
                client.models.generate_content,
                model=settings.gemini_lite_model or "gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            )
            if resp and resp.text:
                return _parse_facts_json(resp.text)
        except Exception as exc:
            logger.debug("Gemini memory extraction failed (%s); falling back to Ollama", exc)

    try:
        from brain.ollama_client import OllamaClient

        ollama = OllamaClient()
        reply = await ollama.chat(
            [
                {"role": "system", "content": "Output ONLY valid JSON arrays. No prose."},
                {"role": "user", "content": prompt},
            ],
            model=ollama.get_banter_model(),
            tools=None,
        )
        if reply:
            return _parse_facts_json(reply)
    except Exception as exc:
        logger.debug("Ollama memory extraction failed: %s", exc)

    return []


async def extract_and_store_memory(
    vector_store: Any,
    user_msg: str,
    assistant_reply: str,
    chat_store: Any = None,
) -> dict[str, Any]:
    """Non-blocking background hook to extract and store novel long-term facts."""
    if vector_store is None or not should_extract_memory(user_msg):
        return {"skipped": True, "extracted": 0, "stored": 0}

    facts = await extract_atomic_facts(user_msg, assistant_reply)
    stored_items: list[dict[str, Any]] = []
    skipped_dups = 0

    for item in facts:
        res = vector_store.add_fact_if_novel(
            fact=item["fact"],
            category=item.get("category", "personal"),
            source="auto_memory",
        )
        if res.get("stored"):
            stored_items.append(res)
            if chat_store is not None and hasattr(chat_store, "save_fact"):
                try:
                    chat_store.save_fact(res["fact"], category=res["category"])
                except Exception:
                    pass
        else:
            skipped_dups += 1

    return {
        "skipped": False,
        "extracted": len(facts),
        "stored": len(stored_items),
        "skipped_duplicates": skipped_dups,
        "items": stored_items,
    }
