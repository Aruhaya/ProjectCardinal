"""
Standalone Cloud Morning Chief-of-Staff Worker (`scripts/cloud_morning_briefing.py`).

Zero Windows-only imports, zero external pip dependencies (pure Python 3 stdlib).
Designed to run via GitHub Actions at 07:30 AM IST (`0 2 * * *` UTC) when the laptop
is closed or powered off:
1. Connects read-only to Gmail IMAP (`BODY.PEEK[]`), fetches up to 35 recent messages.
2. Optionally loads synced WhatsApp/rollover snapshot from `SNAPSHOT_GIST_URL` (or local fallback).
3. Summarizes today's tasks, yesterday's leftovers, and urgent comms via Gemini REST (fallback deterministic).
4. Sends crisp, no-name-drop morning briefing chunks to Telegram over mobile data.
"""

from __future__ import annotations

import datetime
import email
import email.header
import email.utils
import html
import imaplib
import json
import os
import re
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_PROMO_SIGNALS = (
    "unsubscribe", "sale ends", "% off", "promo code", "discount", "newsletter",
    "special offer", "limited time offer", "flash sale", "shop now",
)
_IMPORTANT_KEEP_RE = re.compile(
    r"\b(?:exam|exams|assignment|assignments|deadline|deadlines|notice|notices|"
    r"submission|submissions|syllabus|timetable|admit\s+card|result|results|"
    r"vit|college|university|interview|offer\s+letter|github|vercel|invoice|due)\b",
    flags=re.IGNORECASE,
)


def _sanitize_no_namedrop(text: str) -> str:
    cleaned = _WS_RE.sub(" ", str(text or "")).strip()
    if not cleaned:
        return ""
    cleaned = re.sub(r"\b(?:User\s+)?Arghya(?:'s)?\b[:,]?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bAnanta(?:'s)?\b[:,]?\s*", "", cleaned, flags=re.IGNORECASE)
    return _WS_RE.sub(" ", cleaned).strip()


def _decode_mime(raw: str | None) -> str:
    if not raw:
        return ""
    out: list[str] = []
    for chunk, charset in email.header.decode_header(raw):
        if isinstance(chunk, bytes):
            try:
                out.append(chunk.decode(charset or "utf-8", errors="replace"))
            except LookupError:
                out.append(chunk.decode("utf-8", errors="replace"))
        else:
            out.append(str(chunk))
    return _WS_RE.sub(" ", "".join(out)).strip()


