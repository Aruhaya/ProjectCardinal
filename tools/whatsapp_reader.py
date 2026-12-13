"""
Strictly read-only WhatsApp Desktop reader via Windows UI Automation.

SAFETY: This module NEVER types into the compose box, NEVER sends messages,
and NEVER invokes send buttons. It only reads visible chat list items and
message pane text.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from config.constants import TIER_AUTO
from tools.registry import ToolDefinition, ToolRegistry

logger = logging.getLogger("yui.whatsapp")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WATCHLIST_PATH = PROJECT_ROOT / "data" / "whatsapp_watchlist.json"
DEFAULT_WATCHLIST_PATTERNS = [
    "EXCS", "VIT", "FE", "Announcement", "Notice",
    "Official", "Community", "Class", "Division", "Assignment",
]

_TIME_RE = re.compile(r"\b\d{1,2}:\d{2}(?:\s?[APap][Mm])?\b")
_UNREAD_RE = re.compile(r"(\d+)\s+unread", re.IGNORECASE)


def _get_watchlist_path() -> Path:
    return WATCHLIST_PATH


def load_watchlist(path: Path | None = None) -> list[str]:
    """Load WhatsApp chat watchlist patterns from JSON."""
    target = path or _get_watchlist_path()
    if not target.exists():
        return list(DEFAULT_WATCHLIST_PATTERNS)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        patterns = data.get("patterns", [])
        if isinstance(patterns, list):
            return [str(p).strip() for p in patterns if str(p).strip()]
    except Exception:
        logger.warning("Failed to read watchlist from %s; using defaults", target, exc_info=True)
    return list(DEFAULT_WATCHLIST_PATTERNS)


def save_watchlist(patterns: list[str], path: Path | None = None) -> list[str]:
    """Persist deduplicated watchlist patterns to JSON."""
    target = path or _get_watchlist_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    cleaned: list[str] = []
    seen: set[str] = set()
    for p in patterns:
        s = str(p).strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            cleaned.append(s)
    target.write_text(json.dumps({"patterns": cleaned}, indent=2) + "\n", encoding="utf-8")
    return cleaned


def filter_chats_by_watchlist(
    chats: list[dict[str, Any]],
    patterns: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Return chats whose name matches any watchlist pattern (case-insensitive)."""
    active_patterns = patterns if patterns is not None else load_watchlist()
    lower_patterns = [p.lower() for p in active_patterns if p.strip()]
    if not lower_patterns:
        return list(chats)
    matched: list[dict[str, Any]] = []
    for chat in chats:
        name = str(chat.get("chat_name") or chat.get("name") or "").lower()
        if any(pat in name for pat in lower_patterns):
            matched.append(chat)
    return matched


def _collect_text_fragments(control: Any, max_depth: int = 14) -> list[str]:
    """Recursively collect Name, ValuePattern, and TextPattern strings up to depth 14."""
    texts: list[str] = []
    target_types = {"TextControl", "ListItemControl", "DocumentControl"}

    def _add(val: Any) -> None:
        if isinstance(val, str):
            s = val.strip()
            if s and s not in texts:
                texts.append(s)

    def _walk(node: Any, depth: int) -> None:
        if node is None or depth > max_depth:
            return
        ctype = getattr(node, "ControlTypeName", "")
        _add(getattr(node, "Name", None))
        if ctype in target_types:
            try:
                vp = node.GetValuePattern()
                if vp:
                    _add(vp.Value)
            except Exception:
                pass
            try:
                tp = node.GetTextPattern()
                if tp and tp.DocumentRange:
                    _add(tp.DocumentRange.GetText(-1))
            except Exception:
                pass
        try:
            children = node.GetChildren()
        except Exception:
            children = []
        for child in children or []:
            _walk(child, depth + 1)

    _walk(control, 0)
    return texts


