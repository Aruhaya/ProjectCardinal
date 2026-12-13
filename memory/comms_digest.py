"""
Persistent SQLite Comms Digest & Rollover Task Ledger (`data/comms_digest.db`).

Tracks deduplicated Gmail IMAP + WhatsApp Desktop messages, extracted actionable
tasks/deadlines/replies across days ("carried over from yesterday"), sweep history,
and exports sanitized snapshots (`data/morning_snapshot.json`) for morning/cloud delivery.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any, Optional

from config.settings import PROJECT_ROOT

logger = logging.getLogger("yui.comms_digest")

DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "comms_digest.db"
DEFAULT_SNAPSHOT_PATH = PROJECT_ROOT / "data" / "morning_snapshot.json"
DEFAULT_PLANNER_MIRROR_PATH = PROJECT_ROOT / "data" / "planner_mirror.json"


def sanitize_no_namedrop(text: str) -> str:
    """Strip user proper names so generated briefings and Telegram pushes never name-drop."""
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    if not cleaned:
        return ""
    cleaned = re.sub(r"\b(?:User\s+)?Arghya(?:'s)?\b[:,]?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bAnanta(?:'s)?\b[:,]?\s*", "", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()


def make_message_id(
    source: str,
    chat_name: str,
    sender: str,
    sent_at: str,
    body: str,
) -> str:
    raw = "|".join([
        (source or "").strip().lower(),
        (chat_name or "").strip().lower(),
        (sender or "").strip().lower(),
        (sent_at or "").strip(),
        (body or "").strip()[:120],
    ])
    return hashlib.sha1(raw.encode("utf-8", errors="replace")).hexdigest()


def make_action_item_hash(source: str, chat_name: str, title: str, due_date: str) -> str:
    norm_title = re.sub(r"\s+", " ", sanitize_no_namedrop(title).lower()).strip()
    raw = f"{(source or '').strip().lower()}|{(chat_name or '').strip().lower()}|{norm_title}|{(due_date or '').strip()}"
    return hashlib.sha1(raw.encode("utf-8", errors="replace")).hexdigest()


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {k: row[k] for k in row.keys()}


class CommsDigestStore:
    """Thread-safe SQLite store for deduplicated comms messages and rollover action items."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                chat_name TEXT DEFAULT '',
                sender TEXT DEFAULT '',
                subject TEXT DEFAULT '',
                body TEXT DEFAULT '',
                sent_at TEXT DEFAULT '',
                scanned_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_messages_source_scanned
                ON messages(source, scanned_at DESC);

            CREATE TABLE IF NOT EXISTS action_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_hash TEXT UNIQUE,
                source TEXT NOT NULL,
                chat_name TEXT DEFAULT '',
                title TEXT NOT NULL,
                due_date TEXT DEFAULT '',
                due_time TEXT DEFAULT '',
                priority TEXT DEFAULT 'medium',
                status TEXT NOT NULL DEFAULT 'open',
                created_date TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_action_items_status_date
                ON action_items(status, created_date, due_date);

            CREATE TABLE IF NOT EXISTS sweep_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                completed_at TEXT NOT NULL,
                trigger_source TEXT NOT NULL,
                gmail_count INTEGER DEFAULT 0,
                whatsapp_chats INTEGER DEFAULT 0,
                whatsapp_messages INTEGER DEFAULT 0,
                items_extracted INTEGER DEFAULT 0,
                status TEXT NOT NULL,
                error TEXT DEFAULT ''
            );
            """
        )

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def upsert_messages(self, records: list[dict[str, Any]]) -> dict[str, int]:
        """Insert deduplicated messages cleanly; returns {'total': n, 'inserted': k}."""
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        inserted = 0
        total = 0
        with self._lock:
            with self._conn:
                for rec in records:
                    source = str(rec.get("source") or "unknown").strip().lower()
                    chat_name = str(rec.get("chat_name") or "").strip()[:160]
                    sender = str(rec.get("sender") or "").strip()[:160]
                    subject = str(rec.get("subject") or "").strip()[:240]
                    body = str(rec.get("body") or "").strip()[:2000]
                    sent_at = str(rec.get("sent_at") or "").strip()[:64]
                    if not (subject or body):
                        continue
                    total += 1
                    mid = str(rec.get("id") or "").strip() or make_message_id(
                        source, chat_name, sender, sent_at, body or subject
                    )
                    cur = self._conn.execute(
                        """
                        INSERT OR IGNORE INTO messages
                        (id, source, chat_name, sender, subject, body, sent_at, scanned_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (mid, source, chat_name, sender, subject, body, sent_at, now_iso),
                    )
                    if cur.rowcount and cur.rowcount > 0:
                        inserted += 1
        return {"total": total, "inserted": inserted}

    def list_recent_messages(
        self,
        source: Optional[str] = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if source:
                rows = self._conn.execute(
                    "SELECT * FROM messages WHERE source = ? ORDER BY scanned_at DESC, sent_at DESC LIMIT ?",
                    (source.lower(), limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM messages ORDER BY scanned_at DESC, sent_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [_row_to_dict(r) for r in rows]

    def upsert_action_items(
        self,
        items: list[dict[str, Any]],
        today_str: Optional[str] = None,
    ) -> int:
        """Persist extracted action items cleanly without resurrecting completed items."""
        today = today_str or datetime.datetime.now().strftime("%Y-%m-%d")
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        added_or_updated = 0
        with self._lock:
            with self._conn:
                for it in items:
                    title = sanitize_no_namedrop(str(it.get("title") or ""))[:240]
                    if not title:
                        continue
                    source = str(it.get("source") or "comms").strip().lower()
                    chat_name = sanitize_no_namedrop(str(it.get("chat_name") or ""))[:120]
                    due_date = str(it.get("due_date") or "").strip()[:32]
                    due_time = str(it.get("due_time") or "").strip()[:32]
                    priority = str(it.get("priority") or "medium").strip().lower()
                    if priority not in {"high", "medium", "low"}:
                        priority = "medium"
                    created_date = str(it.get("created_date") or today).strip()[:16]
                    item_hash = make_action_item_hash(source, chat_name, title, due_date)

                    existing = self._conn.execute(
                        "SELECT id, status FROM action_items WHERE item_hash = ?",
                        (item_hash,),
                    ).fetchone()
                    if existing is not None:
                        if str(existing["status"]) == "done":
                            continue
                        self._conn.execute(
                            """
                            UPDATE action_items
                            SET due_time = CASE WHEN ? != '' THEN ? ELSE due_time END,
                                priority = ?,
                                updated_at = ?
                            WHERE id = ?
                            """,
                            (due_time, due_time, priority, now_iso, int(existing["id"])),
                        )
                        added_or_updated += 1
                    else:
                        self._conn.execute(
                            """
                            INSERT INTO action_items
                            (item_hash, source, chat_name, title, due_date, due_time, priority, status, created_date, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
                            """,
                            (item_hash, source, chat_name, title, due_date, due_time, priority, created_date, now_iso),
                        )
                        added_or_updated += 1
        return added_or_updated

    def list_action_items(self, status: Optional[str] = "open", limit: int = 60) -> list[dict[str, Any]]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    """
                    SELECT * FROM action_items
                    WHERE status = ?
                    ORDER BY
                        CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END,
                        CASE WHEN due_date = '' THEN '9999-12-31' ELSE due_date END ASC,
                        id DESC
                    LIMIT ?
                    """,
                    (status, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM action_items ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [_row_to_dict(r) for r in rows]

    def mark_action_item_done(self, task_id_or_title: int | str) -> Optional[dict[str, Any]]:
        """Mark an open action item as 'done' by integer ID or case-insensitive title substring."""
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        target_str = str(task_id_or_title or "").strip()
        if not target_str:
            return None

        with self._lock:
            with self._conn:
                row = None
                if target_str.isdigit():
                    row = self._conn.execute(
                        "SELECT * FROM action_items WHERE id = ?",
                        (int(target_str),),
                    ).fetchone()
                if row is None:
                    open_rows = self._conn.execute(
                        "SELECT * FROM action_items WHERE status = 'open' ORDER BY id DESC"
                    ).fetchall()
                    q_low = target_str.lower()
                    for cand in open_rows:
                        if q_low in str(cand["title"] or "").lower() or q_low in str(cand["chat_name"] or "").lower():
                            row = cand
                            break
                if row is None:
                    return None
                self._conn.execute(
                    "UPDATE action_items SET status = 'done', updated_at = ? WHERE id = ?",
                    (now_iso, int(row["id"])),
                )
                updated = self._conn.execute(
                    "SELECT * FROM action_items WHERE id = ?",
                    (int(row["id"]),),
                ).fetchone()
                return _row_to_dict(updated) if updated else None

    def record_sweep_run(
        self,
        *,
        started_at: str,
        completed_at: str,
        trigger_source: str,
        gmail_count: int = 0,
        whatsapp_chats: int = 0,
        whatsapp_messages: int = 0,
        items_extracted: int = 0,
        status: str = "ok",
        error: str = "",
    ) -> int:
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    """
                    INSERT INTO sweep_runs
                    (started_at, completed_at, trigger_source, gmail_count, whatsapp_chats, whatsapp_messages, items_extracted, status, error)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        started_at,
                        completed_at,
                        trigger_source,
                        int(gmail_count),
                        int(whatsapp_chats),
                        int(whatsapp_messages),
                        int(items_extracted),
                        status,
                        str(error or "")[:400],
                    ),
                )
                return int(cur.lastrowid or 0)

    def get_last_sweep_run(self, trigger_source: Optional[str] = None) -> Optional[dict[str, Any]]:
        with self._lock:
            if trigger_source:
                row = self._conn.execute(
                    "SELECT * FROM sweep_runs WHERE trigger_source = ? ORDER BY id DESC LIMIT 1",
                    (trigger_source,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT * FROM sweep_runs ORDER BY id DESC LIMIT 1"
                ).fetchone()
        return _row_to_dict(row) if row else None

    def get_rollover_and_today_briefing(
        self,
        today_str: Optional[str] = None,
        planner_mirror_path: Optional[Path] = None,
    ) -> dict[str, Any]:
        """Build structured rollover leftovers, 48h deadlines, urgent comms, and planner tasks."""
        today_dt = (
            datetime.datetime.strptime(today_str, "%Y-%m-%d").date()
            if today_str
            else datetime.datetime.now().date()
        )
        today = today_dt.strftime("%Y-%m-%d")
        horizon_48h = (today_dt + datetime.timedelta(days=2)).strftime("%Y-%m-%d")

        open_items = self.list_action_items(status="open", limit=100)
        carried_over: list[dict[str, Any]] = []
        due_soon: list[dict[str, Any]] = []
        for item in open_items:
            cdate = str(item.get("created_date") or "")
            ddate = str(item.get("due_date") or "")
            if cdate and cdate < today:
                carried_over.append(item)
            elif (ddate and ddate <= horizon_48h) or cdate >= today:
                due_soon.append(item)

        recent_msgs = self.list_recent_messages(limit=20)
        urgent_messages: list[dict[str, Any]] = []
        urgent_kw = ("urgent", "deadline", "tomorrow", "today", "exam", "test", "quiz", "submit", "submission", "notice", "important", "assignment", "reschedule", "cancel")
        for msg in recent_msgs:
            blob = f"{msg.get('subject', '')} {msg.get('body', '')}".lower()
            is_urgent = any(k in blob for k in urgent_kw)
            if is_urgent or len(urgent_messages) < 5:
                urgent_messages.append({
                    "id": msg.get("id"),
                    "source": msg.get("source"),
                    "chat_name": sanitize_no_namedrop(str(msg.get("chat_name") or "")),
                    "sender": sanitize_no_namedrop(str(msg.get("sender") or "")),
                    "subject": sanitize_no_namedrop(str(msg.get("subject") or "")),
                    "snippet": sanitize_no_namedrop(str(msg.get("body") or ""))[:180],
                    "sent_at": msg.get("sent_at") or msg.get("scanned_at") or "",
                })
            if len(urgent_messages) >= 8:
                break

        planner_deadlines: list[dict[str, Any]] = []
        mirror_file = Path(planner_mirror_path) if planner_mirror_path else DEFAULT_PLANNER_MIRROR_PATH
        if mirror_file.is_file():
            try:
                mdata = json.loads(mirror_file.read_text(encoding="utf-8"))
                for q in mdata.get("quests") or []:
                    if not isinstance(q, dict):
                        continue
                    if str(q.get("status") or "").lower() == "done" or bool(q.get("completed")):
                        continue
                    planner_deadlines.append({
                        "id": str(q.get("id") or ""),
                        "title": sanitize_no_namedrop(str(q.get("title") or "Untitled deadline")),
                        "due": str(q.get("due") or q.get("dueDate") or ""),
                        "subject": str(q.get("subject") or ""),
                    })
            except Exception:
                logger.debug("Planner mirror read skipped in briefing", exc_info=True)

        return {
            "today": today,
            "horizon_48h": horizon_48h,
            "carried_over_from_yesterday": carried_over,
            "due_soon": due_soon,
            "urgent_messages": urgent_messages,
            "planner_deadlines": planner_deadlines[:6],
            "last_sweep": self.get_last_sweep_run(),
        }

    def export_cloud_snapshot(
        self,
        path: Optional[Path] = None,
        today_str: Optional[str] = None,
        planner_mirror_path: Optional[Path] = None,
    ) -> Path:
        """Persist a secret-free sanitized morning snapshot JSON (`data/morning_snapshot.json`)."""
        target = Path(path) if path is not None else DEFAULT_SNAPSHOT_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        briefing = self.get_rollover_and_today_briefing(
            today_str=today_str,
            planner_mirror_path=planner_mirror_path,
        )
        payload = {
            "exported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            **briefing,
        }
        target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return target
