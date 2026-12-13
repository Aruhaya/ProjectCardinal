"""
Strictly Read-Only Gmail IMAP Reader via Google App Password (`imap.gmail.com:993`).

Uses `select("INBOX", readonly=True)` and `BODY.PEEK[]` so messages are NEVER marked read.
Promotional clutter is filtered cleanly unless academic/important deadline signals appear.
"""

from __future__ import annotations

import email
import email.header
import email.utils
import html
import imaplib
import logging
import re
from typing import Any, Optional

from config.settings import get_settings
from memory.comms_digest import CommsDigestStore

logger = logging.getLogger("yui.gmail_reader")

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_PROMO_SIGNALS = (
    "unsubscribe", "sale ends", "% off", "promo code", "discount", "newsletter",
    "special offer", "limited time offer", "flash sale", "shop now", "view in browser",
)
_IMPORTANT_KEEP_RE = re.compile(
    r"\b(?:exam|exams|assignment|assignments|deadline|deadlines|notice|notices|"
    r"submission|submissions|syllabus|timetable|admit\s+card|result|results|marks|"
    r"grade|grades|attendance|vit|college|university|interview|offer\s+letter|otp|"
    r"security\s+alert|github|vercel|bill|invoice|due)\b",
    flags=re.IGNORECASE,
)


def strip_app_password(raw: str) -> str:
    """Remove accidental spaces from a 16-char Google App Password."""
    return re.sub(r"\s+", "", raw or "")


