"""
Chief-of-Staff Comms Sweeper, Action-Item Extractor & Briefing Tools (`TIER_AUTO`).

Combines read-only Gmail IMAP + Top-10 WhatsApp Desktop sweeps into `data/comms_digest.db`,
extracts structured deadlines/notices/owed replies, formats mobile/voice briefings with
strict zero name-dropping, and exports clean snapshots (`data/morning_snapshot.json`).
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import re
from typing import Any, Optional

from config.constants import TIER_AUTO
from config.settings import get_settings
from memory.comms_digest import CommsDigestStore, sanitize_no_namedrop
from tools.gmail_reader import fetch_gmail_inbox
from tools.registry import ToolDefinition, ToolRegistry
from tools.whatsapp_sweeper import sweep_top_whatsapp_chats

logger = logging.getLogger("yui.comms_tools")

_ACTION_KEYWORDS = (
    "deadline", "due", "submit", "submission", "exam", "test", "quiz", "viva",
    "assignment", "notice", "schedule", "reschedule", "bring", "reply", "respond",
    "meeting", "lab", "form", "register", "fee", "tomorrow", "today", "by ",
)
_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?)\b")
_TIME_STR_RE = re.compile(r"\b(\d{1,2}:\d{2}\s*(?:[APap][Mm])?)\b")


def _heuristic_extract_actions(messages: list[dict[str, Any]], today_str: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for msg in messages[:50]:
        src = str(msg.get("source") or "comms")
        chat = str(msg.get("chat_name") or msg.get("sender") or src)
        subj = str(msg.get("subject") or "").strip()
        body = str(msg.get("body") or "").strip()
        combined = f"{subj} {body}".strip()
        low = combined.lower()
        if not any(kw in low for kw in _ACTION_KEYWORDS):
            continue
        title = sanitize_no_namedrop(subj or body[:110])
        if len(title) < 6 or title.lower() in seen:
            continue
        seen.add(title.lower())
        dm = _DATE_RE.search(combined)
        tm = _TIME_STR_RE.search(combined)
        prio = "high" if any(w in low for w in ("urgent", "today", "tomorrow", "exam", "deadline", "viva")) else "medium"
        items.append({
            "source": src,
            "chat_name": chat,
            "title": title[:180],
            "due_date": dm.group(1) if dm else ("today" if "today" in low else today_str),
            "due_time": tm.group(1) if tm else "",
            "priority": prio,
            "created_date": today_str,
        })
    return items[:15]


async def extract_action_items_from_messages(
    messages: list[dict[str, Any]],
    today_str: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Use Gemini Flash-Lite (with local Ollama + heuristic fallback) to extract concrete action items."""
    today = today_str or datetime.datetime.now().strftime("%Y-%m-%d")
    if not messages:
        return []

    compact_lines: list[str] = []
    for i, m in enumerate(messages[:45], start=1):
        src = str(m.get("source") or "")
        chat = sanitize_no_namedrop(str(m.get("chat_name") or ""))
        sender = sanitize_no_namedrop(str(m.get("sender") or ""))
        subj = sanitize_no_namedrop(str(m.get("subject") or ""))
        body = sanitize_no_namedrop(str(m.get("body") or ""))[:240]
        when = str(m.get("sent_at") or "")
        compact_lines.append(f"[{i}] {src} | {chat} | {sender} | {when} | {subj} :: {body}")

    prompt = (
        f"Today's date: {today}.\n"
        "Extract ONLY genuine actionable items (deadlines, exams, assignments, college notices, interviews, owed replies) "
        "from these messages. Return STRICT JSON ONLY (an array of objects, empty [] if none):\n"
        '[{"source":"gmail|whatsapp","chat_name":"source group or sender","title":"short clear task WITHOUT any user proper names","due_date":"YYYY-MM-DD or empty","due_time":"HH:MM AM/PM or empty","priority":"high|medium|low"}]\n'
        "NEVER include user proper names like Arghya in titles.\n\nMessages:\n" + "\n".join(compact_lines)
    )

    settings = get_settings()
    raw_text = ""

    if settings.gemini_api_key and not settings.gemini_api_key.startswith("your-"):
        try:
            from google import genai
            client = genai.Client(api_key=settings.gemini_api_key)
            model = getattr(settings, "gemini_lite_model", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite"
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(model=model, contents=prompt),
                timeout=18.0,
            )
            raw_text = (getattr(resp, "text", "") or "").strip()
        except Exception as exc:
            logger.debug("Gemini action extractor failed, falling back to Ollama: %s", exc)

    if not raw_text:
        try:
            import httpx
            payload = {
                "model": settings.ollama_default_model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "options": {"num_ctx": int(settings.ollama_num_ctx or 8192), "temperature": 0.1},
            }
            async with httpx.AsyncClient(timeout=20.0) as client:
                r = await client.post(f"{settings.ollama_base_url.rstrip('/')}/api/chat", json=payload)
                if r.status_code == 200:
                    raw_text = str((r.json().get("message") or {}).get("content") or "").strip()
        except Exception as exc:
            logger.debug("Ollama action extractor failed, using heuristic: %s", exc)

    if raw_text:
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.S).strip()
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, list):
                out: list[dict[str, Any]] = []
                for it in parsed[:20]:
                    if not isinstance(it, dict) or not str(it.get("title") or "").strip():
                        continue
                    out.append({
                        "source": str(it.get("source") or "comms").lower(),
                        "chat_name": sanitize_no_namedrop(str(it.get("chat_name") or "")),
                        "title": sanitize_no_namedrop(str(it.get("title") or "")),
                        "due_date": str(it.get("due_date") or ""),
                        "due_time": str(it.get("due_time") or ""),
                        "priority": str(it.get("priority") or "medium").lower(),
                        "created_date": today,
                    })
                return out
        except Exception:
            logger.debug("Failed parsing JSON from action extractor; falling back to heuristic")

    return _heuristic_extract_actions(messages, today)