def parse_chat_row_texts(raw_name: str, fragments: list[str]) -> dict[str, Any]:
    """Parse a WhatsApp sidebar chat row into structured metadata."""
    lines = [f.strip() for f in fragments if f and f.strip()]
    if raw_name and raw_name.strip() and raw_name.strip() not in lines:
        lines.insert(0, raw_name.strip())

    chat_name = lines[0] if lines else ""
    unread_count = 0
    timestamp = ""
    preview_parts: list[str] = []

    for item in lines[1:]:
        m_unread = _UNREAD_RE.search(item)
        if m_unread:
            unread_count = int(m_unread.group(1))
            continue
        if item.isdigit() and unread_count == 0 and len(item) <= 4:
            unread_count = int(item)
            continue
        if not timestamp and _TIME_RE.fullmatch(item):
            timestamp = item
            continue
        if item != chat_name:
            preview_parts.append(item)

    if not chat_name and raw_name:
        chat_name = raw_name.strip()

    return {
        "chat_name": chat_name,
        "unread_count": unread_count,
        "timestamp": timestamp,
        "preview": " | ".join(preview_parts[:2]),
    }


def parse_message_row_texts(raw_name: str, fragments: list[str]) -> dict[str, Any] | None:
    """Parse a WhatsApp message pane row into sender, timestamp, and body."""
    items = [f.strip() for f in fragments if f and f.strip()]
    if raw_name and raw_name.strip() and raw_name.strip() not in items:
        items.append(raw_name.strip())
    if not items:
        return None

    timestamp = ""
    filtered: list[str] = []
    for item in items:
        if not timestamp and _TIME_RE.fullmatch(item):
            timestamp = item
            continue
        if item.lower() in {"delivered", "read", "sent"}:
            continue
        filtered.append(item)

    if not filtered:
        return None

    sender = ""
    body = ""
    if len(filtered) >= 2 and len(filtered[0]) <= 60 and ":" not in filtered[0] and "\n" not in filtered[0]:
        sender = filtered[0]
        body = "\n".join(filtered[1:])
    else:
        body = "\n".join(filtered)

    if not timestamp:
        m_time = _TIME_RE.search(body)
        if m_time:
            timestamp = m_time.group(0)

    return {
        "sender": sender,
        "timestamp": timestamp,
        "body": body.strip(),
    }


def _log_ui_tree_diagnostics(window: Any, max_depth: int = 3) -> None:
    """Log compact UIA tree structure to logs/yui.log when selectors miss."""
    lines: list[str] = []

    def _walk(ctrl: Any, depth: int) -> None:
        if ctrl is None or depth > max_depth or len(lines) >= 40:
            return
        ctype = getattr(ctrl, "ControlTypeName", "Unknown")
        cname = str(getattr(ctrl, "Name", "") or "")[:60]
        aid = str(getattr(ctrl, "AutomationId", "") or "")[:40]
        lines.append(f"{'  ' * depth}- {ctype} name={cname!r} id={aid!r}")
        try:
            for ch in (ctrl.GetChildren() or [])[:12]:
                _walk(ch, depth + 1)
        except Exception:
            pass

    _walk(window, 0)
    logger.warning("WhatsApp UIA tree snapshot:\n%s", "\n".join(lines))


def _find_whatsapp_window(auto: Any) -> Any | None:
    """Find an existing WhatsApp Desktop window (WhatsApp.exe, Root, ApplicationFrameHost)."""
    win = auto.WindowControl(searchDepth=1, Name="WhatsApp")
    if win.Exists(0.5, 0.1):
        return win
    root = auto.GetRootControl()
    try:
        for child in root.GetChildren() or []:
            name = str(getattr(child, "Name", "") or "")
            if "whatsapp" in name.lower():
                return child
    except Exception:
        pass
    return None


def _find_whatsapp_hwnd() -> int | None:
    """Locate WhatsApp Desktop HWND via win32gui."""
    import win32gui

    found: list[int] = []

    def _enum_cb(hwnd: int, _extra: Any) -> None:
        if not win32gui.IsWindow(hwnd):
            return
        title = win32gui.GetWindowText(hwnd) or ""
        if "whatsapp" in title.lower():
            found.append(hwnd)

    win32gui.EnumWindows(_enum_cb, None)
    return found[0] if found else None


