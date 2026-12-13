"""Persistent SQLite reminders store + tool registration."""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from config.constants import TIER_AUTO
from config.settings import PROJECT_ROOT
from tools.registry import ToolDefinition, ToolRegistry

logger = logging.getLogger("yui.memory.reminders")


def _parse_trigger(trigger_iso_or_minutes: str | int | float) -> str:
    """Parse an ISO timestamp or relative minutes into an ISO-8601 UTC string."""
    now = datetime.now(timezone.utc)
    if isinstance(trigger_iso_or_minutes, (int, float)):
        return (now + timedelta(minutes=float(trigger_iso_or_minutes))).isoformat()

    raw = str(trigger_iso_or_minutes).strip()
    if raw.lower().endswith("m") and raw[:-1].replace(".", "", 1).isdigit():
        return (now + timedelta(minutes=float(raw[:-1]))).isoformat()
    if raw.replace(".", "", 1).isdigit():
        return (now + timedelta(minutes=float(raw))).isoformat()

    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


class ReminderStore:
    """Lightweight SQLite store for persistent reminders."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else (PROJECT_ROOT / "data" / "reminders.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    trigger_at TEXT NOT NULL,
                    completed INTEGER NOT NULL DEFAULT 0,
                    notified INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def add_reminder(self, title: str, trigger_iso_or_minutes: str | int | float) -> dict[str, Any]:
        trigger_at = _parse_trigger(trigger_iso_or_minutes)
        created_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO reminders (title, trigger_at, completed, notified, created_at) VALUES (?, ?, 0, 0, ?)",
                (title, trigger_at, created_at),
            )
            conn.commit()
            rid = cur.lastrowid
        logger.info("Added reminder #%s: %s (trigger=%s)", rid, title, trigger_at)
        return {
            "id": rid,
            "title": title,
            "trigger_at": trigger_at,
            "completed": False,
            "notified": False,
            "created_at": created_at,
        }

    def list_reminders(self, include_completed: bool = False) -> list[dict[str, Any]]:
        query = "SELECT id, title, trigger_at, completed, notified, created_at FROM reminders"
        if not include_completed:
            query += " WHERE completed = 0"
        query += " ORDER BY trigger_at ASC"
        with self._connect() as conn:
            rows = conn.execute(query).fetchall()
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "trigger_at": r["trigger_at"],
                "completed": bool(r["completed"]),
                "notified": bool(r["notified"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def complete_reminder(self, reminder_id: int) -> dict[str, Any]:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE reminders SET completed = 1, notified = 1 WHERE id = ?",
                (int(reminder_id),),
            )
            conn.commit()
            if cur.rowcount == 0:
                raise ValueError(f"Reminder #{reminder_id} not found")
        logger.info("Completed reminder #%s", reminder_id)
        return {"id": int(reminder_id), "completed": True}

    def get_due_reminders(self) -> list[dict[str, Any]]:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, title, trigger_at, completed, notified, created_at
                FROM reminders
                WHERE completed = 0 AND notified = 0 AND trigger_at <= ?
                ORDER BY trigger_at ASC
                """,
                (now_iso,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "trigger_at": r["trigger_at"],
                "completed": False,
                "notified": False,
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def mark_notified(self, reminder_id: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE reminders SET notified = 1 WHERE id = ?",
                (int(reminder_id),),
            )
            conn.commit()


def register_reminder_tools(
    registry: ToolRegistry, store: ReminderStore | None = None
) -> ReminderStore:
    """Register add_reminder, list_reminders, and complete_reminder tools."""
    reminder_store = store or ReminderStore()

    async def _add(title: str, trigger_iso_or_minutes: str) -> dict[str, Any]:
        return reminder_store.add_reminder(title, trigger_iso_or_minutes)

    async def _list(include_completed: bool = False) -> list[dict[str, Any]]:
        return reminder_store.list_reminders(include_completed=include_completed)

    async def _complete(id: int) -> dict[str, Any]:
        return reminder_store.complete_reminder(id)

    registry.register(ToolDefinition(
        name="add_reminder",
        description="Add a persistent reminder with a title and trigger time (ISO timestamp or minutes from now).",
        parameters={
            "properties": {
                "title": {"type": "string", "description": "Reminder title"},
                "trigger_iso_or_minutes": {
                    "type": "string",
                    "description": "ISO-8601 timestamp or relative minutes (e.g. '15' or '15m')",
                },
            },
            "required": ["title", "trigger_iso_or_minutes"],
        },
        tier=TIER_AUTO,
        handler=_add,
        category="productivity",
    ))

    registry.register(ToolDefinition(
        name="list_reminders",
        description="List active (or all) persistent reminders.",
        parameters={
            "properties": {
                "include_completed": {
                    "type": "boolean",
                    "description": "Whether to include completed reminders",
                },
            },
            "required": [],
        },
        tier=TIER_AUTO,
        handler=_list,
        category="productivity",
    ))

    registry.register(ToolDefinition(
        name="complete_reminder",
        description="Mark a reminder as completed by its numeric ID.",
        parameters={
            "properties": {
                "id": {"type": "integer", "description": "Reminder ID"},
            },
            "required": ["id"],
        },
        tier=TIER_AUTO,
        handler=_complete,
        category="productivity",
    ))

    return reminder_store