async def run_comms_sweep(
    include_gmail: bool = True,
    include_whatsapp: bool = True,
    top_chats: int = 10,
    msgs_per_chat: int = 35,
    trigger_source: str = "manual",
    digest_store: Optional[CommsDigestStore] = None,
) -> dict[str, Any]:
    """Run read-only Gmail IMAP + Top-10 WhatsApp sweep, extract tasks, record run, and export snapshot."""
    started_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    today_str = datetime.datetime.now().strftime("%Y-%m-%d")
    store = digest_store or CommsDigestStore()

    gmail_res: dict[str, Any] = {"ok": False, "skipped": not include_gmail, "fetched_count": 0, "stored_count": 0, "messages": [], "error": ""}
    wa_res: dict[str, Any] = {"ok": False, "skipped": not include_whatsapp, "chats_swept": 0, "messages_seen": 0, "messages_stored": 0, "messages": [], "error": ""}

    try:
        if include_gmail:
            gmail_res = await asyncio.to_thread(
                fetch_gmail_inbox,
                max_messages=int(getattr(get_settings(), "gmail_max_messages", 40) or 40),
                digest_store=store,
            )

        if include_whatsapp:
            from tools.ghost_hands import hidden_overlay_for_capture
            async with hidden_overlay_for_capture(delay_s=0.22):
                wa_res = await asyncio.to_thread(
                    sweep_top_whatsapp_chats,
                    top_chats=int(top_chats),
                    msgs_per_chat=int(msgs_per_chat),
                    digest_store=store,
                )

        fresh_msgs = list(gmail_res.get("messages") or []) + list(wa_res.get("messages") or [])
        extracted = await extract_action_items_from_messages(fresh_msgs, today_str=today_str)
        items_saved = store.upsert_action_items(extracted, today_str=today_str) if extracted else 0

        errors = [e for e in (gmail_res.get("error"), wa_res.get("error")) if e]
        status = "ok"
        if (include_gmail and not gmail_res.get("ok")) and (include_whatsapp and not wa_res.get("ok")):
            status = "error"
        elif errors:
            status = "partial"

        completed_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        store.record_sweep_run(
            started_at=started_at,
            completed_at=completed_at,
            trigger_source=trigger_source,
            gmail_count=int(gmail_res.get("fetched_count") or 0),
            whatsapp_chats=int(wa_res.get("chats_swept") or 0),
            whatsapp_messages=int(wa_res.get("messages_seen") or 0),
            items_extracted=items_saved,
            status=status,
            error=" | ".join(errors),
        )
        snapshot_path = store.export_cloud_snapshot()
        return {
            "status": status,
            "trigger_source": trigger_source,
            "gmail": {k: v for k, v in gmail_res.items() if k != "messages"},
            "whatsapp": {k: v for k, v in wa_res.items() if k != "messages"},
            "items_extracted": items_saved,
            "snapshot_path": str(snapshot_path),
            "errors": errors,
        }
    finally:
        if digest_store is None:
            store.close()