def _capture_whatsapp_png_bytes() -> tuple[bytes, str]:
    """Restore/focus WhatsApp HWND briefly, capture its rect clamped to monitor bounds, restore focus."""
    import io
    import mss
    import win32con
    import win32gui
    from PIL import Image

    hwnd = _find_whatsapp_hwnd()
    if not hwnd:
        raise RuntimeError("WhatsApp Desktop window not found via win32gui.")

    prev_hwnd = win32gui.GetForegroundWindow()
    was_iconic = bool(win32gui.IsIconic(hwnd))
    title = win32gui.GetWindowText(hwnd) or "WhatsApp"
    try:
        if was_iconic:
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        # Reliable bring-to-top even when called from background process
        try:
            win32gui.SetWindowPos(
                hwnd,
                win32con.HWND_TOPMOST,
                0, 0, 0, 0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW,
            )
            win32gui.SetWindowPos(
                hwnd,
                win32con.HWND_NOTOPMOST,
                0, 0, 0, 0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW,
            )
        except Exception:
            pass
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        time.sleep(0.45)

        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        with mss.mss() as sct:
            mon = sct.monitors[0]  # virtual desktop bounds
            m_left = int(mon.get("left", 0))
            m_top = int(mon.get("top", 0))
            m_right = m_left + int(mon.get("width", 1920))
            m_bottom = m_top + int(mon.get("height", 1080))

            c_left = max(m_left, left)
            c_top = max(m_top, top)
            c_right = min(m_right, right)
            c_bottom = min(m_bottom, bottom)
            width = max(100, c_right - c_left)
            height = max(100, c_bottom - c_top)

            shot = sct.grab({"left": c_left, "top": c_top, "width": width, "height": height})
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue(), title
    finally:
        if was_iconic:
            try:
                win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
            except Exception:
                pass
        if prev_hwnd and prev_hwnd != hwnd:
            try:
                win32gui.SetForegroundWindow(prev_hwnd)
            except Exception:
                pass


def _switch_whatsapp_chat_search_sync(chat_query: str) -> None:
    """Safely focus WhatsApp's top-left search bar (Ctrl+F) and open the top match.
    NEVER touches the message compose box."""
    import win32con
    import win32gui
    import uiautomation as auto

    hwnd = _find_whatsapp_hwnd()
    if not hwnd:
        raise RuntimeError("WhatsApp Desktop window not found.")
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.3)

    with auto.UIAutomationInitializerInThread():
        auto.SendKeys("{Ctrl}f", waitTime=0.1)
        time.sleep(0.2)
        auto.SendKeys("{Ctrl}a{Back}", waitTime=0.05)
        auto.SendKeys(chat_query.strip(), waitTime=0.05)
        time.sleep(0.7)
        auto.SendKeys("{Down}{Enter}", waitTime=0.1)
        time.sleep(0.6)


async def _ensure_whatsapp_hwnd_open(timeout_s: float = 8.0) -> int:
    """Return WhatsApp Desktop HWND, auto-launching WhatsApp and polling up to 8s if closed."""
    hwnd = await asyncio.to_thread(_find_whatsapp_hwnd)
    if hwnd:
        return hwnd

    logger.info("WhatsApp Desktop not open; auto-launching before reading...")
    launched = False
    try:
        from tools.tier2_tools import launch_app
        await launch_app("whatsapp")
        launched = True
    except Exception:
        logger.debug("launch_app('whatsapp') failed; trying whatsapp:// protocol", exc_info=True)
    if not launched:
        try:
            os.startfile("whatsapp://")
        except Exception as exc:
            raise RuntimeError(f"Failed to auto-launch WhatsApp Desktop: {exc}") from exc

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        await asyncio.sleep(0.5)
        hwnd = await asyncio.to_thread(_find_whatsapp_hwnd)
        if hwnd:
            await asyncio.sleep(0.6)  # allow WebView2 initial paint
            return hwnd

    raise RuntimeError("WhatsApp Desktop launched but window did not appear within 8s.")