def _decode_mime_header(raw_val: str | None) -> str:
    if not raw_val:
        return ""
    parts: list[str] = []
    for chunk, charset in email.header.decode_header(raw_val):
        if isinstance(chunk, bytes):
            enc = charset or "utf-8"
            try:
                parts.append(chunk.decode(enc, errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return _WHITESPACE_RE.sub(" ", "".join(parts)).strip()


def _extract_body_text(msg: email.message.Message) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            ctype = (part.get_content_type() or "").lower()
            if ctype not in {"text/plain", "text/html"}:
                continue
            payload = part.get_payload(decode=True)
            if not isinstance(payload, (bytes, bytearray)):
                continue
            charset = part.get_content_charset() or "utf-8"
            try:
                text = bytes(payload).decode(charset, errors="replace")
            except LookupError:
                text = bytes(payload).decode("utf-8", errors="replace")
            if ctype == "text/plain":
                plain_parts.append(text)
            else:
                html_parts.append(text)
    else:
        payload = msg.get_payload(decode=True)
        if isinstance(payload, (bytes, bytearray)):
            charset = msg.get_content_charset() or "utf-8"
            try:
                text = bytes(payload).decode(charset, errors="replace")
            except LookupError:
                text = bytes(payload).decode("utf-8", errors="replace")
            if (msg.get_content_type() or "").lower() == "text/html":
                html_parts.append(text)
            else:
                plain_parts.append(text)
        elif isinstance(msg.get_payload(), str):
            plain_parts.append(str(msg.get_payload()))

    raw_body = "\n".join(plain_parts).strip()
    if not raw_body and html_parts:
        stripped = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", "\n".join(html_parts))
        stripped = _HTML_TAG_RE.sub(" ", stripped)
        raw_body = html.unescape(stripped)
    return _WHITESPACE_RE.sub(" ", raw_body).strip()[:600]


def is_promotional_email(sender: str, subject: str, body: str, has_list_unsub: bool = False) -> bool:
    """Filter bulk promo spam while preserving academic, developer, billing, or urgent mail."""
    blob = f"{sender} {subject} {body[:260]}".lower()
    if _IMPORTANT_KEEP_RE.search(blob):
        return False
    if has_list_unsub and any(k in blob for k in _PROMO_SIGNALS):
        return True
    promo_hits = sum(1 for k in _PROMO_SIGNALS if k in blob)
    return promo_hits >= 2


def parse_imap_message(raw_bytes: bytes) -> dict[str, Any] | None:
    """Parse raw RFC822 email bytes into normalized digest record + promo hint."""
    if not raw_bytes:
        return None
    msg = email.message_from_bytes(raw_bytes)
    sender = _decode_mime_header(msg.get("From"))
    subject = _decode_mime_header(msg.get("Subject")) or "(No Subject)"
    raw_date = str(msg.get("Date") or "").strip()
    sent_at = raw_date
    if raw_date:
        try:
            dt = email.utils.parsedate_to_datetime(raw_date)
            if dt is not None:
                sent_at = dt.isoformat()
        except Exception:
            pass

    body = _extract_body_text(msg)
    has_list_unsub = bool(msg.get("List-Unsubscribe"))
    promo = is_promotional_email(sender, subject, body, has_list_unsub=has_list_unsub)
    return {
        "source": "gmail",
        "chat_name": "Gmail Inbox",
        "sender": sender[:160],
        "subject": subject[:240],
        "body": body,
        "sent_at": sent_at[:64],
        "is_promo": promo,
    }


def fetch_gmail_inbox(
    gmail_address: Optional[str] = None,
    app_password: Optional[str] = None,
    max_messages: Optional[int] = None,
    digest_store: Optional[CommsDigestStore] = None,
    timeout: float = 15.0,
    imap_cls: Any = imaplib.IMAP4_SSL,
) -> dict[str, Any]:
    """Connect read-only to Gmail IMAP (`BODY.PEEK[]`), skip promo spam, and store non-promo emails."""
    settings = get_settings()
    address = (gmail_address if gmail_address is not None else settings.gmail_address or "").strip()
    password = strip_app_password(app_password if app_password is not None else settings.gmail_app_password or "")
    limit = max(1, min(100, int(max_messages or getattr(settings, "gmail_max_messages", 40) or 40)))

    if not address or not password or "YOUR_GMAIL" in address.upper():
        return {
            "ok": False,
            "configured": False,
            "fetched_count": 0,
            "stored_count": 0,
            "skipped_promo": 0,
            "messages": [],
            "error": "Gmail IMAP not configured — set GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env or /remote.",
        }

    client = None
    messages: list[dict[str, Any]] = []
    skipped_promo = 0
    fetched_count = 0

    try:
        client = imap_cls("imap.gmail.com", 993, timeout=timeout)
        client.login(address, password)
        status_sel, _ = client.select("INBOX", readonly=True)
        if status_sel != "OK":
            raise RuntimeError(f"IMAP select INBOX failed: {status_sel}")

        status_srch, data_srch = client.search(None, "ALL")
        if status_srch != "OK":
            raise RuntimeError(f"IMAP search failed: {status_srch}")

        raw_ids = (data_srch[0] or b"").split()
        target_ids = raw_ids[-limit:]
        for seq_id in reversed(target_ids):
            typ, msg_data = client.fetch(seq_id, "(BODY.PEEK[])")
            if typ != "OK" or not msg_data:
                continue
            raw_bytes = b""
            for part in msg_data:
                if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], (bytes, bytearray)):
                    raw_bytes = bytes(part[1])
                    break
            if not raw_bytes:
                continue
            fetched_count += 1
            parsed = parse_imap_message(raw_bytes)
            if not parsed:
                continue
            if parsed.pop("is_promo", False):
                skipped_promo += 1
                continue
            messages.append(parsed)

        stored_count = 0
        if messages:
            store = digest_store or CommsDigestStore()
            try:
                res = store.upsert_messages(messages)
                stored_count = int(res.get("inserted", 0))
            finally:
                if digest_store is None:
                    store.close()

        return {
            "ok": True,
            "configured": True,
            "fetched_count": fetched_count,
            "stored_count": stored_count,
            "skipped_promo": skipped_promo,
            "messages": messages,
            "error": "",
        }
    except Exception as exc:
        logger.warning("Gmail IMAP read failed (%s): %s", type(exc).__name__, exc)
        return {
            "ok": False,
            "configured": True,
            "fetched_count": fetched_count,
            "stored_count": 0,
            "skipped_promo": skipped_promo,
            "messages": [],
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
            try:
                client.logout()
            except Exception:
                pass
