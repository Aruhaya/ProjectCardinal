"""
Telegram Data-Based Push Notifications & Bot Chat-ID Auto-Discovery.

NEVER prints or logs raw bot tokens in logs or returned error messages.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Optional

import httpx

from config.settings import get_settings
from memory.comms_digest import sanitize_no_namedrop

logger = logging.getLogger("yui.telegram")


def _scrub_secret(msg: str, secret: str) -> str:
    txt = str(msg or "")
    if secret and len(secret) >= 6:
        txt = txt.replace(secret, "***REDACTED***")
    return txt


def mask_secret(val: str, visible_prefix: int = 4, visible_suffix: int = 4) -> str:
    s = str(val or "").strip()
    if not s:
        return "(unset)"
    if len(s) <= visible_prefix + visible_suffix:
        return "*" * len(s)
    return f"{s[:visible_prefix]}...{s[-visible_suffix:]}"


def chunk_telegram_text(text: str, max_len: int = 3800) -> list[str]:
    """Split text cleanly into Telegram-safe chunks (<=3800 chars) without user name-dropping."""
    cleaned = sanitize_no_namedrop(text)
    if not cleaned:
        return []
    # Preserve intentional line breaks while keeping sanitize_no_namedrop applied per line
    lines = [sanitize_no_namedrop(ln) for ln in str(text or "").splitlines()]
    normalized = "\n".join(lines).strip()
    if not normalized:
        return []

    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for line in normalized.splitlines():
        add_len = len(line) + (1 if cur else 0)
        if cur and (cur_len + add_len) > max_len:
            chunks.append("\n".join(cur))
            cur = []
            cur_len = 0
        if len(line) > max_len:
            for start in range(0, len(line), max_len):
                piece = line[start : start + max_len]
                if cur:
                    chunks.append("\n".join(cur))
                    cur = []
                    cur_len = 0
                chunks.append(piece)
        else:
            cur.append(line)
            cur_len += add_len
    if cur:
        chunks.append("\n".join(cur))
    return chunks


def detect_telegram_chat_id(
    bot_token: Optional[str] = None,
    http_get: Optional[Callable[..., Any]] = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Poll Bot API `getUpdates` to discover the user's Telegram chat_id cleanly."""
    token = (bot_token if bot_token is not None else get_settings().telegram_bot_token or "").strip()
    if not token:
        return {"ok": False, "chat_id": None, "error": "TELEGRAM_BOT_TOKEN is not set."}

    url = f"https://api.telegram.org/bot{token}/getUpdates"
    try:
        getter = http_get or httpx.get
        resp = getter(url, params={"limit": 20}, timeout=timeout)
        status = getattr(resp, "status_code", 200)
        data = resp.json()
        if status >= 400 or not data.get("ok"):
            desc = _scrub_secret(str(data.get("description") or f"HTTP {status}"), token)
            return {"ok": False, "chat_id": None, "error": desc}

        updates = data.get("result") or []
        for upd in reversed(updates):
            if not isinstance(upd, dict):
                continue
            for key in ("message", "edited_message", "channel_post", "my_chat_member"):
                obj = upd.get(key)
                if isinstance(obj, dict) and isinstance(obj.get("chat"), dict):
                    chat = obj["chat"]
                    cid = chat.get("id")
                    if cid is not None:
                        return {
                            "ok": True,
                            "chat_id": str(cid),
                            "chat_type": str(chat.get("type") or ""),
                            "username": str(chat.get("username") or ""),
                            "update_count": len(updates),
                            "error": "",
                        }
        return {
            "ok": False,
            "chat_id": None,
            "update_count": len(updates),
            "error": "No recent updates found. Send 'hi' to your Telegram bot and click Auto-Detect Chat ID.",
        }
    except Exception as exc:
        err = _scrub_secret(f"{type(exc).__name__}: {exc}", token)
        logger.warning("Telegram getUpdates failed: %s", err)
        return {"ok": False, "chat_id": None, "error": err}


def send_telegram_briefing(
    text: str,
    bot_token: Optional[str] = None,
    chat_id: Optional[str] = None,
    http_post: Optional[Callable[..., Any]] = None,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Send sanitized mobile briefing chunks (<=3800 chars each) to Telegram."""
    settings = get_settings()
    token = (bot_token if bot_token is not None else settings.telegram_bot_token or "").strip()
    cid = (chat_id if chat_id is not None else settings.telegram_chat_id or "").strip()

    if not token:
        return {"ok": False, "chunks_sent": 0, "error": "TELEGRAM_BOT_TOKEN is not configured."}
    if not cid:
        return {"ok": False, "chunks_sent": 0, "error": "TELEGRAM_CHAT_ID is not configured."}

    chunks = chunk_telegram_text(text, max_len=3800)
    if not chunks:
        return {"ok": False, "chunks_sent": 0, "error": "Briefing text is empty."}

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    poster = http_post or httpx.post
    sent = 0
    try:
        for chunk in chunks:
            resp = poster(
                url,
                json={"chat_id": cid, "text": chunk, "disable_web_page_preview": True},
                timeout=timeout,
            )
            status = getattr(resp, "status_code", 200)
            data = resp.json() if hasattr(resp, "json") else {"ok": status < 400}
            if status >= 400 or not data.get("ok"):
                desc = _scrub_secret(str(data.get("description") or f"HTTP {status}"), token)
                return {"ok": False, "chunks_sent": sent, "error": desc}
            sent += 1
        return {"ok": True, "chunks_sent": sent, "error": ""}
    except Exception as exc:
        err = _scrub_secret(f"{type(exc).__name__}: {exc}", token)
        logger.warning("Telegram sendMessage failed: %s", err)
        return {"ok": False, "chunks_sent": sent, "error": err}