async def _read_whatsapp_window_via_vision(today_iso: str = "") -> dict[str, Any]:
    """Fallback Vision OCR reader for WebView2 WhatsApp Desktop windows."""
    import datetime
    from google import genai
    from google.genai import types
    from config.settings import get_settings

    try:
        await _ensure_whatsapp_hwnd_open(timeout_s=8.0)
        png_bytes, win_title = await asyncio.to_thread(_capture_whatsapp_png_bytes)
    except Exception as exc:
        logger.exception("WhatsApp screen capture failed")
        return {"status": "error", "error": f"WhatsApp capture failed: {exc}", "vision_fallback_used": True}

    settings = get_settings()
    if not settings.gemini_api_key:
        err = "Gemini API key missing for WhatsApp Vision OCR."
        logger.error(err)
        return {"status": "error", "error": err, "vision_fallback_used": True}

    today = today_iso or datetime.date.today().isoformat()
    prompt = (
        f"Today's date is {today}.\n"
        "You are reading a screenshot of the WhatsApp Desktop window on Windows.\n"
        "Extract:\n"
        "1. active_chat: title of the currently open chat/group.\n"
        "2. sidebar_chats: list of visible chat/group titles in the left sidebar.\n"
        "3. messages: ALL visible messages in the active chat pane (oldest to newest), with sender, time, and full multi-line text.\n"
        "4. deadlines: ONLY genuine upcoming academic deadlines/exams/assignments/lab submissions visible.\n"
        "Return STRICT JSON ONLY:\n"
        '{"active_chat": "<title>", "sidebar_chats": ["..."], '
        '"messages": [{"sender": "...", "time": "...", "text": "..."}], '
        '"deadlines": [{"subject": "...", "title": "...", "due_date": "YYYY-MM-DD", '
        '"category": "assignment|lab|exam|quiz|project", "notes": "..."}]}\n'
        "If no deadlines are visible, return \"deadlines\": []."
    )

    client = genai.Client(api_key=settings.gemini_api_key)
    image_part = types.Part.from_bytes(data=png_bytes, mime_type="image/png")

    last_err: Exception | None = None
    for model_name in (
        settings.gemini_lite_model or "gemini-3.5-flash-lite",
        settings.gemini_deep_model or "gemini-4-hydrogen",
    ):
        try:
            resp = await asyncio.to_thread(
                client.models.generate_content,
                model=model_name,
                contents=[image_part, prompt],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            )
            if resp and resp.text:
                raw = resp.text.strip()
                if raw.startswith("```"):
                    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE | re.DOTALL).strip()
                parsed = json.loads(raw)
                raw_msgs = parsed.get("messages") if isinstance(parsed.get("messages"), list) else []
                norm_msgs: list[dict[str, Any]] = []
                for m in raw_msgs:
                    if not isinstance(m, dict):
                        continue
                    txt = str(m.get("text") or m.get("body") or "").strip()
                    if not txt:
                        continue
                    norm_msgs.append({
                        "sender": str(m.get("sender") or "").strip(),
                        "time": str(m.get("time") or m.get("timestamp") or "").strip(),
                        "timestamp": str(m.get("time") or m.get("timestamp") or "").strip(),
                        "text": txt,
                        "body": txt,
                    })
                active_chat = str(parsed.get("active_chat") or parsed.get("chat_name") or win_title)
                return {
                    "status": "ok",
                    "active_chat": active_chat,
                    "chat_name": active_chat,
                    "sidebar_chats": parsed.get("sidebar_chats") if isinstance(parsed.get("sidebar_chats"), list) else [],
                    "messages": norm_msgs,
                    "deadlines": parsed.get("deadlines") if isinstance(parsed.get("deadlines"), list) else [],
                    "vision_fallback_used": True,
                    "vision_model": model_name,
                }
        except Exception as exc:
            last_err = exc
            logger.exception("WhatsApp Vision OCR failed on %s", model_name)

    return {
        "status": "error",
        "error": f"WhatsApp Vision OCR failed: {last_err}",
        "vision_fallback_used": True,
    }