def format_briefing_text(briefing: dict[str, Any], max_per_section: int = 5) -> str:
    """Format crisp scannable briefing for Telegram push / UI / voice with ZERO user name-dropping."""
    today = str(briefing.get("today") or datetime.datetime.now().strftime("%Y-%m-%d"))
    lines: list[str] = [f"Morning Chief-of-Staff Briefing ({today})"]

    carried = list(briefing.get("carried_over_from_yesterday") or [])[:max_per_section]
    if carried:
        lines.append("\nCarried Over From Yesterday:")
        for it in carried:
            due = f" [due {it['due_date']}]" if it.get("due_date") else ""
            lines.append(f"- {sanitize_no_namedrop(it.get('title', ''))}{due}")

    due_soon = list(briefing.get("due_soon") or [])[:max_per_section]
    if due_soon:
        lines.append("\nToday & Next 48h:")
        for it in due_soon:
            when = " ".join(p for p in (it.get("due_date", ""), it.get("due_time", "")) if p)
            when_tag = f" ({when})" if when else ""
            lines.append(f"- {sanitize_no_namedrop(it.get('title', ''))}{when_tag}")

    deadlines = list(briefing.get("planner_deadlines") or [])[:max_per_section]
    if deadlines:
        lines.append("\nStudent Planner Deadlines:")
        for d in deadlines:
            due = f" [due {d['due']}]" if d.get("due") else ""
            lines.append(f"- {sanitize_no_namedrop(d.get('title', ''))}{due}")

    urgent = list(briefing.get("urgent_messages") or [])[:4]
    if urgent:
        lines.append("\nRecent Highlighted Comms:")
        for m in urgent:
            tag = sanitize_no_namedrop(m.get("chat_name") or m.get("sender") or m.get("source") or "comms")
            msg_line = sanitize_no_namedrop(m.get("subject") or m.get("snippet") or "")[:120]
            ts = f" [{m['sent_at']}]" if m.get("sent_at") else ""
            lines.append(f"- ({tag}){ts}: {msg_line}")

    if len(lines) == 1:
        lines.append("\nDesk is clear — no carried-over tasks, urgent messages, or upcoming 48h deadlines.")

    return sanitize_no_namedrop("\n".join(lines))


async def get_morning_briefing(
    push_telegram: bool = False,
    digest_store: Optional[CommsDigestStore] = None,
) -> dict[str, Any]:
    """Compile morning rollover + deadline briefing and optionally push to Telegram."""
    store = digest_store or CommsDigestStore()
    try:
        data = await asyncio.to_thread(store.get_rollover_and_today_briefing)
        formatted = format_briefing_text(data)
        tg_result: dict[str, Any] | None = None
        if push_telegram:
            from tools.telegram_push import send_telegram_briefing
            tg_result = await asyncio.to_thread(send_telegram_briefing, formatted)
        return {
            "status": "ok",
            "briefing": data,
            "summary_text": formatted,
            "telegram_push": tg_result,
        }
    finally:
        if digest_store is None:
            store.close()


async def complete_briefing_task(
    task_id_or_title: str,
    digest_store: Optional[CommsDigestStore] = None,
) -> dict[str, Any]:
    """Mark an open rollover/briefing task done by numeric ID or substring title match."""
    store = digest_store or CommsDigestStore()
    try:
        updated = await asyncio.to_thread(store.mark_action_item_done, task_id_or_title)
        if updated is None:
            return {"status": "not_found", "updated": None}
        await asyncio.to_thread(store.export_cloud_snapshot)
        return {"status": "ok", "updated": updated}
    finally:
        if digest_store is None:
            store.close()


def register_comms_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDefinition(
            name="run_comms_sweep",
            description="Sweep Gmail IMAP inbox and top-10 WhatsApp Desktop chats strictly read-only into the comms digest & rollover ledger.",
            parameters={
                "type": "object",
                "properties": {
                    "include_gmail": {"type": "boolean", "default": True},
                    "include_whatsapp": {"type": "boolean", "default": True},
                    "top_chats": {"type": "integer", "default": 10},
                    "msgs_per_chat": {"type": "integer", "default": 35},
                    "trigger_source": {"type": "string", "default": "manual"},
                },
            },
            tier=TIER_AUTO,
            handler=run_comms_sweep,
        )
    )
    registry.register(
        ToolDefinition(
            name="get_morning_briefing",
            description="Get today's morning Chief-of-Staff briefing including yesterday's leftover tasks, urgent notices, and 48h deadlines.",
            parameters={
                "type": "object",
                "properties": {
                    "push_telegram": {"type": "boolean", "default": False},
                },
            },
            tier=TIER_AUTO,
            handler=get_morning_briefing,
        )
    )
    registry.register(
        ToolDefinition(
            name="complete_briefing_task",
            description="Mark a carried-over or morning briefing task as done by ID or title.",
            parameters={
                "type": "object",
                "properties": {
                    "task_id_or_title": {"type": "string"},
                },
                "required": ["task_id_or_title"],
            },
            tier=TIER_AUTO,
            handler=complete_briefing_task,
        )
    )
