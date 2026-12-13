"""
Standalone live credential verification handshake for Cycle 15.6.

Run manually (`python scripts/verify_cycle15_6_live_creds.py`), NEVER imported/executed
with live external calls inside pytest. Masks all tokens and passwords strictly.
"""

from __future__ import annotations

import imaplib
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.auth import update_env_vars
from config.settings import get_settings
from tools.gmail_reader import strip_app_password
from tools.telegram_push import detect_telegram_chat_id, mask_secret, send_telegram_briefing


def run_live_handshake() -> dict:
    get_settings.cache_clear()
    settings = get_settings()

    report: dict = {
        "telegram": {
            "bot_token_masked": mask_secret(settings.telegram_bot_token),
            "chat_id_detected": False,
            "chat_id_masked": mask_secret(settings.telegram_chat_id, 2, 3),
            "push_ok": False,
            "message": "",
        },
        "gmail": {
            "address_set": False,
            "app_password_set": bool(strip_app_password(settings.gmail_app_password)),
            "imap_ok": False,
            "inbox_count": 0,
            "message": "",
        },
    }

    # 1. Telegram Chat-ID Auto-Detect + Test Ping
    tg_tok = (settings.telegram_bot_token or "").strip()
    existing_cid = (settings.telegram_chat_id or "").strip()
    if tg_tok:
        det = detect_telegram_chat_id(bot_token=tg_tok)
        if det.get("ok") and det.get("chat_id"):
            cid = str(det["chat_id"])
            update_env_vars({"TELEGRAM_CHAT_ID": cid})
            report["telegram"]["chat_id_detected"] = True
            report["telegram"]["chat_id_masked"] = mask_secret(cid, 2, 3)
            push = send_telegram_briefing(
                "Project Yui connected. Morning Chief-of-Staff & Night Owl are ready.",
                bot_token=tg_tok,
                chat_id=cid,
            )
            report["telegram"]["push_ok"] = bool(push.get("ok"))
            report["telegram"]["message"] = "Connected & ping sent." if push.get("ok") else str(push.get("error") or "")
        elif existing_cid:
            push = send_telegram_briefing(
                "Project Yui connected. Morning Chief-of-Staff & Night Owl are ready.",
                bot_token=tg_tok,
                chat_id=existing_cid,
            )
            report["telegram"]["chat_id_detected"] = True
            report["telegram"]["push_ok"] = bool(push.get("ok"))
            report["telegram"]["message"] = "Used existing TELEGRAM_CHAT_ID & sent ping." if push.get("ok") else str(push.get("error") or "")
        else:
            report["telegram"]["message"] = "Send 'hi' to your Telegram bot and click Auto-Detect Chat ID on /remote"
    else:
        report["telegram"]["message"] = "TELEGRAM_BOT_TOKEN not configured."

    # 2. Gmail IMAP Read-Only Probe (ONLY if real GMAIL_ADDRESS present)
    addr = (settings.gmail_address or "").strip()
    pw = strip_app_password(settings.gmail_app_password)
    if addr and "YOUR_GMAIL" not in addr.upper() and "@" in addr and pw:
        report["gmail"]["address_set"] = True
        conn = None
        try:
            conn = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=15)
            conn.login(addr, pw)
            typ, _ = conn.select("INBOX", readonly=True)
            if typ == "OK":
                st, data = conn.search(None, "ALL")
                ids = (data[0] or b"").split() if st == "OK" else []
                report["gmail"]["imap_ok"] = True
                report["gmail"]["inbox_count"] = len(ids)
                report["gmail"]["message"] = f"Read-only INBOX login OK ({len(ids)} messages)."
            else:
                report["gmail"]["message"] = f"IMAP select INBOX failed ({typ})."
        except Exception as exc:
            report["gmail"]["message"] = f"{type(exc).__name__}: {exc}"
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
    else:
        report["gmail"]["message"] = "GMAIL_ADDRESS not configured yet (add your Gmail address on /remote or .env)."

    return report


if __name__ == "__main__":
    print(json.dumps(run_live_handshake(), indent=2))
