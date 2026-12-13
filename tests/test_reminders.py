"""Unit tests for SQLite persistent reminders & proactive due detection."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from memory.reminders import ReminderStore


def test_reminder_create_due_and_complete(tmp_path):
    store = ReminderStore(db_path=tmp_path / "reminders.db")

    # Future reminder (not due yet)
    future = store.add_reminder("Submit OS assignment", 30)
    assert future["id"] >= 1
    assert future["completed"] is False

    # Past-due reminder
    past_iso = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    due_item = store.add_reminder("Drink water", past_iso)

    active = store.list_reminders()
    assert len(active) == 2

    due = store.get_due_reminders()
    assert len(due) == 1
    assert due[0]["id"] == due_item["id"]
    assert due[0]["title"] == "Drink water"

    # Mark notified prevents duplicate firing
    store.mark_notified(due_item["id"])
    assert store.get_due_reminders() == []

    # Complete reminder removes it from active list
    done = store.complete_reminder(due_item["id"])
    assert done["completed"] is True
    remaining = store.list_reminders()
    assert len(remaining) == 1
    assert remaining[0]["id"] == future["id"]
