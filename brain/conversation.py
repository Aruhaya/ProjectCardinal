"""
Conversation history manager — keeps a sliding window of recent turns
in memory for feeding to the LLM backends.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger("yui.brain")

_DEFAULT_WINDOW = 20


@dataclass
class Turn:
    """Single conversation turn with optional metadata."""

    role: str                              # "user" | "assistant" | "system" | "tool"
    content: str
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    metadata: dict[str, Any] = field(default_factory=dict)


class ConversationManager:
    """In-memory sliding-window conversation buffer.

    Maintains the last *max_turns* turns and exposes them in the
    ``[{"role": ..., "content": ...}]`` format expected by both
    Ollama and Gemini.
    """

    def __init__(self, max_turns: int = _DEFAULT_WINDOW) -> None:
        self.max_turns = max_turns
        self._history: deque[Turn] = deque(maxlen=max_turns)

    # ── Mutations ───────────────────────────────────────

    def add_turn(
        self,
        role: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Append a turn to the conversation window."""
        self._history.append(
            Turn(role=role, content=content, metadata=metadata or {})
        )

    def clear(self) -> None:
        """Wipe the history."""
        self._history.clear()
        logger.debug("Conversation history cleared.")

    # ── Queries ─────────────────────────────────────────

    def get_history(self) -> list[dict]:
        """Return the buffered turns in LLM-ready message format.

        Returns
        -------
        list[dict]
            ``[{"role": "user", "content": "..."}, ...]``
        """
        return [{"role": t.role, "content": t.content} for t in self._history]

    def get_context_summary(self) -> str:
        """Return the last 3 turns as a compact plain-text summary.

        Useful for injecting recent context into prompts or memory queries.
        """
        recent = list(self._history)[-3:]
        if not recent:
            return "(no conversation history)"

        lines: list[str] = []
        for turn in recent:
            prefix = turn.role.capitalize()
            # Truncate very long messages in the summary
            snippet = turn.content[:200]
            if len(turn.content) > 200:
                snippet += "…"
            lines.append(f"{prefix}: {snippet}")

        return "\n".join(lines)

    # ── Properties ──────────────────────────────────────

    @property
    def turn_count(self) -> int:
        return len(self._history)

    @property
    def last_user_message(self) -> str | None:
        """Return the content of the most recent user turn, if any."""
        for turn in reversed(self._history):
            if turn.role == "user":
                return turn.content
        return None

    @property
    def last_assistant_message(self) -> str | None:
        """Return the content of the most recent assistant turn, if any."""
        for turn in reversed(self._history):
            if turn.role == "assistant":
                return turn.content
        return None

    def __len__(self) -> int:
        return len(self._history)

    def __repr__(self) -> str:
        return (
            f"ConversationManager(turns={len(self._history)}, "
            f"max={self.max_turns})"
        )
