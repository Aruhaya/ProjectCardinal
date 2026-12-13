"""
SQLite-backed chat history & fact store.

Keeps every message (grouped by session) and extracted biographical facts
so they survive restarts without touching the vector DB.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from config.settings import get_settings

logger = logging.getLogger("yui.memory")

_PROJECT_ROOT = Path(get_settings().yui_workspace_root)
_DEFAULT_DB = _PROJECT_ROOT / "data" / "chat_history.db"


class ChatStore:
    """Thin SQLite wrapper for chat messages and extracted facts."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._db_path = Path(db_path) if db_path else _DEFAULT_DB
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._create_tables()
        logger.info("ChatStore opened at %s", self._db_path)

    # ── Schema ──────────────────────────────────────────────────

    def _create_tables(self) -> None:
        with self._conn:
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id  TEXT    NOT NULL,
                    role        TEXT    NOT NULL,
                    content     TEXT    NOT NULL,
                    timestamp   TEXT    NOT NULL,
                    metadata    TEXT
                )
            """)
            self._conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_messages_session
                    ON messages(session_id)
            """)
            self._conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_messages_timestamp
                    ON messages(timestamp)
            """)
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS facts (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    fact        TEXT    NOT NULL,
                    source      TEXT    NOT NULL,
                    confidence  REAL    NOT NULL DEFAULT 1.0,
                    created_at  TEXT    NOT NULL,
                    updated_at  TEXT    NOT NULL
                )
            """)
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS session_summaries (
                    session_id    TEXT PRIMARY KEY,
                    started_at    TEXT NOT NULL,
                    ended_at      TEXT NOT NULL,
                    turn_count    INTEGER NOT NULL DEFAULT 0,
                    summary       TEXT NOT NULL,
                    open_threads  TEXT,
                    last_topics   TEXT
                )
            """)

    # ── Messages API ────────────────────────────────────────────

    def save_message(
        self,
        session_id: str,
        role: str,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Persist a single chat message. Returns the row id."""
        now = datetime.now(timezone.utc).isoformat()
        meta_json = json.dumps(metadata) if metadata else None
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO messages (session_id, role, content, timestamp, metadata) "
                "VALUES (?, ?, ?, ?, ?)",
                (session_id, role, content, now, meta_json),
            )
        return cur.lastrowid  # type: ignore[return-value]

    def get_session_messages(
        self, session_id: str, limit: int = 50
    ) -> List[Dict[str, Any]]:
        """Return the most recent *limit* messages for a session."""
        rows = self._conn.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
        return [_row_to_dict(r) for r in reversed(rows)]

    def get_recent_messages(self, hours: int = 24) -> List[Dict[str, Any]]:
        """Return all messages from the last *hours* hours."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        rows = self._conn.execute(
            "SELECT * FROM messages WHERE timestamp >= ? ORDER BY id ASC",
            (cutoff,),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]

    # ── Facts API ───────────────────────────────────────────────

    def save_fact(
        self, fact: str, source: str, confidence: float = 1.0
    ) -> int:
        """Insert a biographical / preference fact. Returns the row id."""
        now = datetime.now(timezone.utc).isoformat()
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO facts (fact, source, confidence, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (fact, source, confidence, now, now),
            )
        logger.debug("Saved fact: %s", fact[:80])
        return cur.lastrowid  # type: ignore[return-value]

    def get_all_facts(self) -> List[Dict[str, Any]]:
        """Return every stored fact."""
        rows = self._conn.execute(
            "SELECT * FROM facts ORDER BY created_at ASC"
        ).fetchall()
        return [_row_to_dict(r) for r in rows]

    def search_facts(self, query: str) -> List[Dict[str, Any]]:
        """Simple LIKE search over fact text."""
        pattern = f"%{query}%"
        rows = self._conn.execute(
            "SELECT * FROM facts WHERE fact LIKE ? ORDER BY confidence DESC",
            (pattern,),
        ).fetchall()
        return [_row_to_dict(r) for r in rows]

    # ── Session Continuity API ───────────────────────────────────

    def upsert_session_summary(
        self,
        session_id: str,
        started_at: str,
        ended_at: str,
        turn_count: int,
        summary: str,
        open_threads: str = "",
        last_topics: str = "",
    ) -> None:
        """Persist or update a finished session's continuity brief."""
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO session_summaries (
                    session_id, started_at, ended_at, turn_count, summary, open_threads, last_topics
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    ended_at = excluded.ended_at,
                    turn_count = excluded.turn_count,
                    summary = excluded.summary,
                    open_threads = excluded.open_threads,
                    last_topics = excluded.last_topics
                """,
                (session_id, started_at, ended_at, int(turn_count), summary, open_threads, last_topics),
            )

    def get_recent_session_summaries(
        self, exclude_session_id: str | None = None, limit: int = 3
    ) -> List[Dict[str, Any]]:
        """Return latest *limit* session summaries (excluding active session if given)."""
        if exclude_session_id:
            rows = self._conn.execute(
                "SELECT * FROM session_summaries WHERE session_id != ? ORDER BY ended_at DESC LIMIT ?",
                (exclude_session_id, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM session_summaries ORDER BY ended_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [_row_to_dict(r) for r in rows]

    def delete_session_summary(self, session_id: str) -> bool:
        """Delete a stored rolling summary by session_id; return True if removed."""
        with self._conn:
            cur = self._conn.execute(
                "DELETE FROM session_summaries WHERE session_id = ?",
                (session_id,),
            )
            return cur.rowcount > 0

    def get_last_active_session(self) -> Optional[Dict[str, Any]]:
        """Return the most recent session_id and its latest message timestamp."""
        row = self._conn.execute(
            "SELECT session_id, MAX(timestamp) AS last_timestamp, COUNT(*) AS message_count "
            "FROM messages GROUP BY session_id ORDER BY last_timestamp DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    def get_latest_previous_session_messages(
        self, exclude_session_id: str | None = None, max_messages: int = 8
    ) -> tuple[str | None, List[Dict[str, Any]]]:
        """Return (session_id, recent messages) from the most recent non-excluded session."""
        if exclude_session_id:
            row = self._conn.execute(
                "SELECT session_id FROM messages WHERE session_id != ? ORDER BY id DESC LIMIT 1",
                (exclude_session_id,),
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT session_id FROM messages ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None, []
        prev_sid = str(row["session_id"])
        msgs = self.get_session_messages(prev_sid, limit=max_messages)
        return prev_sid, msgs

    # ── Lifecycle ───────────────────────────────────────────────

    def close(self) -> None:
        self._conn.close()


# ── Helpers ─────────────────────────────────────────────────────

def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    if "metadata" in d and d["metadata"]:
        try:
            d["metadata"] = json.loads(d["metadata"])
        except (json.JSONDecodeError, TypeError):
            pass
    return d
