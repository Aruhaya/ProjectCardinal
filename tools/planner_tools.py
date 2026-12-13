"""
Planner sync tools for survival-hud (https://project-yui.vercel.app) and
end-to-end WhatsApp academic deadline scanning.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any

import httpx

from config.constants import TIER_AUTO
from config.settings import get_settings
from tools.registry import ToolDefinition, ToolRegistry

logger = logging.getLogger("yui.planner")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MIRROR_PATH = PROJECT_ROOT / "data" / "planner_mirror.json"

# Exact subject catalog from D:\Programming\ClgTr\survival-hud\src\logic\store.js
SURVIVAL_HUD_SUBJECTS: list[dict[str, str]] = [
    {"id": "bsc12", "code": "BSC12", "name": "Engineering Mathematics-I", "type": "THEORY"},
    {"id": "vsec01t", "code": "VSEC01T", "name": "Structured Programming (Theory)", "type": "THEORY"},
    {"id": "vsec01p", "code": "VSEC01P", "name": "Structured Programming Lab", "type": "LAB"},
    {"id": "aec01t", "code": "AEC01T", "name": "Effective Communication (Theory)", "type": "THEORY"},
    {"id": "aec01p", "code": "AEC01P", "name": "Effective Communication Lab", "type": "LAB"},
    {"id": "esc02t", "code": "ESC02T", "name": "Engineering Mechanics (Theory)", "type": "THEORY"},
    {"id": "esc02p", "code": "ESC02P", "name": "Engineering Mechanics Lab", "type": "LAB"},
    {"id": "esc03t", "code": "ESC03T", "name": "Digital Logic Circuits (Theory)", "type": "THEORY"},
    {"id": "esc03p", "code": "ESC03P", "name": "Digital Logic Circuits Lab", "type": "LAB"},
    {"id": "bsc10t", "code": "BSC10T", "name": "Engineering Physics (Theory)", "type": "THEORY"},
    {"id": "bsc10p", "code": "BSC10P", "name": "Engineering Physics Lab", "type": "LAB"},
]

_SUBJECT_ALIASES: dict[str, str] = {
    "bsc12": "bsc12",
    "math": "bsc12",
    "maths": "bsc12",
    "mathematics": "bsc12",
    "engineering mathematics": "bsc12",
    "engineering maths": "bsc12",
    "vsec01t": "vsec01t",
    "sp": "vsec01t",
    "structured programming": "vsec01t",
    "vsec01p": "vsec01p",
    "sp lab": "vsec01p",
    "structured programming lab": "vsec01p",
    "aec01t": "aec01t",
    "ecom": "aec01t",
    "effective communication": "aec01t",
    "aec01p": "aec01p",
    "ecom lab": "aec01p",
    "effective communication lab": "aec01p",
    "esc02t": "esc02t",
    "em": "esc02t",
    "mechanics": "esc02t",
    "engineering mechanics": "esc02t",
    "esc02p": "esc02p",
    "em lab": "esc02p",
    "mechanics lab": "esc02p",
    "engineering mechanics lab": "esc02p",
    "esc03t": "esc03t",
    "dlc": "esc03t",
    "digital logic": "esc03t",
    "digital logic circuits": "esc03t",
    "esc03p": "esc03p",
    "dlc lab": "esc03p",
    "digital logic lab": "esc03p",
    "digital logic circuits lab": "esc03p",
    "bsc10t": "bsc10t",
    "physics": "bsc10t",
    "phy": "bsc10t",
    "engineering physics": "bsc10t",
    "bsc10p": "bsc10p",
    "physics lab": "bsc10p",
    "phy lab": "bsc10p",
    "optics lab": "bsc10p",
    "engineering physics lab": "bsc10p",
}


def map_subject_key(subject: str) -> str | None:
    """Map a subject name, code, or alias to the exact survival-hud subjectId."""
    raw = (subject or "").strip().lower()
    if not raw:
        return None
    if raw in _SUBJECT_ALIASES:
        return _SUBJECT_ALIASES[raw]
    for sub in SURVIVAL_HUD_SUBJECTS:
        if raw == sub["id"] or raw == sub["code"].lower() or raw in sub["name"].lower():
            return sub["id"]
    # Longest alias substring match
    for alias in sorted(_SUBJECT_ALIASES.keys(), key=len, reverse=True):
        if alias in raw:
            return _SUBJECT_ALIASES[alias]
    return None


def _map_category_to_quest_type(category: str) -> str:
    c = (category or "").strip().lower()
    if c in {"exam", "mse", "ese", "quiz", "viva"}:
        return "EXAM"
    if c in {"lab", "practical", "journal"}:
        return "PRACTICAL"
    if c in {"main", "project"}:
        return "MAIN"
    return "SIDE"


def _normalize_deadline_key(item: dict[str, Any]) -> str:
    subj = str(item.get("subjectId") or "").strip().lower()
    title = re.sub(r"\s+", " ", str(item.get("title") or "").strip().lower())
    due = str(item.get("due") or item.get("due_date") or "").strip().lower()
    return f"{subj}::{title}::{due}"


def _make_quest_id(item: dict[str, Any]) -> str:
    digest = hashlib.sha1(_normalize_deadline_key(item).encode("utf-8")).hexdigest()[:10]
    return f"yui-sync-{digest}"


def _read_mirror(path: Path | None = None) -> dict[str, Any]:
    target = path or MIRROR_PATH
    if not target.exists():
        return {"updatedAt": "", "quests": [], "deadlines": [], "assignments": [], "exams": []}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("quests", [])
            data.setdefault("deadlines", data["quests"])
            return data
    except Exception:
        logger.warning("Failed to read planner mirror at %s", target, exc_info=True)
    return {"updatedAt": "", "quests": [], "deadlines": [], "assignments": [], "exams": []}


def _write_mirror(state: dict[str, Any], path: Path | None = None) -> None:
    target = path or MIRROR_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def list_mirror_quests(path: Path | None = None) -> list[dict[str, Any]]:
    """Return locally mirrored planner quests/deadlines."""
    return list(_read_mirror(path).get("quests") or [])


def delete_mirror_quest(quest_id: str, path: Path | None = None) -> bool:
    """Remove a single cached quest/deadline from planner_mirror.json."""
    mirror = _read_mirror(path)
    before = list(mirror.get("quests") or [])
    after = [q for q in before if str(q.get("id") or "") != quest_id]
    if len(after) == len(before):
        return False
    mirror["quests"] = after
    mirror["deadlines"] = [q for q in (mirror.get("deadlines") or []) if str(q.get("id") or "") != quest_id]
    tomb = list(mirror.get("deletedQuestIds") or [])
    if quest_id not in tomb:
        tomb.append(quest_id)
    mirror["deletedQuestIds"] = tomb
    mirror["updatedAt"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    _write_mirror(mirror, path)
    return True


def clear_test_mirror_entries(path: Path | None = None) -> dict[str, Any]:
    """Purge obvious stale test quests (e.g., Mechanics Review / ghost hands test) from local mirror."""
    mirror = _read_mirror(path)
    before = list(mirror.get("quests") or [])
    removed_ids: list[str] = []
    kept: list[dict[str, Any]] = []
    for q in before:
        title_low = str(q.get("title") or "").lower()
        is_test = any(
            pat in title_low
            for pat in ("test assignment", "mechanics review", "use your ghost hands")
        )
        if is_test:
            if q.get("id"):
                removed_ids.append(str(q["id"]))
        else:
            kept.append(q)
    mirror["quests"] = kept
    mirror["deadlines"] = kept
    tomb = list(mirror.get("deletedQuestIds") or [])
    for rid in removed_ids:
        if rid not in tomb:
            tomb.append(rid)
    mirror["deletedQuestIds"] = tomb
    mirror["updatedAt"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    _write_mirror(mirror, path)
    return {"removed": len(removed_ids), "removed_ids": removed_ids, "remaining": len(kept)}


def _planner_endpoint() -> tuple[str, str]:
    settings = get_settings()
    base = (settings.yui_site_url or "https://project-yui.vercel.app").strip().rstrip("/")
    secret = (settings.yui_site_secret or "").strip()
    return f"{base}/api/planner", secret


async def get_planner_deadlines() -> dict[str, Any]:
    """Fetch live planner deadlines from survival-hud (/api/planner), with honest status diagnostics."""
    url, _ = _planner_endpoint()
    http_status = 0
    cloud_error: str | None = None
    mirror = _read_mirror()
    local_saved = MIRROR_PATH.exists()

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(url, headers={"Cache-Control": "no-store"})
            http_status = int(resp.status_code)
            if resp.status_code == 200:
                data = resp.json()
                quests = data.get("quests") if isinstance(data.get("quests"), list) else []
                tombstones = {str(x) for x in (data.get("deletedQuestIds") or [])}
                seen = {_normalize_deadline_key(q) for q in quests}
                merged = list(quests)
                for lq in mirror.get("quests", []):
                    if str(lq.get("id", "")) in tombstones:
                        continue
                    if _normalize_deadline_key(lq) not in seen:
                        merged.append(lq)
                return {
                    "source": "cloud",
                    "cloud_synced": True,
                    "http_status": http_status,
                    "local_mirror_saved": local_saved,
                    "error": None,
                    "updatedAt": data.get("updatedAt", ""),
                    "count": len(merged),
                    "deadlines": merged,
                }
            if resp.status_code == 404:
                cloud_error = "Vercel returned 404 — push survival-hud to deploy /api/planner"
            else:
                cloud_error = f"Vercel returned HTTP {resp.status_code}: {resp.text[:160]}"
    except Exception as exc:
        cloud_error = f"{type(exc).__name__}: {exc}"
        logger.debug("Cloud planner GET failed (%s); falling back to local mirror", exc)

    quests = mirror.get("quests", [])
    return {
        "source": "local_mirror",
        "cloud_synced": False,
        "http_status": http_status,
        "local_mirror_saved": local_saved,
        "error": cloud_error,
        "updatedAt": mirror.get("updatedAt", ""),
        "count": len(quests),
        "deadlines": quests,
    }


def _upsert_into_mirror(items: list[dict[str, Any]], mirror_path: Path | None = None) -> tuple[int, int, dict[str, Any]]:
    state = _read_mirror(mirror_path)
    quests: list[dict[str, Any]] = list(state.get("quests", []))
    seen_keys = {_normalize_deadline_key(q) for q in quests}
    seen_ids = {str(q.get("id", "")) for q in quests}
    tombstones = [str(x) for x in state.get("deletedQuestIds", [])]

    added = 0
    skipped = 0
    for item in items:
        key = _normalize_deadline_key(item)
        item_id = str(item.get("id", ""))
        if key in seen_keys or item_id in seen_ids:
            skipped += 1
            continue
        seen_keys.add(key)
        seen_ids.add(item_id)
        if item_id in tombstones:
            tombstones.remove(item_id)
        quests.append(item)
        added += 1

    state["updatedAt"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    state["quests"] = quests
    state["deadlines"] = quests
    state["deletedQuestIds"] = tombstones[-200:]
    _write_mirror(state, mirror_path)
    return added, skipped, state


async def _post_planner(payload: dict[str, Any]) -> tuple[bool, int, str | None, dict[str, Any] | None]:
    """Send an authenticated mutation to survival-hud /api/planner with zero silent failures."""
    url, secret = _planner_endpoint()
    if not secret:
        return False, 0, "YUI_SITE_SECRET not configured", None
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                headers={"Content-Type": "application/json", "X-Yui-Key": secret},
                json=payload,
            )
            code = int(resp.status_code)
            parsed: dict[str, Any] | None = None
            try:
                if hasattr(resp, "json") and callable(resp.json):
                    parsed = resp.json()
                elif getattr(resp, "text", ""):
                    parsed = json.loads(resp.text)
            except Exception:
                parsed = None
            if code == 200:
                return True, code, None, parsed
            if code == 404:
                return False, 404, "Vercel returned 404 — push survival-hud to deploy /api/planner", parsed
            detail = (parsed or {}).get("error") if isinstance(parsed, dict) else None
            return False, code, detail or f"HTTP {code}: {str(getattr(resp, 'text', ''))[:160]}", parsed
    except Exception as exc:
        return False, 0, f"{type(exc).__name__}: {exc}", None


async def _push_items_to_planner(
    items: list[dict[str, Any]],
    mirror_path: Path | None = None,
) -> dict[str, Any]:
    added, skipped, state = _upsert_into_mirror(items, mirror_path=mirror_path)
    cloud_synced, http_status, cloud_error, _ = await _post_planner(
        {"action": "upsert_deadlines", "items": items}
    )
    return {
        "added": added,
        "skipped_duplicates": skipped,
        "cloud_synced": cloud_synced,
        "http_status": http_status,
        "local_mirror_saved": True,
        "error": cloud_error,
        "cloud_error": cloud_error,
        "total_deadlines": len(state.get("quests", [])),
    }


async def add_planner_deadline(
    subject: str,
    title: str,
    due_date: str,
    category: str = "assignment",
    source: str = "manual",
    notes: str = "",
) -> dict[str, Any]:
    """Add a deadline/assignment to survival-hud (cloud + local mirror) with deduplication."""
    subject_id = map_subject_key(subject)
    item: dict[str, Any] = {
        "type": _map_category_to_quest_type(category),
        "title": title.strip(),
        "due": due_date.strip(),
        "status": "ACTIVE",
        "subjectId": subject_id or subject.strip().lower(),
        "category": category.strip().lower() or "assignment",
        "source": source.strip() or "manual",
        "notes": notes.strip(),
    }
    item["id"] = _make_quest_id(item)

    res = await _push_items_to_planner([item])
    logger.info("add_planner_deadline: %s (%s) -> %s", item["title"], item["due"], res)
    return {"item": item, **res}


async def update_planner_deadline(
    title_or_id: str,
    title: str = "",
    due_date: str = "",
    status: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Update a deadline/quest in survival-hud and local mirror."""
    target = title_or_id.strip().lower()
    if not target:
        raise ValueError("title_or_id cannot be empty.")

    state = _read_mirror()
    quests = state.get("quests", [])
    updated_local = 0
    matched_id = title_or_id.strip()
    updates: dict[str, Any] = {}
    if title.strip():
        updates["title"] = title.strip()
    if due_date.strip():
        updates["due"] = due_date.strip()
    if status.strip():
        updates["status"] = status.strip().upper()
    if notes != "":
        updates["notes"] = notes.strip()

    for idx, q in enumerate(quests):
        q_id = str(q.get("id", "")).lower()
        q_title = str(q.get("title", "")).lower()
        if q_id == target or q_title == target or target in q_title:
            matched_id = str(q.get("id") or matched_id)
            quests[idx] = {**q, **updates}
            updated_local += 1

    state["updatedAt"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    state["quests"] = quests
    state["deadlines"] = quests
    _write_mirror(state)

    cloud_synced, http_status, cloud_error, _ = await _post_planner({
        "action": "update_quest",
        "id": matched_id,
        "title_or_id": title_or_id.strip(),
        "updates": updates,
    })
    return {
        "updated_local": updated_local,
        "cloud_synced": cloud_synced,
        "http_status": http_status,
        "local_mirror_saved": True,
        "error": cloud_error,
    }


async def complete_planner_deadline(title_or_id: str) -> dict[str, Any]:
    """Mark a deadline/quest DONE in survival-hud and local mirror."""
    target = title_or_id.strip().lower()
    if not target:
        raise ValueError("title_or_id cannot be empty.")

    state = _read_mirror()
    quests = state.get("quests", [])
    completed_local = 0
    matched_id = title_or_id.strip()
    for idx, q in enumerate(quests):
        q_id = str(q.get("id", "")).lower()
        q_title = str(q.get("title", "")).lower()
        if q_id == target or q_title == target or target in q_title:
            matched_id = str(q.get("id") or matched_id)
            quests[idx] = {**q, "status": "DONE"}
            completed_local += 1

    state["updatedAt"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    state["quests"] = quests
    state["deadlines"] = quests
    _write_mirror(state)

    cloud_synced, http_status, cloud_error, _ = await _post_planner({
        "action": "complete_quest",
        "id": matched_id,
        "title_or_id": title_or_id.strip(),
    })
    return {
        "completed_local": completed_local,
        "cloud_synced": cloud_synced,
        "http_status": http_status,
        "local_mirror_saved": True,
        "error": cloud_error,
    }


async def delete_planner_deadline(title_or_id: str) -> dict[str, Any]:
    """Delete a deadline by ID or title substring from survival-hud and local mirror (recording tombstone)."""
    target = title_or_id.strip().lower()
    if not target:
        raise ValueError("title_or_id cannot be empty.")

    state = _read_mirror()
    quests = state.get("quests", [])
    tombstones = set(str(x) for x in (state.get("deletedQuestIds") or []))
    remaining = []
    for q in quests:
        q_id = str(q.get("id", ""))
        q_title = str(q.get("title", "")).lower()
        if q_id.lower() == target or q_title == target or target in q_title:
            if q_id:
                tombstones.add(q_id)
        else:
            remaining.append(q)

    removed_local = len(quests) - len(remaining)
    state["updatedAt"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    state["quests"] = remaining
    state["deadlines"] = remaining
    state["deletedQuestIds"] = list(tombstones)[-200:]
    _write_mirror(state)

    cloud_synced, http_status, cloud_error, _ = await _post_planner(
        {"action": "delete_deadline", "title_or_id": title_or_id.strip()}
    )
    return {
        "removed_local": removed_local,
        "cloud_synced": cloud_synced,
        "http_status": http_status,
        "local_mirror_saved": True,
        "error": cloud_error,
        "remaining": len(remaining),
    }


async def update_planner_attendance(
    subject: str,
    attended: int | None = None,
    total: int | None = None,
    attended_delta: int = 0,
    total_delta: int = 0,
) -> dict[str, Any]:
    """Update subject attendance in survival-hud and local mirror."""
    subject_id = map_subject_key(subject) or subject.strip().lower()
    state = _read_mirror()
    subjects = list(state.get("subjects") or [])
    idx = next((i for i, s in enumerate(subjects) if str(s.get("id", "")).lower() == subject_id), -1)
    entry = dict(subjects[idx]) if idx >= 0 else {"id": subject_id, "attended": 0, "total": 0}
    if attended is not None or total is not None:
        tot = max(0, int(total if total is not None else entry.get("total", 0)))
        att = max(0, min(tot, int(attended if attended is not None else entry.get("attended", 0))))
        entry["attended"] = att
        entry["total"] = tot
    else:
        tot = max(0, int(entry.get("total", 0)) + int(total_delta))
        att = max(0, min(tot, int(entry.get("attended", 0)) + int(attended_delta)))
        entry["attended"] = att
        entry["total"] = tot
    if idx >= 0:
        subjects[idx] = entry
    else:
        subjects.append(entry)
    state["subjects"] = subjects
    state["updatedAt"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    _write_mirror(state)

    payload: dict[str, Any] = {"action": "update_attendance", "subjectId": subject_id}
    if attended is not None or total is not None:
        payload["attended"] = entry["attended"]
        payload["total"] = entry["total"]
    else:
        payload["attendedDelta"] = int(attended_delta)
        payload["totalDelta"] = int(total_delta)

    cloud_synced, http_status, cloud_error, _ = await _post_planner(payload)
    return {
        "subject": entry,
        "cloud_synced": cloud_synced,
        "http_status": http_status,
        "local_mirror_saved": True,
        "error": cloud_error,
    }


async def update_planner_winter_arc(
    pullups: int | None = None,
    db_weight: int | None = None,
    cp_solved: int | None = None,
    cp_rating: int | None = None,
    cp_tries: int | None = None,
) -> dict[str, Any]:
    """Update Winter Arc stats in survival-hud and local mirror."""
    state = _read_mirror()
    winter = dict(state.get("winter") or {})
    updates: dict[str, Any] = {}
    if pullups is not None:
        updates["pullups"] = int(pullups)
    if db_weight is not None:
        updates["dbWeight"] = int(db_weight)
    if cp_solved is not None:
        updates["cpSolved"] = int(cp_solved)
    if cp_rating is not None:
        updates["cpRating"] = int(cp_rating)
    if cp_tries is not None:
        updates["cpTries"] = int(cp_tries)
    winter.update(updates)
    state["winter"] = winter
    state["updatedAt"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    _write_mirror(state)

    cloud_synced, http_status, cloud_error, _ = await _post_planner({
        "action": "update_winter_arc",
        "winter": updates,
    })
    return {
        "winter": winter,
        "cloud_synced": cloud_synced,
        "http_status": http_status,
        "local_mirror_saved": True,
        "error": cloud_error,
    }


# ── Task 5: WhatsApp Academic Deadline Scanner ──────────────────────

def _build_extraction_prompt(messages_by_chat: dict[str, list[dict[str, Any]]], today_iso: str) -> str:
    subjects_desc = "\n".join(
        f"- {s['id']} ({s['code']}): {s['name']} [{s['type']}]"
        for s in SURVIVAL_HUD_SUBJECTS
    )
    chat_blocks: list[str] = []
    for cname, msgs in messages_by_chat.items():
        lines = [f"[{m.get('timestamp', '')}] {m.get('sender', 'Unknown')}: {m.get('body', '')}" for m in msgs]
        chat_blocks.append(f"### Chat: {cname}\n" + "\n".join(lines))

    return (
        f"Today's date is {today_iso}.\n"
        "You are an academic deadline extractor. Given WhatsApp messages from college groups, "
        "extract ONLY genuine upcoming academic deadlines (assignments, submissions, lab journals, "
        "quizzes, MSE/ESE exams, project demos/vivas).\n"
        "Ignore memes, casual chatter, greetings, unrelated announcements, and past/non-academic spam.\n\n"
        f"Valid subjects in survival-hud:\n{subjects_desc}\n\n"
        "Return STRICT JSON ONLY: a JSON array of objects, each with keys:\n"
        '  {"subject": "<subjectId or name>", "title": "<concise title>", "due_date": "YYYY-MM-DD", '
        '"category": "assignment|lab|exam|quiz|project", "notes": "<brief context>"}\n'
        "If there are no genuine deadlines, return [].\n\n"
        + "\n\n".join(chat_blocks)
    )


def _parse_json_deadlines(raw_text: str) -> list[dict[str, Any]]:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start != -1 and end != -1 and end >= start:
        cleaned = cleaned[start : end + 1]
    parsed = json.loads(cleaned)
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, dict) and item.get("title")]


async def _extract_deadlines_with_llm(
    messages_by_chat: dict[str, list[dict[str, Any]]],
    today_iso: str,
) -> list[dict[str, Any]]:
    prompt = _build_extraction_prompt(messages_by_chat, today_iso)
    settings = get_settings()

    # Primary: Gemini (gemini-3.5-flash-lite) with strict JSON
    if settings.gemini_api_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=settings.gemini_api_key)
            resp = await client.aio.models.generate_content(
                model=settings.gemini_lite_model or "gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            )
            if resp and resp.text:
                return _parse_json_deadlines(resp.text)
        except Exception as exc:
            logger.warning("Gemini deadline extraction failed (%s); falling back to local Ollama", exc)

    # Fallback: Local Ollama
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
            return _parse_json_deadlines(reply)
    except Exception as exc:
        logger.warning("Local Ollama deadline extraction failed: %s", exc)

    return []


async def sync_whatsapp_deadlines(chat_filter: str = "") -> dict[str, Any]:
    """Scan watched WhatsApp Desktop chats, extract academic deadlines, and push to survival-hud."""
    from tools.whatsapp_reader import (
        _read_whatsapp_window_via_vision,
        filter_chats_by_watchlist,
        list_whatsapp_chats,
        read_active_whatsapp_chat,
        read_whatsapp_chat,
    )

    window_found = False
    uia_messages_count = 0
    vision_fallback_used = False
    visible_names: list[str] = []
    messages_by_chat: dict[str, list[dict[str, Any]]] = {}
    vision_deadlines: list[dict[str, Any]] = []

    try:
        chats_res = await list_whatsapp_chats(limit=25)
        window_found = True
        all_chats = chats_res.get("chats", [])
        visible_names = [str(c.get("chat_name", "")).strip() for c in all_chats if c.get("chat_name")]
        target_chats = (
            [c for c in all_chats if chat_filter.strip().lower() in str(c.get("chat_name", "")).lower()]
            if chat_filter.strip()
            else filter_chats_by_watchlist(all_chats)
        )
        for chat in target_chats:
            cname = str(chat.get("chat_name", "")).strip()
            if not cname:
                continue
            try:
                read_res = await read_whatsapp_chat(cname, max_messages=20)
                msgs = read_res.get("messages", [])
                if msgs:
                    messages_by_chat[cname] = msgs
                    uia_messages_count += len(msgs)
            except Exception as exc:
                logger.warning("Skipping WhatsApp chat '%s': %s", cname, exc)
    except Exception as exc:
        logger.warning("UIA list_whatsapp_chats failed (%s); will try active pane / Vision", exc)

    # Try active UIA chat pane if sidebar yielded 0
    if not messages_by_chat and not chat_filter.strip():
        try:
            active_res = await read_active_whatsapp_chat(max_messages=20)
            window_found = True
            active_msgs = active_res.get("messages", [])
            if active_msgs:
                messages_by_chat[active_res.get("chat_name") or "Active WhatsApp Chat"] = active_msgs
                uia_messages_count += len(active_msgs)
        except Exception as exc:
            logger.debug("Active WhatsApp UIA fallback failed: %s", exc)

    today_iso = datetime.date.today().isoformat()

    # Automatic Gemini Vision OCR fallback when UIA returns 0 messages (e.g. WebView2 WhatsApp)
    vision_error: str | None = None
    if uia_messages_count == 0:
        vision_res = await _read_whatsapp_window_via_vision(today_iso=today_iso)
        window_found = vision_res.get("status") != "error"
        vision_fallback_used = True
        if vision_res.get("status") == "error":
            vision_error = str(vision_res.get("error") or "Vision OCR failed")
        else:
            v_chat = str(vision_res.get("active_chat") or vision_res.get("chat_name") or "WhatsApp Vision Capture")
            v_msgs = vision_res.get("messages") or []
            if v_msgs:
                messages_by_chat[v_chat] = v_msgs
            vision_deadlines = vision_res.get("deadlines") or []

    if vision_error:
        logger.error("WhatsApp sync Vision error: %s", vision_error)
        return {
            "status": "error",
            "error": vision_error,
            "visible_chats": visible_names,
            "window_found": window_found,
            "uia_messages_count": uia_messages_count,
            "vision_fallback_used": vision_fallback_used,
            "chats_scanned": 0,
            "extracted": 0,
            "added": 0,
            "skipped_duplicates": 0,
            "items": [],
        }

    if not messages_by_chat and not vision_deadlines:
        logger.info(
            "WhatsApp sync diagnostics: window_found=%s uia_messages_count=%d vision_fallback_used=%s deadlines_extracted=0 vercel_sync_status=skipped",
            window_found,
            uia_messages_count,
            vision_fallback_used,
        )
        return {
            "status": "error",
            "error": "No readable messages found in WhatsApp Desktop (UIA and Vision OCR returned 0 messages).",
            "visible_chats": visible_names,
            "window_found": window_found,
            "uia_messages_count": uia_messages_count,
            "vision_fallback_used": vision_fallback_used,
            "chats_scanned": 0,
            "extracted": 0,
            "added": 0,
            "skipped_duplicates": 0,
            "items": [],
        }

    extracted = vision_deadlines or await _extract_deadlines_with_llm(messages_by_chat, today_iso)

    formatted_items: list[dict[str, Any]] = []
    for raw in extracted:
        subj_id = map_subject_key(str(raw.get("subject", ""))) or str(raw.get("subject", "")).strip().lower()
        cat = str(raw.get("category", "assignment")).strip().lower()
        item: dict[str, Any] = {
            "type": _map_category_to_quest_type(cat),
            "title": str(raw.get("title", "")).strip(),
            "due": str(raw.get("due_date", "")).strip(),
            "status": "ACTIVE",
            "subjectId": subj_id,
            "category": cat,
            "source": "whatsapp",
            "notes": str(raw.get("notes", "")).strip(),
        }
        item["id"] = _make_quest_id(item)
        formatted_items.append(item)

    push_res = await _push_items_to_planner(formatted_items) if formatted_items else {
        "added": 0,
        "skipped_duplicates": 0,
        "cloud_synced": False,
    }

    summary = {
        "status": "ok",
        "window_found": window_found,
        "uia_messages_count": uia_messages_count,
        "vision_fallback_used": vision_fallback_used,
        "chats_scanned": len(messages_by_chat),
        "chat_names": list(messages_by_chat.keys()),
        "extracted": len(formatted_items),
        "added": push_res["added"],
        "skipped_duplicates": push_res["skipped_duplicates"],
        "cloud_synced": push_res.get("cloud_synced", False),
        "http_status": push_res.get("http_status", 0),
        "local_mirror_saved": push_res.get("local_mirror_saved", True),
        "error": push_res.get("error"),
        "items": formatted_items,
    }
    logger.info(
        "WhatsApp sync diagnostics: window_found=%s uia_messages_count=%d vision_fallback_used=%s deadlines_extracted=%d vercel_sync_status=%s",
        window_found,
        uia_messages_count,
        vision_fallback_used,
        len(formatted_items),
        "cloud_ok" if summary["cloud_synced"] else "local_mirror_only",
    )
    return summary


def register_planner_tools(registry: ToolRegistry) -> None:
    """Register survival-hud planner & WhatsApp academic sync tools as Tier 1."""
    registry.register(ToolDefinition(
        name="get_planner_deadlines",
        description="Read current academic deadlines and active quests from survival-hud (project-yui.vercel.app).",
        parameters={"properties": {}, "required": []},
        tier=TIER_AUTO,
        handler=get_planner_deadlines,
        category="planner",
    ))

    registry.register(ToolDefinition(
        name="add_planner_deadline",
        description="Add a new assignment, lab, or exam deadline to survival-hud.",
        parameters={
            "properties": {
                "subject": {"type": "string", "description": "Subject name or code (e.g. 'Engineering Physics', 'ESC03T', 'DLC')"},
                "title": {"type": "string", "description": "Concise deadline title"},
                "due_date": {"type": "string", "description": "Due date in YYYY-MM-DD format"},
                "category": {"type": "string", "description": "assignment, lab, exam, quiz, or project"},
                "source": {"type": "string", "description": "Origin of deadline (manual, whatsapp)"},
                "notes": {"type": "string", "description": "Optional notes"},
            },
            "required": ["subject", "title", "due_date"],
        },
        tier=TIER_AUTO,
        handler=add_planner_deadline,
        category="planner",
    ))

    registry.register(ToolDefinition(
        name="update_planner_deadline",
        description="Update title, due_date, status, or notes of a deadline on survival-hud.",
        parameters={
            "properties": {
                "title_or_id": {"type": "string", "description": "Existing deadline ID or title substring"},
                "title": {"type": "string", "description": "Optional replacement title"},
                "due_date": {"type": "string", "description": "Optional YYYY-MM-DD due date"},
                "status": {"type": "string", "description": "Optional status (ACTIVE or DONE)"},
                "notes": {"type": "string", "description": "Optional notes"},
            },
            "required": ["title_or_id"],
        },
        tier=TIER_AUTO,
        handler=update_planner_deadline,
        category="planner",
    ))

    registry.register(ToolDefinition(
        name="complete_planner_deadline",
        description="Mark an assignment/quest on survival-hud as DONE.",
        parameters={
            "properties": {"title_or_id": {"type": "string", "description": "Deadline ID or title substring"}},
            "required": ["title_or_id"],
        },
        tier=TIER_AUTO,
        handler=complete_planner_deadline,
        category="planner",
    ))

    registry.register(ToolDefinition(
        name="delete_planner_deadline",
        description="Delete a deadline from survival-hud by ID or title.",
        parameters={
            "properties": {
                "title_or_id": {"type": "string", "description": "Deadline ID or title substring to remove"},
            },
            "required": ["title_or_id"],
        },
        tier=TIER_AUTO,
        handler=delete_planner_deadline,
        category="planner",
    ))

    registry.register(ToolDefinition(
        name="update_planner_attendance",
        description="Update subject attendance count or delta on survival-hud.",
        parameters={
            "properties": {
                "subject": {"type": "string", "description": "Subject code or name (e.g. Maths, SP, Physics, EM)"},
                "attended": {"type": "integer", "description": "Exact attended count (optional)"},
                "total": {"type": "integer", "description": "Exact total classes count (optional)"},
                "attended_delta": {"type": "integer", "description": "Delta attended classes (default 0)"},
                "total_delta": {"type": "integer", "description": "Delta total classes (default 0)"},
            },
            "required": ["subject"],
        },
        tier=TIER_AUTO,
        handler=update_planner_attendance,
        category="planner",
    ))

    registry.register(ToolDefinition(
        name="update_planner_winter_arc",
        description="Update Winter Arc metrics (pullups, db_weight, cp_solved, cp_rating, cp_tries) on survival-hud.",
        parameters={
            "properties": {
                "pullups": {"type": "integer", "description": "Max pull-up reps"},
                "db_weight": {"type": "integer", "description": "Dumbbell weight in kg"},
                "cp_solved": {"type": "integer", "description": "Codeforces/CP solved count"},
                "cp_rating": {"type": "integer", "description": "Competitive programming rating"},
                "cp_tries": {"type": "integer", "description": "CP tries count"},
            },
            "required": [],
        },
        tier=TIER_AUTO,
        handler=update_planner_winter_arc,
        category="planner",
    ))

    registry.register(ToolDefinition(
        name="sync_whatsapp_deadlines",
        description="Scan watched WhatsApp Desktop college groups for upcoming deadlines and auto-update survival-hud.",
        parameters={
            "properties": {
                "chat_filter": {"type": "string", "description": "Optional chat name substring; leaves blank to scan all watchlist chats"},
            },
            "required": [],
        },
        tier=TIER_AUTO,
        handler=sync_whatsapp_deadlines,
        category="planner",
    ))