def _extract_snippet(msg: email.message.Message) -> str:
    plain: list[str] = []
    htm: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            if "attachment" in str(part.get("Content-Disposition") or "").lower():
                continue
            ct = (part.get_content_type() or "").lower()
            if ct not in {"text/plain", "text/html"}:
                continue
            payload = part.get_payload(decode=True)
            if not isinstance(payload, (bytes, bytearray)):
                continue
            try:
                txt = bytes(payload).decode(part.get_content_charset() or "utf-8", errors="replace")
            except LookupError:
                txt = bytes(payload).decode("utf-8", errors="replace")
            (plain if ct == "text/plain" else htm).append(txt)
    else:
        payload = msg.get_payload(decode=True)
        if isinstance(payload, (bytes, bytearray)):
            try:
                txt = bytes(payload).decode(msg.get_content_charset() or "utf-8", errors="replace")
            except LookupError:
                txt = bytes(payload).decode("utf-8", errors="replace")
            (htm if (msg.get_content_type() or "").lower() == "text/html" else plain).append(txt)
    raw = "\n".join(plain).strip()
    if not raw and htm:
        raw = html.unescape(_HTML_TAG_RE.sub(" ", re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", "\n".join(htm))))
    return _WS_RE.sub(" ", raw).strip()[:320]


def fetch_recent_emails(
    address: str,
    app_password: str,
    max_messages: int = 35,
    imap_cls: Any = imaplib.IMAP4_SSL,
) -> list[dict[str, str]]:
    clean_pw = re.sub(r"\s+", "", app_password or "")
    if not address or not clean_pw or "YOUR_GMAIL" in address.upper():
        return []
    conn = None
    out: list[dict[str, str]] = []
    try:
        conn = imap_cls("imap.gmail.com", 993, timeout=15)
        conn.login(address.strip(), clean_pw)
        if conn.select("INBOX", readonly=True)[0] != "OK":
            return []
        typ, data = conn.search(None, "ALL")
        if typ != "OK":
            return []
        ids = (data[0] or b"").split()[-max_messages:]
        for seq in reversed(ids):
            ftyp, fdata = conn.fetch(seq, "(BODY.PEEK[])")
            if ftyp != "OK" or not fdata:
                continue
            raw_bytes = next(
                (bytes(p[1]) for p in fdata if isinstance(p, tuple) and len(p) >= 2 and isinstance(p[1], (bytes, bytearray))),
                b"",
            )
            if not raw_bytes:
                continue
            msg = email.message_from_bytes(raw_bytes)
            sender = _decode_mime(msg.get("From"))[:120]
            subject = _decode_mime(msg.get("Subject"))[:180] or "(No Subject)"
            snippet = _extract_snippet(msg)
            blob = f"{sender} {subject} {snippet}".lower()
            if not _IMPORTANT_KEEP_RE.search(blob):
                if (msg.get("List-Unsubscribe") and any(k in blob for k in _PROMO_SIGNALS)) or sum(1 for k in _PROMO_SIGNALS if k in blob) >= 2:
                    continue
            out.append({
                "sender": sender,
                "subject": subject,
                "snippet": snippet,
                "sent_at": str(msg.get("Date") or "")[:64],
            })
        return out
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            try:
                conn.logout()
            except Exception:
                pass


def load_optional_snapshot(
    gist_url: str = "",
    snapshot_token: str = "",
    local_fallback: Optional[Path] = None,
    urlopen_fn: Callable[..., Any] = urllib.request.urlopen,
) -> dict[str, Any]:
    if gist_url.strip():
        try:
            req = urllib.request.Request(gist_url.strip())
            req.add_header("Accept", "application/json")
            if snapshot_token.strip():
                req.add_header("Authorization", f"Bearer {snapshot_token.strip()}")
            with urlopen_fn(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    if local_fallback is not None and local_fallback.is_file():
        try:
            data = json.loads(local_fallback.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def summarize_cloud_briefing(
    emails: list[dict[str, str]],
    snapshot: dict[str, Any],
    gemini_api_key: str = "",
    gemini_model: str = "gemini-3.5-flash-lite",
    urlopen_fn: Callable[..., Any] = urllib.request.urlopen,
) -> str:
    today_ist = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d")
    carried = list(snapshot.get("carried_over_from_yesterday") or [])[:6]
    due_soon = list(snapshot.get("due_soon") or [])[:6]
    wa_urgent = [m for m in (snapshot.get("urgent_messages") or []) if str(m.get("source") or "").lower() == "whatsapp"][:5]

    if gemini_api_key.strip() and not gemini_api_key.startswith("your-"):
        payload_context = json.dumps({
            "today": today_ist,
            "carried_over_from_yesterday": carried,
            "due_soon": due_soon,
            "overnight_whatsapp": wa_urgent,
            "recent_gmail": emails[:20],
        }, ensure_ascii=False)
        prompt = (
            f"Create a concise, mobile-friendly Chief-of-Staff morning briefing for {today_ist}.\n"
            "Rules: Group cleanly into Carried Over From Yesterday, Today/Deadlines, and Important Mail & Notices. "
            "Include exact dates/times when present. NEVER address the user by name (no Arghya or proper user names).\n\n"
            f"Data:\n{payload_context[:12000]}"
        )
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{gemini_model}:generateContent?key={gemini_api_key.strip()}"
            req = urllib.request.Request(
                url,
                data=json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen_fn(req, timeout=20) as resp:
                body = json.loads(resp.read().decode("utf-8", errors="replace"))
                cand_txt = (
                    ((body.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [{}]
                )[0].get("text", "")
                if cand_txt and cand_txt.strip():
                    lines = [_sanitize_no_namedrop(ln) for ln in cand_txt.strip().splitlines()]
                    return "\n".join(lines).strip()
        except Exception:
            pass

    lines = [f"Morning Chief-of-Staff Briefing ({today_ist})"]
    if carried:
        lines.append("\nCarried Over From Yesterday:")
        for it in carried:
            lines.append(f"- {_sanitize_no_namedrop(str(it.get('title') or ''))}")
    if due_soon:
        lines.append("\nDue Today / Next 48h:")
        for it in due_soon:
            lines.append(f"- {_sanitize_no_namedrop(str(it.get('title') or ''))}")
    if wa_urgent:
        lines.append("\nOvernight WhatsApp Snapshot:")
        for m in wa_urgent:
            lines.append(f"- ({_sanitize_no_namedrop(str(m.get('chat_name') or 'WhatsApp'))}): {_sanitize_no_namedrop(str(m.get('snippet') or ''))[:110]}")
    if emails:
        lines.append("\nRecent Gmail:")
        for em in emails[:6]:
            lines.append(f"- {_sanitize_no_namedrop(em.get('subject', ''))} ({_sanitize_no_namedrop(em.get('sender', ''))[:40]})")
    if len(lines) == 1:
        lines.append("\nDesk clear — no urgent emails, deadlines, or overnight carry-over tasks.")
    return "\n".join(lines)


def send_telegram_chunks(
    bot_token: str,
    chat_id: str,
    text: str,
    urlopen_fn: Callable[..., Any] = urllib.request.urlopen,
) -> dict[str, Any]:
    token = (bot_token or "").strip()
    cid = (chat_id or "").strip()
    if not token or not cid:
        return {"ok": False, "chunks_sent": 0, "error": "Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID"}
    cleaned = "\n".join(_sanitize_no_namedrop(ln) for ln in (text or "").splitlines()).strip()
    if not cleaned:
        return {"ok": False, "chunks_sent": 0, "error": "Empty briefing text"}

    chunks = [cleaned[i : i + 3800] for i in range(0, len(cleaned), 3800)]
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    sent = 0
    for ch in chunks:
        req = urllib.request.Request(
            url,
            data=json.dumps({"chat_id": cid, "text": ch, "disable_web_page_preview": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen_fn(req, timeout=15) as resp:
            res = json.loads(resp.read().decode("utf-8", errors="replace"))
            if not res.get("ok"):
                return {"ok": False, "chunks_sent": sent, "error": str(res.get("description") or "Telegram API error")}
            sent += 1
    return {"ok": True, "chunks_sent": sent, "error": ""}


def run_cloud_morning_worker(
    env: Optional[dict[str, str]] = None,
    imap_cls: Any = imaplib.IMAP4_SSL,
    urlopen_fn: Callable[..., Any] = urllib.request.urlopen,
    local_snapshot_path: Optional[Path] = None,
) -> dict[str, Any]:
    cfg = env if env is not None else os.environ
    emails = fetch_recent_emails(
        address=cfg.get("GMAIL_ADDRESS", ""),
        app_password=cfg.get("GMAIL_APP_PASSWORD", ""),
        max_messages=int(cfg.get("GMAIL_MAX_MESSAGES", "35") or 35),
        imap_cls=imap_cls,
    )
    snapshot = load_optional_snapshot(
        gist_url=cfg.get("SNAPSHOT_GIST_URL", ""),
        snapshot_token=cfg.get("SNAPSHOT_TOKEN", ""),
        local_fallback=local_snapshot_path,
        urlopen_fn=urlopen_fn,
    )
    summary = summarize_cloud_briefing(
        emails=emails,
        snapshot=snapshot,
        gemini_api_key=cfg.get("GEMINI_API_KEY", ""),
        urlopen_fn=urlopen_fn,
    )
    tg = send_telegram_chunks(
        bot_token=cfg.get("TELEGRAM_BOT_TOKEN", ""),
        chat_id=cfg.get("TELEGRAM_CHAT_ID", ""),
        text=summary,
        urlopen_fn=urlopen_fn,
    )
    return {
        "ok": bool(tg.get("ok")),
        "email_count": len(emails),
        "has_snapshot": bool(snapshot),
        "telegram": tg,
        "summary": summary,
    }


if __name__ == "__main__":
    result = run_cloud_morning_worker(local_snapshot_path=Path("data/morning_snapshot.json"))
    print(json.dumps({
        "ok": result["ok"],
        "email_count": result["email_count"],
        "has_snapshot": result["has_snapshot"],
        "chunks_sent": (result.get("telegram") or {}).get("chunks_sent", 0),
        "error": (result.get("telegram") or {}).get("error", ""),
    }))
