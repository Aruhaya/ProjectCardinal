"""
Conversation summariser & fact extractor (V1 — heuristic).

For V1 we use regex/keyword heuristics to pull biographical facts from
messages.  A future version can swap this for LLM-based extraction without
changing the public interface.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List

logger = logging.getLogger("yui.memory")

# ── Heuristic patterns for fact extraction ──────────────────────
# Each tuple: (compiled regex, label template).
# Group 1 of the regex is the extracted value.
_FACT_PATTERNS: List[tuple[re.Pattern, str]] = [
    (re.compile(r"\bmy name is\s+(.+?)(?:[.,!?]|$)", re.I), "User's name is {0}"),
    (re.compile(r"\bcall me\s+(.+?)(?:[.,!?]|$)", re.I), "User prefers to be called {0}"),
    (re.compile(r"\bI(?:'m| am)\s+(?:a |an )?(.+?)(?:[.,!?]|$)", re.I), "User is {0}"),
    (re.compile(r"\bI work (?:at|for|in)\s+(.+?)(?:[.,!?]|$)", re.I), "User works at {0}"),
    (re.compile(r"\bI live (?:in|at)\s+(.+?)(?:[.,!?]|$)", re.I), "User lives in {0}"),
    (re.compile(r"\bI like\s+(.+?)(?:[.,!?]|$)", re.I), "User likes {0}"),
    (re.compile(r"\bI love\s+(.+?)(?:[.,!?]|$)", re.I), "User loves {0}"),
    (re.compile(r"\bI hate\s+(.+?)(?:[.,!?]|$)", re.I), "User dislikes {0}"),
    (re.compile(r"\bI prefer\s+(.+?)(?:[.,!?]|$)", re.I), "User prefers {0}"),
    (re.compile(r"\bmy (?:fav(?:ou?rite)?)\s+\w+\s+is\s+(.+?)(?:[.,!?]|$)", re.I), "User's favourite is {0}"),
    (re.compile(r"\bI(?:'m| am) (\d{1,3}) years old\b", re.I), "User is {0} years old"),
    (re.compile(r"\bmy birthday is\s+(.+?)(?:[.,!?]|$)", re.I), "User's birthday is {0}"),
    (re.compile(r"\bI speak\s+(.+?)(?:[.,!?]|$)", re.I), "User speaks {0}"),
    (re.compile(r"\bI study\s+(.+?)(?:[.,!?]|$)", re.I), "User studies {0}"),
    (re.compile(r"\bI studied\s+(.+?)(?:[.,!?]|$)", re.I), "User studied {0}"),
    (re.compile(r"\bI use\s+(.+?)(?:[.,!?]|$)", re.I), "User uses {0}"),
]


class Summarizer:
    """Heuristic conversation summariser and fact extractor."""

    # ── Summarise ───────────────────────────────────────────────

    @staticmethod
    def summarize_conversation(messages: List[Dict[str, Any]]) -> str:
        """Return a 2-3 sentence summary of a message list.

        Parameters
        ----------
        messages:
            Each dict must have at least ``role`` and ``content`` keys.
        """
        if not messages:
            return "No messages to summarise."

        user_msgs = [m["content"] for m in messages if m.get("role") == "user"]
        assistant_msgs = [m["content"] for m in messages if m.get("role") == "assistant"]

        total_turns = len(messages)
        topics = _extract_topic_keywords(user_msgs)
        topic_str = ", ".join(topics[:5]) if topics else "general chat"

        summary_parts = [
            f"Conversation of {total_turns} turns covering: {topic_str}.",
        ]

        if user_msgs:
            first_q = user_msgs[0][:120].strip()
            summary_parts.append(f"Started with: \"{first_q}\".")

        if assistant_msgs:
            last_a = assistant_msgs[-1][:120].strip()
            summary_parts.append(f"Ended with: \"{last_a}\".")

        return " ".join(summary_parts)

    # ── Extract facts ──────────────────────────────────────────

    @staticmethod
    def extract_facts(messages: List[Dict[str, Any]]) -> List[str]:
        """Pull biographical / preference facts from user messages.

        Returns a de-duplicated list of human-readable fact strings.
        """
        seen: set[str] = set()
        facts: List[str] = []

        for msg in messages:
            if msg.get("role") != "user":
                continue
            content = msg.get("content", "")
            for pattern, template in _FACT_PATTERNS:
                for match in pattern.finditer(content):
                    value = match.group(1).strip()
                    if not value or len(value) < 2:
                        continue
                    fact = template.format(value)
                    normalised = fact.lower()
                    if normalised not in seen:
                        seen.add(normalised)
                        facts.append(fact)

        logger.debug("Extracted %d facts from %d messages", len(facts), len(messages))
        return facts


# ── Private helpers ─────────────────────────────────────────────

def _extract_topic_keywords(texts: List[str], max_keywords: int = 8) -> List[str]:
    """Cheap keyword extraction: pick the most frequent non-stopword tokens."""
    _STOPWORDS = {
        "i", "me", "my", "we", "you", "your", "it", "its", "the", "a", "an",
        "is", "are", "was", "were", "be", "been", "being", "have", "has",
        "had", "do", "does", "did", "will", "would", "could", "should",
        "can", "may", "might", "shall", "to", "of", "in", "for", "on",
        "with", "at", "by", "from", "as", "into", "about", "that", "this",
        "which", "who", "whom", "what", "where", "when", "how", "not", "no",
        "but", "or", "and", "if", "so", "just", "than", "then", "also",
        "very", "too", "much", "more", "most", "some", "any", "all",
        "each", "every", "both", "few", "many", "such", "own", "same",
        "other", "only", "really", "there", "here", "up", "out", "just",
        "don", "don't", "doesn", "doesn't", "didn", "didn't", "won",
        "won't", "wouldn", "wouldn't", "shouldn", "shouldn't", "couldn",
        "couldn't", "like", "want", "know", "think", "need", "get",
        "got", "make", "go", "going", "see", "say", "said", "tell",
        "told", "ask", "asked", "yeah", "yes", "no", "ok", "okay",
        "hey", "hi", "hello", "thanks", "thank", "please",
    }

    freq: dict[str, int] = {}
    for text in texts:
        for tok in re.findall(r"[a-zA-Z]{3,}", text.lower()):
            if tok not in _STOPWORDS:
                freq[tok] = freq.get(tok, 0) + 1

    ranked = sorted(freq, key=freq.__getitem__, reverse=True)
    return ranked[:max_keywords]
