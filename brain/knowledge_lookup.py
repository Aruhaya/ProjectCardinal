"""
Shared On-Demand Diary & Memory Lookup Protocol (Max 1 Hop).

Used by both Highlight & Summon and Main Chat so generic queries make zero
diary/ChromaDB reads, while personal queries self-assess and fetch on demand.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Callable, Coroutine, Optional

from config.settings import get_settings

logger = logging.getLogger("yui.lookup")

LOOKUP_PROTOCOL_INSTRUCTION = (
    "You do NOT have the user's diary (yuidiary.txt) or full ChromaDB personal archive loaded by default. "
    "If the request requires personal facts (address, DOB, contacts, saved notes, personal details, past projects, "
    "or 'what you know about me') and you are not 100% certain, output ONLY one lookup tag and nothing else: "
    "[CHECK_DIARY], [CHECK_MEMORY: <short query>], or [CHECK_BOTH: <short query>]. "
    "Otherwise answer directly WITHOUT outputting any tag."
)

_TAG_RE = re.compile(r"\[(CHECK_DIARY|CHECK_MEMORY|CHECK_BOTH)(?:\s*:\s*([^\]]+))?\]", re.IGNORECASE)

_EXPLICIT_PERSONAL_HINTS = (
    "what you know about me",
    "whatever you know about me",
    "check your diary",
    "from your diary",
    "in your diary",
    "my address",
    "my details",
    "my info",
    "my personal",
    "from your notes",
    "my birthday",
    "my dob",
    "my phone",
    "who am i",
)

_HEDGE_SIGNALS = (
    "don't have",
    "do not have",
    "cannot access",
    "can't access",
    "no information",
    "not sure",
    "don't know",
    "do not know",
    "unable to access",
    "haven't been provided",
    "nothing saved",
)


def strip_lookup_tags(text: str) -> str:
    """Defensively strip any stray [CHECK_*] tags so raw tags never reach UI/TTS."""
    cleaned = _TAG_RE.sub("", text or "")
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _redact_diary_pii(content: str) -> str:
    filtered_lines: list[str] = []
    skip_next = False
    for ln in (content or "").splitlines():
        u = ln.strip().upper()
        if u.startswith(("ADDRESS:", "PERSONAL INFORMATION:", "DATE OF BIRTH:", "PHONE:")):
            skip_next = u.endswith(":")
            continue
        if skip_next:
            skip_next = False
            continue
        filtered_lines.append(ln)
    return "\n".join(filtered_lines).strip()


async def perform_knowledge_lookup(
    need_diary: bool,
    need_memory: bool,
    memory_query: str,
    *,
    vector_store: Any = None,
    chat_store: Any = None,
    redact_pii: bool = False,
) -> tuple[str, list[str]]:
    """Fetch diary and/or ChromaDB/facts context on demand."""
    logger.info("On-demand lookup triggered: diary=%s, memory=%s", need_diary, need_memory)
    sources_checked: list[str] = []
    blocks: list[str] = []

    if need_diary:
        sources_checked.append("diary")
        try:
            from tools.tier1_tools import read_diary
            raw_diary = await read_diary()
            if raw_diary and "currently empty" not in raw_diary.lower():
                diary_txt = _redact_diary_pii(raw_diary) if redact_pii else raw_diary
                if diary_txt:
                    blocks.append(f"Diary Notes:\n{diary_txt}")
        except Exception as exc:
            logger.debug("On-demand diary read failed: %s", exc)

    if need_memory:
        sources_checked.append("memory")
        mem_lines: list[str] = []
        vs = vector_store
        if vs is None:
            try:
                from memory.autonomous_memory import get_shared_vector_store
                vs = get_shared_vector_store()
            except Exception:
                vs = None
        if vs is not None:
            seen_docs: set[str] = set()
            if hasattr(vs, "get_pinned_memories"):
                try:
                    pinned_hits = await asyncio.to_thread(vs.get_pinned_memories, 8)
                    for p in pinned_hits or []:
                        ptxt = str((p.get("text") if isinstance(p, dict) else getattr(p, "text", "")) or "").strip()
                        pcat = str((p.get("category") if isinstance(p, dict) else "general") or "general")
                        if ptxt and ptxt.lower() not in seen_docs:
                            seen_docs.add(ptxt.lower())
                            mem_lines.append(f"- [PINNED/{pcat}] {ptxt}")
                except Exception as exc:
                    logger.debug("On-demand pinned Chroma read failed: %s", exc)

            if hasattr(vs, "search"):
                try:
                    hits = await asyncio.to_thread(vs.search, memory_query or "user personal details", 6)
                    for h in hits or []:
                        doc = str(
                            (h.get("document") or h.get("text"))
                            if isinstance(h, dict)
                            else getattr(h, "text", "")
                        ).strip()
                        if doc and doc.lower() not in seen_docs:
                            seen_docs.add(doc.lower())
                            mem_lines.append(f"- {doc}")
                except Exception as exc:
                    logger.debug("On-demand Chroma search failed: %s", exc)

        if chat_store is not None and hasattr(chat_store, "get_all_facts"):
            try:
                facts = await asyncio.to_thread(chat_store.get_all_facts)
                for f in (facts or [])[-12:]:
                    ftxt = str(f.get("fact") or "").strip()
                    if ftxt and f"- {ftxt}" not in mem_lines:
                        mem_lines.append(f"- {ftxt}")
            except Exception as exc:
                logger.debug("On-demand SQLite facts read failed: %s", exc)

        if mem_lines:
            blocks.append("Saved Memory Facts:\n" + "\n".join(mem_lines[:14]))

    return "\n\n".join(blocks).strip(), sources_checked


def is_explicit_personal_request(text: str) -> bool:
    low = " ".join((text or "").lower().split())
    return any(hint in low for hint in _EXPLICIT_PERSONAL_HINTS)


def _should_trigger_safety_fallback(user_query: str, pass1_text: str) -> bool:
    if not is_explicit_personal_request(user_query):
        return False
    low = (pass1_text or "").lower()
    return any(sig in low for sig in _HEDGE_SIGNALS)


async def run_with_on_demand_lookup(
    *,
    user_query: str,
    generate_pass1: Callable[[str], Coroutine[Any, Any, str]],
    generate_pass2: Callable[[str, str], Coroutine[Any, Any, str]],
    vector_store: Any = None,
    chat_store: Any = None,
    redact_pii: bool = False,
) -> tuple[str, list[str]]:
    """Run max-1-hop self-assessment lookup protocol across Pass 1 and optional Pass 2."""
    raw_p1 = (await generate_pass1(LOOKUP_PROTOCOL_INSTRUCTION) or "").strip()

    match = _TAG_RE.search(raw_p1)
    need_diary = False
    need_memory = False
    mem_query = user_query

    if match:
        tag = match.group(1).upper()
        arg = (match.group(2) or "").strip()
        if tag == "CHECK_DIARY":
            need_diary = True
        elif tag == "CHECK_MEMORY":
            need_memory = True
            mem_query = arg or user_query
        else:
            need_diary = True
            need_memory = True
            mem_query = arg or user_query
    elif _should_trigger_safety_fallback(user_query, raw_p1):
        need_diary = True
        need_memory = True

    if not need_diary and not need_memory:
        return strip_lookup_tags(raw_p1), []

    context_block, sources_checked = await perform_knowledge_lookup(
        need_diary=need_diary,
        need_memory=need_memory,
        memory_query=mem_query,
        vector_store=vector_store,
        chat_store=chat_store,
        redact_pii=redact_pii,
    )
    if not context_block:
        context_block = "No saved diary or memory entries matched."

    raw_p2 = (await generate_pass2(LOOKUP_PROTOCOL_INSTRUCTION, context_block) or "").strip()
    return strip_lookup_tags(raw_p2), sources_checked
