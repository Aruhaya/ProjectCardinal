"""
Three-tier memory retrieval pipeline.

Tiers
-----
1. **Working context** — last N turns from the current chat session.
2. **Episodic memory**  — recent conversations (last 7 days) searched by
   semantic similarity.
3. **Semantic memory**  — all-time top-K vector search.

``get_full_context`` merges all three into one formatted block that the
router can inject into the system prompt.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import List

from config.constants import (
    EPISODIC_WINDOW_DAYS,
    SEMANTIC_TOP_K,
    WORKING_CONTEXT_TURNS,
)
from memory.chat_store import ChatStore
from memory.vector_store import VectorStore

logger = logging.getLogger("yui.memory")


class MemoryRetriever:
    """Combines VectorStore + ChatStore into a unified retrieval API."""

    def __init__(self, vector_store: VectorStore, chat_store: ChatStore) -> None:
        self._vs = vector_store
        self._cs = chat_store

    # ── Tier 1: Working context ─────────────────────────────────

    def get_working_context(self, session_id: str) -> str:
        """Return the last ``WORKING_CONTEXT_TURNS`` turns as plain text."""
        messages = self._cs.get_session_messages(
            session_id, limit=WORKING_CONTEXT_TURNS
        )
        if not messages:
            return ""

        lines: List[str] = []
        for m in messages:
            role = m["role"].capitalize()
            lines.append(f"{role}: {m['content']}")
        return "\n".join(lines)

    # ── Tier 2: Episodic memory ─────────────────────────────────

    def get_episodic_memory(self, query: str) -> str:
        """Search conversations from the last ``EPISODIC_WINDOW_DAYS`` days."""
        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=EPISODIC_WINDOW_DAYS)
        ).isoformat()

        results = self._vs.search(
            query,
            top_k=SEMANTIC_TOP_K,
            where={
                "$and": [
                    {"type": {"$in": ["conversation", "episode"]}},
                    {"timestamp": {"$gte": cutoff}},
                ]
            },
        )
        if not results:
            return ""

        lines = [f"• {r.text}" for r in results]
        return "\n".join(lines)

    # ── Tier 3: Semantic memory ─────────────────────────────────

    def get_semantic_memory(self, query: str) -> str:
        """Top-K similarity search across all stored documents."""
        results = self._vs.search(query, top_k=SEMANTIC_TOP_K)
        if not results:
            return ""

        lines = [f"• [{r.metadata.get('type', '?')}] {r.text}" for r in results]
        return "\n".join(lines)

    # ── User facts ──────────────────────────────────────────────

    def get_user_facts(self) -> str:
        """Return all biographical / preference facts as a bullet list."""
        facts = self._cs.get_all_facts()
        if not facts:
            return ""
        return "\n".join(f"• {f['fact']}" for f in facts)

    # ── Combined context ────────────────────────────────────────

    def get_full_context(self, session_id: str, query: str) -> str:
        """Build the full memory context block injected into the prompt.

        Layout::

            [User Facts]
            ...

            [Working Context – current session]
            ...

            [Episodic Memory – last 7 days]
            ...

            [Semantic Memory – all time]
            ...
        """
        sections: List[str] = []

        facts = self.get_user_facts()
        if facts:
            sections.append(f"[User Facts]\n{facts}")

        if hasattr(self._vs, "get_pinned_memories"):
            try:
                pinned = self._vs.get_pinned_memories(limit=12)
                if pinned:
                    pinned_lines = "\n".join(f"• [{p['category']}] {p['text']}" for p in pinned)
                    sections.append(f"[Pinned Long-Term Memories]\n{pinned_lines}")
            except Exception:
                logger.debug("Pinned memories retrieval skipped", exc_info=True)

        working = self.get_working_context(session_id)
        if working:
            sections.append(f"[Working Context – current session]\n{working}")

        episodic = self.get_episodic_memory(query)
        if episodic:
            sections.append(f"[Episodic Memory – last {EPISODIC_WINDOW_DAYS} days]\n{episodic}")

        semantic = self.get_semantic_memory(query)
        if semantic:
            sections.append(f"[Semantic Memory – all time]\n{semantic}")

        if not sections:
            return "(No relevant memories found.)"

        return "\n\n".join(sections)
