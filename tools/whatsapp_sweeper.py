"""
Strictly Read-Only WhatsApp Desktop Top-10 Deep Sweeper via Windows UI Automation.

SAFETY:
- NEVER focuses or types into any compose/message input box.
- NEVER sends messages or clicks send buttons.
- Only iterates visible sidebar chat rows, selects each safely, scrolls up cleanly
  through visible message panes (3-4 steps -> ~20-50 messages/chat), deduplicates into
  `data/comms_digest.db`, and aborts immediately on `Esc` or runtime budget expiry.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Optional

from memory.comms_digest import CommsDigestStore
from tools.whatsapp_reader import (
    _collect_text_fragments,
    _find_whatsapp_window,
    parse_chat_row_texts,
    parse_message_row_texts,
)

logger = logging.getLogger("yui.whatsapp_sweeper")

_COMPOSE_BLOCK_RE = re.compile(r"\b(?:type\s+a\s+message|message\s+box|compose|send)\b", re.IGNORECASE)


def _is_compose_control(ctrl: Any) -> bool:
    ctype = str(getattr(ctrl, "ControlTypeName", "") or "")
    name = str(getattr(ctrl, "Name", "") or "")
    aid = str(getattr(ctrl, "AutomationId", "") or "")
    if ctype == "EditControl" and "search" not in name.lower() and "search" not in aid.lower():
        return True
    if _COMPOSE_BLOCK_RE.search(f"{name} {aid}"):
        return True
    return False


def _rect_top_left_bottom(ctrl: Any) -> tuple[int, int, int, int]:
    try:
        r = ctrl.BoundingRectangle
        return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:
        return (0, 0, 0, 0)


def _extract_sidebar_chats(win: Any, top_chats: int = 10) -> list[tuple[Any, dict[str, Any]]]:
    """Locate the top-N visible left-sidebar chat rows ordered top-to-bottom."""
    _, win_top, win_right, _ = _rect_top_left_bottom(win)
    left_cutoff = win_right - 100
    try:
        win_left, _, w_right, _ = _rect_top_left_bottom(win)
        if w_right > win_left:
            left_cutoff = win_left + int((w_right - win_left) * 0.45)
    except Exception:
        pass

    candidates: list[tuple[int, Any, dict[str, Any]]] = []
    seen_names: set[str] = set()

    def _walk(node: Any, depth: int) -> None:
        if node is None or depth > 10 or len(candidates) >= top_chats * 3:
            return
        if _is_compose_control(node):
            return
        ctype = str(getattr(node, "ControlTypeName", "") or "")
        if ctype == "ListItemControl":
            l, t, r, b = _rect_top_left_bottom(node)
            if r > l and b > t and l <= left_cutoff and (r - l) <= 720:
                frags = _collect_text_fragments(node, max_depth=5)
                parsed = parse_chat_row_texts(str(getattr(node, "Name", "") or ""), frags)
                cname = parsed.get("chat_name", "").strip()
                if cname and cname.lower() not in seen_names:
                    seen_names.add(cname.lower())
                    candidates.append((t, node, parsed))
                return
        try:
            for ch in (node.GetChildren() or []):
                _walk(ch, depth + 1)
        except Exception:
            pass

    _walk(win, 0)
    candidates.sort(key=lambda x: x[0])
    return [(ctrl, meta) for _, ctrl, meta in candidates[:top_chats]]


def _find_message_pane(win: Any) -> Any | None:
    """Locate the right-side message list container safely without selecting compose boxes."""
    win_left, _, win_right, _ = _rect_top_left_bottom(win)
    mid_x = win_left + int((win_right - win_left) * 0.42) if win_right > win_left else 400
    best = None

    def _walk(node: Any, depth: int) -> None:
        nonlocal best
        if node is None or depth > 10 or best is not None:
            return
        if _is_compose_control(node):
            return
        ctype = str(getattr(node, "ControlTypeName", "") or "")
        if ctype in {"ListControl", "PaneControl", "DocumentControl"}:
            l, t, r, b = _rect_top_left_bottom(node)
            if r > l and (r - l) > 250 and l >= mid_x - 80 and (b - t) > 180:
                best = node
                return
        try:
            for ch in (node.GetChildren() or []):
                _walk(ch, depth + 1)
        except Exception:
            pass

    _walk(win, 0)
    return best


def _collect_visible_messages_in_pane(pane_or_win: Any) -> list[dict[str, Any]]:
    """Read visible message items safely without invoking compose boxes."""
    items: list[dict[str, Any]] = []
    seen_sigs: set[str] = set()

    def _walk(node: Any, depth: int) -> None:
        if node is None or depth > 12 or len(items) >= 80:
            return
        if _is_compose_control(node):
            return
        ctype = str(getattr(node, "ControlTypeName", "") or "")
        if ctype in {"ListItemControl", "GroupControl"}:
            frags = _collect_text_fragments(node, max_depth=6)
            parsed = parse_message_row_texts(str(getattr(node, "Name", "") or ""), frags)
            if parsed and parsed.get("body"):
                sig = f"{parsed.get('sender', '')}|{parsed.get('timestamp', '')}|{parsed['body'][:80]}"
                if sig not in seen_sigs:
                    seen_sigs.add(sig)
                    items.append(parsed)
                return
        try:
            for ch in (node.GetChildren() or []):
                _walk(ch, depth + 1)
        except Exception:
            pass

    _walk(pane_or_win, 0)
    return items


def _scroll_pane_up_safely(pane: Any) -> bool:
    """Attempt read-only upward scroll on message pane via UIA ScrollPattern or safe PageUp."""
    try:
        sp = pane.GetScrollPattern()
        if sp is not None:
            sp.Scroll(0, 1)  # Horizontal=NoAmount, Vertical=LargeDecrement (up)
            return True
    except Exception:
        pass
    try:
        if hasattr(pane, "SendKeys") and not _is_compose_control(pane):
            pane.SendKeys("{PageUp}", waitTime=0.05)
            return True
    except Exception:
        pass
    return False


def sweep_top_whatsapp_chats(
    top_chats: int = 10,
    msgs_per_chat: int = 35,
    total_timeout_s: float = 90.0,
    max_scrolls_per_chat: int = 4,
    abort_event: Optional[threading.Event] = None,
    digest_store: Optional[CommsDigestStore] = None,
    uia_module: Any = None,
    sleep_fn: Any = time.sleep,
) -> dict[str, Any]:
    """Sweep the top-N WhatsApp Desktop chats strictly read-only into `comms_digest.db`."""
    cancel = abort_event or threading.Event()
    deadline = time.monotonic() + max(5.0, float(total_timeout_s))
    chats_swept = 0
    messages_seen = 0
    collected_records: list[dict[str, Any]] = []
    esc_listener = None

    # Install non-blocking Esc emergency abort only for real desktop runs
    if uia_module is None and abort_event is None:
        try:
            from pynput import keyboard

            def _on_press(key):
                if key == keyboard.Key.esc:
                    cancel.set()
                    return False

            esc_listener = keyboard.Listener(on_press=_on_press)
            esc_listener.daemon = True
            esc_listener.start()
        except Exception:
            esc_listener = None

    try:
        if uia_module is None:
            import uiautomation as auto
        else:
            auto = uia_module

        ctx = auto.UIAutomationInitializerInThread() if hasattr(auto, "UIAutomationInitializerInThread") else None
        if ctx is not None:
            ctx.__enter__()
        try:
            win = _find_whatsapp_window(auto)
            if win is None:
                return {
                    "ok": False,
                    "aborted": False,
                    "chats_swept": 0,
                    "messages_seen": 0,
                    "messages_stored": 0,
                    "messages": [],
                    "error": "WhatsApp Desktop window not found or desktop session is locked.",
                }

            chat_entries = _extract_sidebar_chats(win, top_chats=max(1, min(15, int(top_chats))))
            if not chat_entries:
                return {
                    "ok": False,
                    "aborted": False,
                    "chats_swept": 0,
                    "messages_seen": 0,
                    "messages_stored": 0,
                    "messages": [],
                    "error": "No visible chat items found in WhatsApp Desktop sidebar.",
                }

            for row_ctrl, meta in chat_entries:
                if cancel.is_set() or time.monotonic() >= deadline:
                    break
                chat_name = str(meta.get("chat_name") or "Unknown Chat").strip()
                if _is_compose_control(row_ctrl):
                    continue

                # Safely select chat row (NEVER touching compose inputs)
                selected = False
                try:
                    sel = row_ctrl.GetSelectionItemPattern()
                    if sel is not None:
                        sel.Select()
                        selected = True
                except Exception:
                    pass
                if not selected:
                    try:
                        inv = row_ctrl.GetInvokePattern()
                        if inv is not None:
                            inv.Invoke()
                            selected = True
                    except Exception:
                        pass
                if not selected and hasattr(row_ctrl, "Click"):
                    try:
                        row_ctrl.Click(simulateMove=False)
                        selected = True
                    except Exception:
                        pass

                sleep_fn(0.22)
                chats_swept += 1
                pane = _find_message_pane(win) or win

                chat_msgs: list[dict[str, Any]] = []
                chat_sigs: set[str] = set()

                def _harvest() -> None:
                    for pm in _collect_visible_messages_in_pane(pane):
                        sig = f"{pm.get('sender', '')}|{pm.get('timestamp', '')}|{pm['body'][:80]}"
                        if sig not in chat_sigs:
                            chat_sigs.add(sig)
                            chat_msgs.append(pm)

                _harvest()
                for _ in range(max(0, min(5, int(max_scrolls_per_chat)))):
                    if cancel.is_set() or time.monotonic() >= deadline:
                        break
                    if len(chat_msgs) >= msgs_per_chat:
                        break
                    if not _scroll_pane_up_safely(pane):
                        break
                    sleep_fn(0.18)
                    before_n = len(chat_msgs)
                    _harvest()
                    if len(chat_msgs) == before_n:
                        break

                for pm in chat_msgs[:msgs_per_chat]:
                    messages_seen += 1
                    collected_records.append({
                        "source": "whatsapp",
                        "chat_name": chat_name,
                        "sender": str(pm.get("sender") or chat_name)[:160],
                        "subject": "",
                        "body": str(pm.get("body") or "")[:1200],
                        "sent_at": str(pm.get("timestamp") or meta.get("timestamp") or "")[:64],
                    })

            stored_count = 0
            if collected_records:
                store = digest_store or CommsDigestStore()
                try:
                    stored_count = int(store.upsert_messages(collected_records).get("inserted", 0))
                finally:
                    if digest_store is None:
                        store.close()

            return {
                "ok": not cancel.is_set(),
                "aborted": bool(cancel.is_set()),
                "chats_swept": chats_swept,
                "messages_seen": messages_seen,
                "messages_stored": stored_count,
                "messages": collected_records,
                "error": "Aborted by Esc/timeout." if cancel.is_set() else "",
            }
        finally:
            if ctx is not None:
                try:
                    ctx.__exit__(None, None, None)
                except Exception:
                    pass
    except Exception as exc:
        logger.warning("WhatsApp Top-10 sweep failed (%s): %s", type(exc).__name__, exc)
        return {
            "ok": False,
            "aborted": bool(cancel.is_set()),
            "chats_swept": chats_swept,
            "messages_seen": messages_seen,
            "messages_stored": 0,
            "messages": collected_records,
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        if esc_listener is not None:
            try:
                esc_listener.stop()
            except Exception:
                pass