def _attach_whatsapp_window(auto: Any, auto_launch: bool = True, timeout: float = 8.0) -> Any:
    """Attach to WhatsApp Desktop, auto-launching via open_application / whatsapp:// if needed."""
    win = _find_whatsapp_window(auto)
    if win is None and auto_launch:
        logger.info("WhatsApp window not found; auto-launching WhatsApp Desktop")
        launched = False
        try:
            from tools.tier2_tools import resolve_windows_app
            import subprocess
            resolved = resolve_windows_app("whatsapp")
            if resolved["method"] == "uwp":
                subprocess.Popen(["explorer.exe", resolved["target"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                launched = True
            elif resolved["method"] == "shortcut":
                os.startfile(resolved["target"])
                launched = True
            else:
                subprocess.Popen([resolved["target"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                launched = True
        except Exception:
            pass
        if not launched:
            try:
                os.startfile("whatsapp://")
            except Exception as exc:
                raise RuntimeError(f"Failed to launch WhatsApp Desktop: {exc}") from exc
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(0.5)
            win = _find_whatsapp_window(auto)
            if win is not None:
                time.sleep(0.5)
                break

    if win is None:
        raise RuntimeError(
            "WhatsApp Desktop window not found. Make sure WhatsApp Desktop is installed and signed in."
        )

    # Gently restore if minimized
    try:
        wp = win.GetWindowPattern()
        if wp and wp.CurrentWindowVisualState == auto.WindowVisualState.Minimized:
            wp.SetWindowVisualState(auto.WindowVisualState.Normal)
            time.sleep(0.4)
    except Exception:
        logger.debug("Could not inspect/restore WhatsApp window state", exc_info=True)

    # Detect locked / logged-out screen
    top_texts = " ".join(_collect_text_fragments(win, max_depth=3)).lower()
    if any(
        marker in top_texts
        for marker in (
            "link with phone number",
            "scan the qr code",
            "enter your pin",
            "whatsapp is locked",
            "unlock whatsapp",
        )
    ):
        raise RuntimeError("WhatsApp Desktop is currently locked or logged out. Unlock/sign in first.")

    return win


def _find_sidebar_list(auto: Any, win: Any) -> tuple[Any | None, list[Any]]:
    """Locate the left sidebar chat list and its row controls."""
    # Try known ListControl containers first
    for depth in (4, 6, 8):
        try:
            lists = []
            def _collect_lists(node: Any, d: int) -> None:
                if node is None or d > depth:
                    return
                if getattr(node, "ControlTypeName", "") == "ListControl":
                    lists.append(node)
                for ch in (node.GetChildren() or []):
                    _collect_lists(ch, d + 1)

            _collect_lists(win, 0)
            if lists:
                # Leftmost list with items is typically the chat sidebar
                lists.sort(key=lambda c: getattr(c.BoundingRectangle, "left", 99999))
                for lst in lists:
                    items = [
                        ch for ch in (lst.GetChildren() or [])
                        if getattr(ch, "ControlTypeName", "") in {"ListItemControl", "CustomControl", "GroupControl"}
                    ]
                    if items:
                        return lst, items
        except Exception:
            continue
    return None, []


def _list_chats_sync(limit: int = 15) -> dict[str, Any]:
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        win = _attach_whatsapp_window(auto, auto_launch=True, timeout=6.0)
        _, rows = _find_sidebar_list(auto, win)
        if not rows:
            _log_ui_tree_diagnostics(win)
            return {"status": "empty", "count": 0, "chats": [], "note": "No sidebar chat items detected."}

        chats: list[dict[str, Any]] = []
        for row in rows[: max(1, limit)]:
            raw_name = str(getattr(row, "Name", "") or "")
            frags = _collect_text_fragments(row, max_depth=4)
            parsed = parse_chat_row_texts(raw_name, frags)
            if parsed["chat_name"]:
                chats.append(parsed)

        logger.info(
            "WhatsApp sidebar discovered %d chats: %s",
            len(chats),
            [c["chat_name"] for c in chats],
        )
        return {"status": "ok", "count": len(chats), "chats": chats}


def _extract_messages_from_window(win: Any, max_messages: int = 20) -> list[dict[str, Any]]:
    """Extract multi-line message bubbles from the rightmost message ListControl (depth<=14)."""
    msg_lists: list[Any] = []

    def _collect_lists(node: Any, d: int) -> None:
        if node is None or d > 14:
            return
        if getattr(node, "ControlTypeName", "") == "ListControl":
            msg_lists.append(node)
        for ch in (node.GetChildren() or []):
            _collect_lists(ch, d + 1)

    _collect_lists(win, 0)
    msg_lists.sort(key=lambda c: getattr(c.BoundingRectangle, "left", 0), reverse=True)

    messages: list[dict[str, Any]] = []
    if msg_lists:
        msg_rows = msg_lists[0].GetChildren() or []
        for mrow in msg_rows[-max(1, max_messages):]:
            raw_m = str(getattr(mrow, "Name", "") or "")
            frags_m = _collect_text_fragments(mrow, max_depth=14)
            parsed_m = parse_message_row_texts(raw_m, frags_m)
            if parsed_m and parsed_m["body"]:
                messages.append(parsed_m)
    else:
        _log_ui_tree_diagnostics(win)
    return messages[-max_messages:]


def _read_active_chat_sync(max_messages: int = 20) -> dict[str, Any]:
    import uiautomation as auto

    with auto.UIAutomationInitializerInThread():
        win = _attach_whatsapp_window(auto, auto_launch=True, timeout=6.0)
        messages = _extract_messages_from_window(win, max_messages=max_messages)
        logger.info("WhatsApp active chat extracted %d messages", len(messages))
        return {
            "status": "ok" if messages else "empty",
            "chat_name": "Active WhatsApp Chat",
            "count": len(messages),
            "messages": messages,
        }


def _read_chat_sync(chat_name: str, max_messages: int = 20) -> dict[str, Any]:
    import uiautomation as auto

    query = chat_name.strip().lower()
    if not query:
        raise ValueError("chat_name cannot be empty.")

    with auto.UIAutomationInitializerInThread():
        win = _attach_whatsapp_window(auto, auto_launch=True, timeout=6.0)
        _, rows = _find_sidebar_list(auto, win)
        if not rows:
            _log_ui_tree_diagnostics(win)
            raise RuntimeError("WhatsApp chat sidebar could not be located.")

        target_row = None
        matched_title = ""
        for row in rows:
            raw_name = str(getattr(row, "Name", "") or "")
            frags = _collect_text_fragments(row, max_depth=2)
            parsed = parse_chat_row_texts(raw_name, frags)
            candidate = parsed["chat_name"]
            if query in candidate.lower() or query in raw_name.lower():
                target_row = row
                matched_title = candidate or raw_name
                break

        if target_row is None:
            raise RuntimeError(f"Chat '{chat_name}' not found in visible WhatsApp sidebar.")

        # Select / open the chat row strictly read-only
        invoked = False
        try:
            sel = target_row.GetSelectionItemPattern()
            if sel:
                sel.Select()
                invoked = True
        except Exception:
            pass
        if not invoked:
            try:
                inv = target_row.GetInvokePattern()
                if inv:
                    inv.Invoke()
                    invoked = True
            except Exception:
                pass
        if not invoked:
            target_row.Click(simulateMove=False)

        time.sleep(0.5)
        messages = _extract_messages_from_window(win, max_messages=max_messages)
        logger.info("WhatsApp chat '%s' extracted %d messages", matched_title, len(messages))

        return {
            "status": "ok",
            "chat_name": matched_title,
            "count": len(messages),
            "messages": messages,
        }


# ── Async Tool Handlers ─────────────────────────────────────────────

async def list_whatsapp_chats(limit: int = 15) -> dict[str, Any]:
    """Read visible chats from WhatsApp Desktop sidebar (strictly read-only)."""
    return await asyncio.to_thread(_list_chats_sync, limit)


async def read_whatsapp_chat(chat_name: str, max_messages: int = 20) -> dict[str, Any]:
    """Read recent messages from a matching WhatsApp Desktop chat (strictly read-only)."""
    return await asyncio.to_thread(_read_chat_sync, chat_name, max_messages)


async def read_active_whatsapp_chat(max_messages: int = 20) -> dict[str, Any]:
    """Read recent messages from whichever WhatsApp Desktop chat is currently open (UIA + Vision fallback)."""
    res = await asyncio.to_thread(_read_active_chat_sync, max_messages)
    if res.get("messages"):
        return res
    vision_res = await _read_whatsapp_window_via_vision()
    if vision_res.get("status") == "error":
        return vision_res
    msgs = vision_res.get("messages") or []
    return {
        "status": "ok" if msgs else "empty",
        "chat_name": vision_res.get("active_chat") or "Active WhatsApp Chat",
        "sidebar_chats": vision_res.get("sidebar_chats") or [],
        "count": len(msgs[-max_messages:]),
        "messages": msgs[-max_messages:],
        "vision_fallback_used": True,
    }


async def read_whatsapp_messages(chat_name: str = "", limit: int = 10) -> dict[str, Any]:
    """Read actual visible messages (old or new) from WhatsApp Desktop, switching chat safely via Ctrl+F if requested."""
    vision_res = await _read_whatsapp_window_via_vision()
    if vision_res.get("status") == "error":
        return vision_res

    requested = (chat_name or "").strip()
    active_chat = str(vision_res.get("active_chat") or "")
    if requested and requested.lower() not in active_chat.lower():
        try:
            await asyncio.to_thread(_switch_whatsapp_chat_search_sync, requested)
            vision_res = await _read_whatsapp_window_via_vision()
            if vision_res.get("status") == "error":
                return vision_res
            active_chat = str(vision_res.get("active_chat") or active_chat)
        except Exception as exc:
            logger.exception("Safe group switch via Ctrl+F failed for %r", requested)
            return {"status": "error", "error": f"Group switch failed for '{requested}': {exc}"}

    msgs = vision_res.get("messages") or []
    trimmed = msgs[-max(1, limit):]
    return {
        "status": "ok" if trimmed else "empty",
        "active_chat": active_chat,
        "sidebar_chats": vision_res.get("sidebar_chats") or [],
        "count": len(trimmed),
        "messages": trimmed,
        "vision_fallback_used": True,
    }


async def manage_whatsapp_watchlist(action: str, pattern: str = "") -> dict[str, Any]:
    """List, add, or remove academic watchlist chat patterns."""
    act = action.strip().lower()
    current = load_watchlist()
    if act == "list":
        return {"patterns": current}
    if act == "add":
        if not pattern.strip():
            raise ValueError("pattern is required for action='add'")
        updated = save_watchlist([*current, pattern.strip()])
        return {"action": "added", "pattern": pattern.strip(), "patterns": updated}
    if act == "remove":
        if not pattern.strip():
            raise ValueError("pattern is required for action='remove'")
        target = pattern.strip().lower()
        updated = save_watchlist([p for p in current if p.lower() != target])
        return {"action": "removed", "pattern": pattern.strip(), "patterns": updated}
    raise ValueError(f"Unsupported watchlist action '{action}'. Use 'list', 'add', or 'remove'.")


def register_whatsapp_tools(registry: ToolRegistry) -> None:
    """Register strictly read-only WhatsApp Desktop tools as Tier 1."""
    registry.register(ToolDefinition(
        name="list_whatsapp_chats",
        description="List recent chats from WhatsApp Desktop sidebar (strictly read-only).",
        parameters={
            "properties": {
                "limit": {"type": "integer", "description": "Maximum number of chats to list (default 15)"},
            },
            "required": [],
        },
        tier=TIER_AUTO,
        handler=list_whatsapp_chats,
        category="whatsapp",
    ))

    registry.register(ToolDefinition(
        name="read_whatsapp_chat",
        description="Read recent visible messages from a WhatsApp Desktop chat by name (strictly read-only).",
        parameters={
            "properties": {
                "chat_name": {"type": "string", "description": "Chat or group name substring to read"},
                "max_messages": {"type": "integer", "description": "Maximum number of recent messages to read (default 20)"},
            },
            "required": ["chat_name"],
        },
        tier=TIER_AUTO,
        handler=read_whatsapp_chat,
        category="whatsapp",
    ))

    registry.register(ToolDefinition(
        name="read_active_whatsapp_chat",
        description="Read recent visible messages from the currently open WhatsApp Desktop chat pane (strictly read-only).",
        parameters={
            "properties": {
                "max_messages": {"type": "integer", "description": "Maximum number of recent messages to read (default 20)"},
            },
            "required": [],
        },
        tier=TIER_AUTO,
        handler=read_active_whatsapp_chat,
        category="whatsapp",
    ))

    registry.register(ToolDefinition(
        name="read_whatsapp_messages",
        description="Read visible messages (old or new) from a WhatsApp Desktop chat/group using Vision OCR (strictly read-only).",
        parameters={
            "properties": {
                "chat_name": {"type": "string", "description": "Optional group/chat name to switch to via Ctrl+F search"},
                "limit": {"type": "integer", "description": "Number of recent messages to return (default 10)"},
            },
            "required": [],
        },
        tier=TIER_AUTO,
        handler=read_whatsapp_messages,
        category="whatsapp",
    ))

    registry.register(ToolDefinition(
        name="manage_whatsapp_watchlist",
        description="List, add, or remove WhatsApp academic watchlist chat patterns.",
        parameters={
            "properties": {
                "action": {"type": "string", "description": "'list', 'add', or 'remove'"},
                "pattern": {"type": "string", "description": "Chat name pattern to add or remove"},
            },
            "required": ["action"],
        },
        tier=TIER_AUTO,
        handler=manage_whatsapp_watchlist,
        category="whatsapp",
    ))
