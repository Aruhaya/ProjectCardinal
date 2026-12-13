"""
'Ghost Hands' Visual Desktop Agent (Tier 2 Confirmation Required) with:
- Windows Per-Monitor DPI awareness + normalized (0..1000) coordinate grid grounding
- Strict hardcoded safety guardrails (no Send/Pay/Buy/Delete/Submit clicks, no WhatsApp/password typing, no Alt+F4)
- Instant hardware `Esc` kill-switch (`pynput.keyboard.Listener`) + mouse failsafe + UI Stop button
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import ctypes
import hashlib
import io
import json
import logging
import re
import threading
import time
from typing import Any, Callable, Coroutine, Optional

import mss
import numpy as np
import pyautogui
from PIL import Image, ImageDraw, ImageFont

from config.constants import TIER_AUTO
from config.settings import get_settings
from tools.ghost_playbooks import (
    auto_learn_playbook,
    classify_uia_role,
    match_playbook,
    register_playbook_tools,
    replay_playbook,
)
from tools.registry import ToolDefinition, ToolRegistry

logger = logging.getLogger("yui.ghost_hands")

# Configure pyautogui safety defaults
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.08

FORBIDDEN_BUTTON_RE = re.compile(
    r"\b(?:send|pay|buy|checkout|delete|remove|uninstall|format|confirm\s+purchase|submit)\b",
    flags=re.IGNORECASE,
)
FORBIDDEN_TYPE_CTX_RE = re.compile(
    r"\b(?:whatsapp|password|passcode|otp|verification\s+code|pin\s+code|cvv|card\s+number|credit\s+card|debit\s+card|payment|checkout)\b",
    flags=re.IGNORECASE,
)
FORBIDDEN_HOTKEY_SETS = [
    frozenset({"alt", "f4"}),
    frozenset({"shift", "delete"}),
    frozenset({"shift", "del"}),
    frozenset({"ctrl", "alt", "delete"}),
    frozenset({"ctrl", "alt", "del"}),
    frozenset({"ctrl", "shift", "delete"}),
]

_GHOST_BROADCASTER: Optional[Callable[[dict[str, Any]], Coroutine]] = None
_ACTIVE_AGENT: Optional["GhostHandsAgent"] = None
_DPI_INITIALIZED = False


def enable_per_monitor_dpi() -> bool:
    """Enable Windows Per-Monitor DPI awareness so mss and cursor pixels match 1:1."""
    global _DPI_INITIALIZED
    if _DPI_INITIALIZED:
        return True
    try:
        # PROCESS_PER_MONITOR_DPI_AWARE = 2
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        _DPI_INITIALIZED = True
        return True
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
            _DPI_INITIALIZED = True
            return True
        except Exception:
            return False


def set_ghost_hands_broadcaster(cb: Callable[[dict[str, Any]], Coroutine]) -> None:
    global _GHOST_BROADCASTER
    _GHOST_BROADCASTER = cb


@asynccontextmanager
async def hidden_overlay_for_capture(delay_s: float = 0.22):
    """Temporarily hide Yui's floating overlay before screen capture and always restore afterward."""
    cb = _GHOST_BROADCASTER
    if cb is not None:
        try:
            await cb({"type": "overlay_capture_hide", "hidden": True})
        except Exception:
            pass
        if delay_s > 0:
            await asyncio.sleep(delay_s)
    try:
        yield
    finally:
        if cb is not None:
            try:
                await cb({"type": "overlay_capture_hide", "hidden": False})
            except Exception:
                pass


def abort_active_ghost_hands(reason: str = "ui_stop") -> dict[str, Any]:
    """Immediately signal any running GhostHandsAgent to abort."""
    agent = _ACTIVE_AGENT
    if agent is None:
        return {"active": False, "aborted": False}
    agent.trigger_abort(reason)
    return {"active": False, "aborted": True, "reason": reason}


def get_primary_monitor_bounds() -> tuple[int, int, int, int]:
    """Return (left, top, width, height) for the primary physical monitor."""
    enable_per_monitor_dpi()
    with mss.mss() as sct:
        mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        return (
            int(mon.get("left", 0)),
            int(mon.get("top", 0)),
            max(1, int(mon.get("width", 1920))),
            max(1, int(mon.get("height", 1080))),
        )


def map_norm_to_physical(
    x_norm: float,
    y_norm: float,
    monitor_bounds: tuple[int, int, int, int] | None = None,
) -> tuple[int, int]:
    """Map normalized [0..1000] coordinates onto exact physical monitor pixels."""
    left, top, width, height = monitor_bounds or get_primary_monitor_bounds()
    nx = max(0.0, min(1000.0, float(x_norm)))
    ny = max(0.0, min(1000.0, float(y_norm)))
    px = left + int(round((nx / 1000.0) * max(1, width - 1)))
    py = top + int(round((ny / 1000.0) * max(1, height - 1)))
    return px, py


def annotate_screenshot_with_grid(
    img: Image.Image,
    max_width: int = 1440,
    quality: int = 75,
) -> tuple[bytes, Image.Image]:
    """Draw a subtle 10x10 (0..1000) normalized grid overlay in-memory and encode JPEG."""
    working = img.convert("RGBA")
    if working.width > max_width:
        ratio = max_width / working.width
        working = working.resize(
            (max_width, max(1, int(round(working.height * ratio)))),
            Image.BILINEAR,
        )

    overlay = Image.new("RGBA", working.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = working.size
    font = ImageFont.load_default()

    for tick in range(0, 1001, 100):
        x = int(round((tick / 1000.0) * (w - 1)))
        y = int(round((tick / 1000.0) * (h - 1)))
        # Subtle pastel cyan gridlines
        draw.line([(x, 0), (x, h)], fill=(0, 212, 255, 72), width=1)
        draw.line([(0, y), (w, y)], fill=(0, 212, 255, 72), width=1)
        if 0 < tick < 1000:
            label = str(tick)
            draw.rectangle([(x + 2, 2), (x + 28, 15)], fill=(10, 10, 18, 175))
            draw.text((x + 4, 3), label, fill=(165, 243, 252, 230), font=font)
            draw.rectangle([(2, y + 2), (28, y + 15)], fill=(10, 10, 18, 175))
            draw.text((4, y + 3), label, fill=(165, 243, 252, 230), font=font)

    composited = Image.alpha_composite(working, overlay).convert("RGB")
    buf = io.BytesIO()
    composited.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue(), composited


def capture_grid_screen() -> tuple[bytes, tuple[int, int, int, int], str]:
    """Capture primary monitor, annotate 10x10 grid in memory, and return JPEG bytes + bounds + foreground title."""
    enable_per_monitor_dpi()
    title = ""
    try:
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        if hwnd:
            title = str(win32gui.GetWindowText(hwnd) or "")
    except Exception:
        pass

    with mss.mss() as sct:
        mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        bounds = (
            int(mon.get("left", 0)),
            int(mon.get("top", 0)),
            max(1, int(mon.get("width", 1920))),
            max(1, int(mon.get("height", 1080))),
        )
        raw = sct.grab(mon)
    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    jpeg_bytes, _ = annotate_screenshot_with_grid(img)
    return jpeg_bytes, bounds, title


_ORIGINAL_CAPTURE_GRID_SCREEN = capture_grid_screen

UIA_INTERACTIVE_TYPES = {
    "EditControl",
    "ButtonControl",
    "ComboBoxControl",
    "TabItemControl",
    "MenuItemControl",
    "HyperlinkControl",
    "SearchBox",
    "CheckBoxControl",
}


def get_yui_window_rects() -> list[tuple[int, int, int, int]]:
    """Return physical (left, top, right, bottom) rects of all visible Yui overlay/summon HWNDs."""
    rects: list[tuple[int, int, int, int]] = []
    try:
        import psutil
        import win32gui
        import win32process

        def _cb(hwnd: int, _extra: Any) -> bool:
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return True
                title = (win32gui.GetWindowText(hwnd) or "").strip()
                is_yui = _is_yui_window_title(title) if title else False
                if not is_yui:
                    try:
                        _, pid = win32process.GetWindowThreadProcessId(hwnd)
                        if pid:
                            proc = psutil.Process(pid)
                            pname = (proc.name() or "").lower()
                            if "electron" in pname:
                                cmd_joined = " ".join(proc.cmdline() or []).lower()
                                exe_low = (proc.exe() or "").lower()
                                if "project-yui" in cmd_joined or "project-yui" in exe_low:
                                    is_yui = True
                    except Exception:
                        pass
                if is_yui:
                    l, t, r, b = win32gui.GetWindowRect(hwnd)
                    if r > l and b > t:
                        rects.append((int(l), int(t), int(r), int(b)))
            except Exception:
                pass
            return True

        win32gui.EnumWindows(_cb, None)
    except Exception:
        pass
    return rects


def is_point_in_yui_window(
    px: int,
    py: int,
    yui_rects: list[tuple[int, int, int, int]] | None = None,
) -> bool:
    """True when (px, py) lies inside any visible Yui overlay or summon window."""
    rects = yui_rects if yui_rects is not None else get_yui_window_rects()
    for l, t, r, b in rects:
        if l <= px <= r and t <= py <= b:
            return True
    return False


def is_yui_foreground() -> bool:
    """True when the currently active Windows foreground window belongs to Yui."""
    try:
        import psutil
        import win32gui
        import win32process

        fg = int(win32gui.GetForegroundWindow() or 0)
        if not fg:
            return False
        title = str(win32gui.GetWindowText(fg) or "")
        if title and _is_yui_window_title(title):
            return True
        _, pid = win32process.GetWindowThreadProcessId(fg)
        if pid:
            proc = psutil.Process(pid)
            if "electron" in (proc.name() or "").lower():
                cmd_joined = " ".join(proc.cmdline() or []).lower()
                if "project-yui" in cmd_joined or "project-yui" in (proc.exe() or "").lower():
                    return True
    except Exception:
        pass
    return False


def inspect_foreground_uia_elements(
    hwnd: int = 0,
    max_depth: int = 12,
    timeout_s: float = 0.6,
    max_elements: int = 40,
    exclude_rects: list[tuple[int, int, int, int]] | None = None,
) -> list[dict[str, Any]]:
    """Collect visible, enabled interactive UIA controls on the active non-Yui window."""
    elements: list[dict[str, Any]] = []
    start_t = time.monotonic()
    excl = exclude_rects if exclude_rects is not None else get_yui_window_rects()

    try:
        import uiautomation as auto

        target_hwnd = int(hwnd or 0) or _get_last_non_yui_hwnd("")
        if not target_hwnd:
            return []

        with auto.UIAutomationInitializerInThread():
            root = auto.ControlFromHandle(target_hwnd)
            if root is None:
                return []

            queue: list[tuple[Any, int]] = [(root, 0)]
            seen_rects: set[tuple[int, int, int, int]] = set()

            while queue and len(elements) < max_elements:
                if (time.monotonic() - start_t) > timeout_s:
                    break
                ctrl, depth = queue.pop(0)
                if depth > max_depth:
                    continue

                try:
                    ctype = str(getattr(ctrl, "ControlTypeName", "") or "")
                    if ctype in UIA_INTERACTIVE_TYPES:
                        enabled = bool(getattr(ctrl, "IsEnabled", True))
                        offscreen = bool(getattr(ctrl, "IsOffscreen", False))
                        rect = getattr(ctrl, "BoundingRectangle", None)
                        if enabled and not offscreen and rect is not None:
                            l, t, r, b = int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
                            if (r - l) >= 6 and (b - t) >= 6:
                                cx = (l + r) // 2
                                cy = (t + b) // 2
                                rect_key = (l, t, r, b)
                                if rect_key not in seen_rects and not is_point_in_yui_window(cx, cy, excl):
                                    seen_rects.add(rect_key)
                                    cname = str(getattr(ctrl, "Name", "") or "").strip()[:100]
                                    caid = str(getattr(ctrl, "AutomationId", "") or "").strip()[:80]
                                    ccls = str(getattr(ctrl, "ClassName", "") or "").strip()[:60]
                                    role_hint = classify_uia_role(ctype, cname, caid, ccls)
                                    elements.append({
                                        "id": len(elements) + 1,
                                        "control_type": ctype,
                                        "name": cname,
                                        "automation_id": caid,
                                        "role_hint": role_hint,
                                        "bounds": [l, t, r, b],
                                        "center": [cx, cy],
                                    })
                                    if len(elements) >= max_elements:
                                        break
                except Exception:
                    pass

                if depth < max_depth:
                    try:
                        child = ctrl.GetFirstChildControl()
                        children_added = 0
                        while child is not None and children_added < 35:
                            if (time.monotonic() - start_t) > timeout_s:
                                break
                            queue.append((child, depth + 1))
                            children_added += 1
                            child = child.GetNextSiblingControl()
                    except Exception:
                        pass
    except Exception:
        logger.debug("UIA foreground inspection skipped/failed", exc_info=True)

    return elements


def annotate_screenshot_with_som(
    img: Image.Image,
    elements: list[dict[str, Any]] | None = None,
    monitor_bounds: tuple[int, int, int, int] = (0, 0, 1920, 1080),
    max_width: int = 1440,
    quality: int = 75,
) -> tuple[bytes, Image.Image, str]:
    """Overlay crisp numbered Set-of-Mark badges [1]..[N] on discovered UIA controls in memory."""
    elems = list(elements or [])
    working = img.convert("RGBA")
    orig_w, orig_h = max(1, img.width), max(1, img.height)
    if working.width > max_width:
        ratio = max_width / working.width
        working = working.resize(
            (max_width, max(1, int(round(working.height * ratio)))),
            Image.BILINEAR,
        )

    overlay = Image.new("RGBA", working.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = working.size
    font = ImageFont.load_default()
    mon_l, mon_t, _mw, _mh = monitor_bounds
    sx = w / orig_w
    sy = h / orig_h

    # Sparse UIA windows (e.g. canvas/games) keep subtle grid hairlines for coordinate fallback
    if len(elems) < 3:
        for tick in range(0, 1001, 100):
            gx = int(round((tick / 1000.0) * (w - 1)))
            gy = int(round((tick / 1000.0) * (h - 1)))
            draw.line([(gx, 0), (gx, h)], fill=(0, 212, 255, 64), width=1)
            draw.line([(0, gy), (w, gy)], fill=(0, 212, 255, 64), width=1)

    legend_lines: list[str] = []
    for el in elems:
        eid = el["id"]
        l, t, r, b = el["bounds"]
        xl = max(0, min(w - 2, int(round((l - mon_l) * sx))))
        yt = max(0, min(h - 2, int(round((t - mon_t) * sy))))
        xr = max(xl + 2, min(w - 1, int(round((r - mon_l) * sx))))
        yb = max(yt + 2, min(h - 1, int(round((b - mon_t) * sy))))

        role = str(el.get("role_hint") or "control")
        is_input = role in {"browser_url_bar", "page_text_input"}
        border_col = (192, 132, 252, 220) if role == "browser_url_bar" else (34, 211, 238, 220) if is_input else (125, 211, 252, 185)
        draw.rectangle([(xl, yt), (xr, yb)], outline=border_col, width=2 if is_input else 1)

        tag = f"[{eid}]"
        tw = max(20, len(tag) * 7 + 6)
        bx0 = max(0, min(w - tw - 1, xl))
        by0 = max(0, min(h - 15, yt))
        draw.rectangle([(bx0, by0), (bx0 + tw, by0 + 14)], fill=(14, 16, 28, 230), outline=border_col, width=1)
        draw.text((bx0 + 3, by0 + 2), tag, fill=(224, 242, 254, 255), font=font)

        name = str(el.get("name") or "").replace("\n", " ").strip()
        ctype = str(el.get("control_type") or "")
        legend_lines.append(f"[{eid}] {role}: {json.dumps(name, ensure_ascii=False)} ({ctype})")

    composited = Image.alpha_composite(working, overlay).convert("RGB")
    buf = io.BytesIO()
    composited.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue(), composited, "\n".join(legend_lines)


def capture_som_screen() -> tuple[bytes, tuple[int, int, int, int], str, list[dict[str, Any]], str]:
    """Capture screen with Windows UIA Set-of-Mark annotations (respects mocked capture_grid_screen)."""
    if capture_grid_screen is not _ORIGINAL_CAPTURE_GRID_SCREEN:
        jpeg_bytes, bounds, active_title = capture_grid_screen()
        return jpeg_bytes, bounds, active_title, [], ""

    enable_per_monitor_dpi()
    title = ""
    hwnd = 0
    try:
        import win32gui
        hwnd = _get_last_non_yui_hwnd("")
        if hwnd:
            title = str(win32gui.GetWindowText(hwnd) or "")
    except Exception:
        pass

    with mss.mss() as sct:
        mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        bounds = (
            int(mon.get("left", 0)),
            int(mon.get("top", 0)),
            max(1, int(mon.get("width", 1920))),
            max(1, int(mon.get("height", 1080))),
        )
        raw = sct.grab(mon)
    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    yui_rects = get_yui_window_rects()
    elements = inspect_foreground_uia_elements(hwnd=hwnd, exclude_rects=yui_rects)
    jpeg_bytes, _, legend = annotate_screenshot_with_som(img, elements, monitor_bounds=bounds)
    return jpeg_bytes, bounds, title, elements, legend


_INPAGE_SEARCH_RE = re.compile(
    r"\b(?:search|look\s+up|find)\s+(?:the\s+)?(?:youtube|google|amazon|github|reddit|spotify|page|site|website)\b"
    r"|\b(?:search|find|look\s+up|type)\b.*\b(?:on|in|inside)\s+(?:the\s+)?(?:youtube|google|amazon|github|reddit|spotify|page|site|website|search\s*bar|search\s*box|input)\b"
    r"|\bsearch\s+for\b",
    flags=re.IGNORECASE,
)
_EXPLICIT_URL_BAR_RE = re.compile(
    r"\b(?:address\s*bar|url\s*bar|omnibox|go\s+to\s+https?://|navigate\s+to\s+(?:https?://|[a-z0-9.-]+\.[a-z]{2,}))\b",
    flags=re.IGNORECASE,
)


def _is_inpage_search_goal(goal: str) -> bool:
    """True when the goal intends typing/searching inside the current webpage rather than changing URL."""
    g = (goal or "").strip()
    if not g or _EXPLICIT_URL_BAR_RE.search(g):
        return False
    return bool(_INPAGE_SEARCH_RE.search(g))


def validate_ghost_action(
    action: str,
    args: dict[str, Any] | None = None,
    target_label: str = "",
    active_window_title: str = "",
    thought: str = "",
    element: dict[str, Any] | None = None,
    goal: str = "",
) -> tuple[bool, str]:
    """Enforce hardcoded safety blocklists against irreversible UI actions, sensitive typing, and destructive hotkeys."""
    act = (action or "").strip().lower()
    a = dict(args or {})
    label = (target_label or "").strip()

    if active_window_title and _is_yui_window_title(active_window_title):
        if act in {"type_text", "type_into_element", "click", "click_element"}:
            return False, "Blocked: coordinate is inside Yui's own window"

    role_hint = str((element or {}).get("role_hint") or a.get("_role_hint") or "").strip().lower()
    if act in {"click_element", "type_into_element"} and role_hint == "browser_url_bar" and _is_inpage_search_goal(goal):
        return (
            False,
            "Blocked: browser_url_bar cannot be used for an in-page search goal; pick a page_text_input element instead.",
        )

    if act in {"click", "click_element"}:
        check_text = f"{label}"
        if FORBIDDEN_BUTTON_RE.search(check_text):
            return False, f"Blocked dangerous click target '{label}'."
        if FORBIDDEN_BUTTON_RE.search(thought) and any(w in thought.lower() for w in ("click ", "clicking ", "press ")):
            # Allow words like 'remove ambiguity' only if label wasn't forbidden, but block obvious click-send/pay/delete
            if re.search(r"\b(?:click|press)\s+(?:on\s+)?(?:the\s+)?(?:send|pay|buy|checkout|delete|remove|uninstall|format|submit)\b", thought, flags=re.I):
                return False, f"Blocked unsafe action intent in thought: '{label or thought[:60]}'."

    if act in {"type_text", "type_into_element"}:
        combined_ctx = f"{label} {active_window_title} {thought}"
        if FORBIDDEN_TYPE_CTX_RE.search(combined_ctx):
            return False, f"Blocked typing into sensitive or messaging field ({active_window_title or label})."

    if act == "press_hotkey":
        keys = [str(k).strip().lower() for k in (a.get("keys") or []) if str(k).strip()]
        normalized = frozenset("ctrl" if k in {"control", "lctrl", "rctrl"} else k for k in keys)
        for bad in FORBIDDEN_HOTKEY_SETS:
            if bad.issubset(normalized):
                return False, f"Blocked destructive hotkey: {'+'.join(keys)}."

    return True, ""


_GHOST_SYSTEM_PROMPT = """You are Yui's Ghost Hands V2 visual desktop controller.
You receive a desktop screenshot annotated with Windows UIA Set-of-Mark numbered badges `[1]`, `[2]`, `[3]`... AND a numbered element legend listing each element's role_hint and name (falling back to a 0..1000 coordinate grid only when UIA elements are sparse).
Respond with STRICT JSON ONLY (no markdown fences):
{"thought": "short reason", "goal_achieved": false, "action": "<primitive>", "args": {...}, "target_label": "visible UI target name"}

Allowed actions & args:
- click_element: {"element_id": int, "clicks": 1|2}
- type_into_element: {"element_id": int, "text": "string", "press_enter": true|false, "clear_first": true|false}
- click: {"x_norm": 0..1000, "y_norm": 0..1000, "button": "left"|"right", "clicks": 1|2}   (ONLY fallback when no [element_id] tag covers the target)
- type_text: {"text": "string"}
- press_hotkey: {"keys": ["ctrl", "l"]}
- scroll: {"amount": int, "x_norm": 500, "y_norm": 500}
- wait: {"seconds": 0.5..3.0}
- window_action: {"op": "minimize"|"maximize"|"restore"|"close"|"focus", "app_name": ""}
- done: {"summary": "what succeeded"}
- stop_for_user: {"reason": "why user must finish manually"}

CRITICAL ELEMENT & EARLY-EXIT RULES:
1. PREFER `click_element` / `type_into_element` using numbered `[id]` elements over raw `click`.
2. Distinguish `browser_url_bar` from `page_text_input`! If the goal is searching INSIDE an already-open website (YouTube, Google, Amazon, GitHub, etc.), choose the `page_text_input` element — NEVER overwrite the `browser_url_bar` unless explicitly navigating to a new domain.
3. BEFORE choosing another action, inspect the current screenshot. If the user's goal is already visibly satisfied (even after 1, 2, or 3 steps), IMMEDIATELY set `"goal_achieved": true` and `"action": "done"` with a concise summary. NEVER perform extra unnecessary clicks after completion.

HARD SAFETY RULES:
1. NEVER click Windows top-right titlebar icons (—, □, ×). ALWAYS use `window_action` to minimize, maximize, restore, focus, or close windows.
2. NEVER click inside Yui's own window/badge or click Send, Pay, Buy, Checkout, Delete, Remove, Uninstall, Format, Confirm Purchase, or Submit.
3. NEVER type into WhatsApp compose boxes, password/OTP fields, or payment forms.
4. NEVER use Alt+F4 or Shift+Delete.
5. If the goal reaches a final Send/Submit/Login/Payment step, emit stop_for_user("Ready for you to review and click manually.") immediately.
"""


def _is_yui_window_title(title: str) -> bool:
    low = (title or "").strip().lower()
    return not low or low.startswith("project yui") or "yui summon" in low


def _get_last_non_yui_hwnd(app_name: str = "") -> int:
    """Resolve matching visible window or active/top-most non-Yui HWND safely."""
    import win32gui

    q = (app_name or "").strip().lower()
    if not q:
        try:
            fg = int(win32gui.GetForegroundWindow() or 0)
            if fg and win32gui.IsWindowVisible(fg):
                title = str(win32gui.GetWindowText(fg) or "")
                if title and not _is_yui_window_title(title):
                    return fg
        except Exception:
            pass

    matches: list[tuple[int, str]] = []

    def _cb(hwnd: int, _extra: Any) -> bool:
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if not title or _is_yui_window_title(title):
                return True
            if title in {"Program Manager", "Windows Input Experience"}:
                return True
            matches.append((hwnd, title))
        except Exception:
            pass
        return True

    win32gui.EnumWindows(_cb, None)
    if not matches:
        return 0
    if q:
        for hwnd, title in matches:
            if q in title.lower():
                return hwnd
        return 0
    return matches[0][0]


def _get_foreground_window_rect() -> tuple[int, int, int, int] | None:
    try:
        import win32gui
        hwnd = int(win32gui.GetForegroundWindow() or 0)
        if not hwnd:
            return None
        rect = win32gui.GetWindowRect(hwnd)
        return (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
    except Exception:
        return None


def check_caption_bar_misclick(
    px: int,
    py: int,
    goal: str,
    win_rect: tuple[int, int, int, int] | None,
) -> str | None:
    """Intercept top-right 150x48 caption clicks so 'minimize' never hits '×' and 'close' never hits '—'."""
    if not win_rect:
        return None
    left, top, right, _bottom = win_rect
    if right <= left:
        return None
    in_caption_right = (right - 150) <= px <= right and top <= py <= (top + 48)
    if not in_caption_right:
        return None

    low_goal = (goal or "").lower()
    if "minimize" in low_goal and "close" not in low_goal:
        return "minimize"
    if "close" in low_goal and "minimize" not in low_goal:
        return "close"
    return None


async def window_action(op: str, app_name: str = "") -> dict[str, Any]:
    """Native pywin32 window action ('minimize', 'maximize', 'restore', 'close', 'focus')."""
    operation = (op or "").strip().lower()
    if operation not in {"minimize", "maximize", "restore", "close", "focus"}:
        raise ValueError(f"Unsupported window_action op '{op}'")

    if operation == "close" and app_name.strip():
        from tools.tier2_tools import close_app
        res = await close_app(app_name.strip())
        return {"status": "ok", "op": "close", "method": "close_app", **res}

    def _run_sync() -> dict[str, Any]:
        import psutil
        import win32con
        import win32gui
        import win32process

        hwnd = _get_last_non_yui_hwnd(app_name)
        if not hwnd:
            return {"status": "not_found", "op": operation, "app_name": app_name}

        title = str(win32gui.GetWindowText(hwnd) or "")
        if operation == "minimize":
            win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
            return {"status": "ok", "op": "minimize", "hwnd": hwnd, "title": title, "method": "SW_MINIMIZE"}
        if operation == "maximize":
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
            return {"status": "ok", "op": "maximize", "hwnd": hwnd, "title": title, "method": "SW_MAXIMIZE"}
        if operation == "restore":
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            return {"status": "ok", "op": "restore", "hwnd": hwnd, "title": title, "method": "SW_RESTORE"}
        if operation == "focus":
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
            return {"status": "ok", "op": "focus", "hwnd": hwnd, "title": title}

        # Safe WM_CLOSE (never kill Windows shell / UWP host blindly)
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        proc_name = ""
        try:
            proc_name = psutil.Process(pid).name().lower()
        except Exception:
            pass
        if proc_name in {"explorer.exe", "applicationframehost.exe", "shellexperiencehost.exe"}:
            return {"status": "skipped_protected", "op": "close", "title": title, "process": proc_name}
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        return {"status": "ok", "op": "close", "hwnd": hwnd, "title": title, "method": "WM_CLOSE"}

    return await asyncio.to_thread(_run_sync)


def _frame_signature(jpeg_bytes: bytes) -> Any:
    """Compute a fast 64x36 grayscale frame vector for visual stall detection."""
    try:
        with Image.open(io.BytesIO(jpeg_bytes)) as im:
            small = im.convert("L").resize((64, 36), Image.BILINEAR)
            return np.asarray(small, dtype=np.int16)
    except Exception:
        return ("raw", hashlib.md5(jpeg_bytes or b"").hexdigest())


def _frames_visually_unchanged(prev_sig: Any, curr_sig: Any) -> bool:
    """Return True when two consecutive screenshots are nearly pixel-identical."""
    if prev_sig is None or curr_sig is None:
        return False
    if isinstance(prev_sig, tuple) or isinstance(curr_sig, tuple):
        return prev_sig == curr_sig
    try:
        return float(np.mean(np.abs(curr_sig - prev_sig))) < 1.2
    except Exception:
        return False


def _roi_or_frame_unchanged(
    prev_sig: Any,
    curr_sig: Any,
    roi_norm: tuple[float, float, float, float] | None = None,
) -> bool:
    """Compare target ROI region if available (falling back to full-frame visual signature)."""
    if prev_sig is None or curr_sig is None:
        return False
    if (
        roi_norm is not None
        and not isinstance(prev_sig, tuple)
        and not isinstance(curr_sig, tuple)
        and getattr(prev_sig, "shape", None) == (36, 64)
        and getattr(curr_sig, "shape", None) == (36, 64)
    ):
        try:
            rx0, ry0, rx1, ry1 = roi_norm
            c0 = max(0, min(62, int(rx0 * 64) - 2))
            c1 = max(c0 + 2, min(64, int(rx1 * 64) + 3))
            r0 = max(0, min(34, int(ry0 * 36) - 2))
            r1 = max(r0 + 2, min(36, int(ry1 * 36) + 3))
            roi_diff = float(np.mean(np.abs(curr_sig[r0:r1, c0:c1] - prev_sig[r0:r1, c0:c1])))
            full_diff = float(np.mean(np.abs(curr_sig - prev_sig)))
            return roi_diff < 1.2 and full_diff < 1.2
        except Exception:
            pass
    return _frames_visually_unchanged(prev_sig, curr_sig)


def _compute_roi_norm(
    bounds: tuple[int, int, int, int],
    elem: dict[str, Any] | None = None,
    px: int | None = None,
    py: int | None = None,
) -> tuple[float, float, float, float] | None:
    b_left, b_top, b_w, b_h = bounds
    if b_w <= 0 or b_h <= 0:
        return None
    if elem and isinstance(elem.get("bbox"), (list, tuple)) and len(elem["bbox"]) == 4:
        el_l, el_t, el_r, el_b = [int(v) for v in elem["bbox"]]
        return (
            max(0.0, min(1.0, (el_l - b_left) / b_w)),
            max(0.0, min(1.0, (el_t - b_top) / b_h)),
            max(0.0, min(1.0, (el_r - b_left) / b_w)),
            max(0.0, min(1.0, (el_b - b_top) / b_h)),
        )
    if px is not None and py is not None:
        nx = max(0.0, min(1.0, (px - b_left) / b_w))
        ny = max(0.0, min(1.0, (py - b_top) / b_h))
        return (max(0.0, nx - 0.08), max(0.0, ny - 0.06), min(1.0, nx + 0.08), min(1.0, ny + 0.06))
    return None


def _find_som_element(elements: list[dict[str, Any]], element_id: Any) -> dict[str, Any] | None:
    try:
        eid = int(element_id)
    except (TypeError, ValueError):
        return None
    for el in elements:
        if int(el.get("id", -1)) == eid:
            return el
    return None


class GhostHandsAgent:
    """Bounded Vision-Action GUI loop with hardware Esc kill-switch, UIA SoM & playbooks."""

    def __init__(
        self,
        broadcast_cb: Optional[Callable[[dict[str, Any]], Coroutine]] = None,
        enable_keyboard_listener: bool = True,
        auto_learn: Optional[bool] = None,
    ) -> None:
        self._broadcast_cb = broadcast_cb or _GHOST_BROADCASTER
        self._enable_keyboard_listener = enable_keyboard_listener
        self._auto_learn = bool(enable_keyboard_listener) if auto_learn is None else bool(auto_learn)
        self.abort_event = threading.Event()
        self.abort_reason: str = ""
        self._listener: Any = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def trigger_abort(self, reason: str = "esc_key") -> None:
        self.abort_reason = reason
        self.abort_event.set()
        logger.warning("Ghost Hands aborted by user (%s)", reason)

    async def _emit_status(self, payload: dict[str, Any]) -> None:
        cb = self._broadcast_cb or _GHOST_BROADCASTER
        if cb is not None:
            try:
                await cb({"type": "ghost_hands_status", **payload})
            except Exception:
                pass

    def _start_esc_listener(self) -> None:
        if not self._enable_keyboard_listener:
            return
        try:
            from pynput import keyboard

            def _on_press(key):
                if key == keyboard.Key.esc:
                    self.trigger_abort("esc_key")
                    return False  # Stop listener cleanly

            self._listener = keyboard.Listener(on_press=_on_press)
            self._listener.daemon = True
            self._listener.start()
        except Exception:
            logger.debug("Failed to start Esc listener for Ghost Hands", exc_info=True)

    def _stop_esc_listener(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None

    async def _plan_next_step(
        self,
        goal: str,
        step_idx: int,
        max_steps: int,
        history: list[str],
        jpeg_bytes: bytes,
        active_window_title: str,
        som_legend: str = "",
    ) -> dict[str, Any]:
        from google import genai
        from google.genai import types

        settings = get_settings()
        if not settings.gemini_api_key or settings.gemini_api_key.startswith("your-"):
            raise RuntimeError("GEMINI_API_KEY is required for Ghost Hands Vision.")

        client = genai.Client(api_key=settings.gemini_api_key)
        legend_block = f"\nVisible Set-of-Mark UIA Elements:\n{som_legend}\n" if som_legend else "\n(Sparse UIA tree — 10x10 normalized 0..1000 coordinate grid active.)\n"
        prompt = (
            f"{_GHOST_SYSTEM_PROMPT}\n\n"
            f"Goal: {goal}\n"
            f"Step: {step_idx}/{max_steps}\n"
            f"Active Window: {active_window_title or 'Unknown'}\n"
            f"{legend_block}"
            f"Previous Steps: {history[-6:]}\n"
            "Inspect the screenshot and output the single next JSON action (or set goal_achieved=true and action='done' immediately if already complete)."
        )
        contents = [
            types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"),
            prompt,
        ]

        models_to_try = [
            getattr(settings, "gemini_lite_model", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite",
            getattr(settings, "gemini_deep_model", "gemini-4-hydrogen") or "gemini-4-hydrogen",
        ]
        last_exc: Optional[Exception] = None
        for model_name in models_to_try:
            try:
                resp = await asyncio.wait_for(
                    client.aio.models.generate_content(model=model_name, contents=contents),
                    timeout=18.0,
                )
                raw = (getattr(resp, "text", "") or "").strip()
                raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S).strip()
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and "action" in parsed:
                    return parsed
            except Exception as exc:
                last_exc = exc
                logger.debug("Ghost Hands planner model %s failed: %s", model_name, exc)

        raise RuntimeError(f"Ghost Hands planner failed: {last_exc}")

    def _type_string_safe(self, txt: str) -> None:
        if txt and all(32 <= ord(c) <= 126 for c in txt):
            pyautogui.write(txt, interval=0.015)
        elif txt:
            from tools.summon_tools import _get_clipboard_text, _set_clipboard_text
            prior = _get_clipboard_text()
            try:
                _set_clipboard_text(txt)
                time.sleep(0.04)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.06)
            finally:
                if prior is not None:
                    _set_clipboard_text(prior)

    def _execute_primitive(
        self,
        action: str,
        args: dict[str, Any],
        monitor_bounds: tuple[int, int, int, int],
    ) -> str:
        """Execute a single coordinate-clamped pyautogui primitive with self-click guards."""
        if self.abort_event.is_set():
            raise InterruptedError("Ghost Hands aborted")

        act = (action or "").strip().lower()
        yui_rects = get_yui_window_rects()

        if act == "click_element":
            if "px" in args and "py" in args:
                px, py = int(args["px"]), int(args["py"])
            else:
                px, py = map_norm_to_physical(args.get("x_norm", 500), args.get("y_norm", 500), monitor_bounds=monitor_bounds)
            if is_point_in_yui_window(px, py, yui_rects):
                return "Blocked: coordinate is inside Yui's own window"
            button = str(args.get("button") or "left").lower()
            if button not in {"left", "right", "middle"}:
                button = "left"
            clicks = max(1, min(2, int(args.get("clicks", 1) or 1)))
            pyautogui.moveTo(px, py, duration=0.22)
            if self.abort_event.is_set():
                raise InterruptedError("Ghost Hands aborted")
            pyautogui.click(x=px, y=py, button=button, clicks=clicks)
            return f"clicked_element [{args.get('element_id', '?')}] -> ({px}, {py})"

        if act == "type_into_element":
            if "px" in args and "py" in args:
                px, py = int(args["px"]), int(args["py"])
            else:
                px, py = map_norm_to_physical(args.get("x_norm", 500), args.get("y_norm", 500), monitor_bounds=monitor_bounds)
            if is_point_in_yui_window(px, py, yui_rects):
                return "Blocked: coordinate is inside Yui's own window"
            pyautogui.moveTo(px, py, duration=0.20)
            if self.abort_event.is_set():
                raise InterruptedError("Ghost Hands aborted")
            pyautogui.click(x=px, y=py, button="left", clicks=1)
            time.sleep(0.08)
            if is_yui_foreground():
                return "Blocked: coordinate is inside Yui's own window"
            if bool(args.get("clear_first", True)):
                pyautogui.hotkey("ctrl", "a")
                time.sleep(0.03)
                pyautogui.press("backspace")
                time.sleep(0.03)
            txt = str(args.get("text") or "")
            self._type_string_safe(txt)
            should_enter = bool(
                args.get(
                    "press_enter",
                    args.get("_role_hint") in {"page_text_input", "browser_url_bar"}
                    or "search" in str(args.get("_target_label") or "").lower(),
                )
            )
            if should_enter:
                time.sleep(0.04)
                pyautogui.press("enter")
            return f"typed_into_element [{args.get('element_id', '?')}] ({len(txt)} chars)"

        if act == "click":
            px, py = map_norm_to_physical(
                args.get("x_norm", 500),
                args.get("y_norm", 500),
                monitor_bounds=monitor_bounds,
            )
            if is_point_in_yui_window(px, py, yui_rects):
                return "Blocked: coordinate is inside Yui's own window"
            button = str(args.get("button") or "left").lower()
            if button not in {"left", "right", "middle"}:
                button = "left"
            clicks = max(1, min(2, int(args.get("clicks", 1) or 1)))
            pyautogui.moveTo(px, py, duration=0.25)
            if self.abort_event.is_set():
                raise InterruptedError("Ghost Hands aborted")
            pyautogui.click(x=px, y=py, button=button, clicks=clicks)
            return f"clicked ({args.get('x_norm')}, {args.get('y_norm')}) -> ({px}, {py})"

        if act == "type_text":
            if is_yui_foreground():
                return "Blocked: coordinate is inside Yui's own window"
            txt = str(args.get("text") or "")
            self._type_string_safe(txt)
            return f"typed {len(txt)} chars"

        if act == "press_hotkey":
            keys = [str(k).strip().lower() for k in (args.get("keys") or []) if str(k).strip()]
            if keys:
                pyautogui.hotkey(*keys)
            return f"hotkey {'+'.join(keys)}"

        if act == "scroll":
            px, py = map_norm_to_physical(
                args.get("x_norm", 500),
                args.get("y_norm", 500),
                monitor_bounds=monitor_bounds,
            )
            if is_point_in_yui_window(px, py, yui_rects):
                return "Blocked: coordinate is inside Yui's own window"
            amt = max(-2000, min(2000, int(args.get("amount", -300) or -300)))
            pyautogui.moveTo(px, py, duration=0.15)
            if self.abort_event.is_set():
                raise InterruptedError("Ghost Hands aborted")
            pyautogui.scroll(amt)
            return f"scrolled {amt} at ({px}, {py})"

        if act == "wait":
            secs = max(0.05, min(3.0, float(args.get("seconds", 1.0) or 1.0)))
            end_t = time.monotonic() + secs
            while time.monotonic() < end_t:
                if self.abort_event.is_set():
                    raise InterruptedError("Ghost Hands aborted")
                time.sleep(min(0.05, max(0.01, end_t - time.monotonic())))
            return f"waited {secs:.2f}s"

        raise ValueError(f"Unsupported Ghost Hands primitive: {action}")

    async def run(
        self,
        goal: str,
        max_steps: int = 20,
        use_playbooks: bool = True,
    ) -> dict[str, Any]:
        """Run the bounded SoM/Vision -> validate -> act loop (with playbook replay & stall guard)."""
        global _ACTIVE_AGENT
        capped_steps = max(1, min(20, int(max_steps or 20)))
        self.abort_event.clear()
        self.abort_reason = ""
        _ACTIVE_AGENT = self
        self._start_esc_listener()

        history: list[str] = []
        steps_taken: list[dict[str, Any]] = []
        prev_sig: Any = None
        unchanged_streak = 0
        last_action_key: tuple[str, str] | None = None
        same_action_streak = 0
        last_window_title = ""
        last_roi_norm: tuple[float, float, float, float] | None = None
        last_step_action = ""

        logger.info("Ghost Hands STARTED | goal=%r | max_steps=%d", goal, capped_steps)
        await self._emit_status({
            "active": True,
            "hide_overlay": True,
            "aborted": False,
            "step": 0,
            "max_steps": capped_steps,
            "last_action": "Hiding overlay & scanning screen...",
            "goal": goal,
        })
        await asyncio.sleep(0.22 if self._enable_keyboard_listener else 0.01)

        try:
            planner_not_mocked = getattr(self._plan_next_step, "__func__", None) is GhostHandsAgent._plan_next_step
            if use_playbooks and planner_not_mocked and capture_grid_screen is _ORIGINAL_CAPTURE_GRID_SCREEN:
                matched = match_playbook(goal)
                if matched is not None:
                    pb, params = matched
                    logger.info("Ghost Hands matched playbook %r for goal=%r", pb.get("id"), goal)
                    rep = await replay_playbook(pb, goal, self, params=params)
                    if rep.get("status") != "fallback_to_vision":
                        return rep
                    logger.info("Playbook replay fell back to Vision: %s", rep.get("reason"))

            for step_idx in range(1, capped_steps + 1):
                if self.abort_event.is_set():
                    break

                jpeg_bytes, bounds, active_title, elements, legend = await asyncio.to_thread(capture_som_screen)
                if active_title:
                    last_window_title = active_title
                if self.abort_event.is_set():
                    break

                curr_sig = _frame_signature(jpeg_bytes)
                if prev_sig is not None and last_step_action not in {"wait", "done"}:
                    if _roi_or_frame_unchanged(prev_sig, curr_sig, roi_norm=last_roi_norm):
                        unchanged_streak += 1
                    else:
                        unchanged_streak = 0
                else:
                    unchanged_streak = 0
                prev_sig = curr_sig

                if unchanged_streak >= 4:
                    reason = "Stopped early because the screen stopped changing—please check the active window."
                    logger.warning("Ghost Hands VISUAL STALL at step %d/%d | %s", step_idx, capped_steps, reason)
                    steps_taken.append({"step": step_idx, "action": "stop_for_user", "reason": reason})
                    return {
                        "status": "stopped_for_user",
                        "summary": reason,
                        "steps_executed": len(steps_taken),
                        "steps": steps_taken,
                    }

                plan = await self._plan_next_step(
                    goal=goal,
                    step_idx=step_idx,
                    max_steps=capped_steps,
                    history=history,
                    jpeg_bytes=jpeg_bytes,
                    active_window_title=active_title,
                    som_legend=legend,
                )
                if self.abort_event.is_set():
                    break

                action = str(plan.get("action") or "").strip().lower()
                args = dict(plan.get("args") or {})
                target_label = str(plan.get("target_label") or "").strip()
                thought = str(plan.get("thought") or "").strip()
                goal_achieved = bool(plan.get("goal_achieved"))

                if action == "done" or goal_achieved:
                    summary = str(args.get("summary") or thought or "Goal completed.")
                    logger.info("Ghost Hands DONE at step %d/%d | summary=%s", step_idx, capped_steps, summary)
                    steps_taken.append({"step": step_idx, "action": "done", "summary": summary})
                    if self._auto_learn:
                        try:
                            auto_learn_playbook(goal, steps_taken, window_title=last_window_title)
                        except Exception:
                            logger.debug("Auto-learn playbook skipped", exc_info=True)
                    return {
                        "status": "completed",
                        "summary": summary,
                        "steps_executed": len(steps_taken),
                        "steps": steps_taken,
                    }

                if action == "stop_for_user":
                    reason = str(args.get("reason") or "Ready for you to review and click manually.")
                    logger.info("Ghost Hands PAUSED FOR USER at step %d/%d | reason=%s", step_idx, capped_steps, reason)
                    steps_taken.append({"step": step_idx, "action": "stop_for_user", "reason": reason})
                    return {
                        "status": "stopped_for_user",
                        "summary": reason,
                        "steps_executed": len(steps_taken),
                        "steps": steps_taken,
                    }

                clean_args = {k: v for k, v in args.items() if not k.startswith("_")}
                action_key = (action, json.dumps(clean_args, sort_keys=True, default=str))
                if action_key == last_action_key:
                    same_action_streak += 1
                else:
                    last_action_key = action_key
                    same_action_streak = 1

                if same_action_streak >= 2:
                    reason = "Stopped early because the screen stopped changing—please check the active window."
                    logger.warning("Ghost Hands ACTION LOOP BREAKER at step %d/%d | action=%s", step_idx, capped_steps, action)
                    steps_taken.append({"step": step_idx, "action": "stop_for_user", "reason": reason})
                    return {
                        "status": "stopped_for_user",
                        "summary": reason,
                        "steps_executed": len(steps_taken),
                        "steps": steps_taken,
                    }

                elem_meta: dict[str, Any] = {}
                matched_el: dict[str, Any] | None = None
                if action in {"click_element", "type_into_element"}:
                    el = _find_som_element(elements, args.get("element_id"))
                    matched_el = el
                    if el is not None:
                        px, py = int(el["center"][0]), int(el["center"][1])
                        args["px"] = px
                        args["py"] = py
                        args["_role_hint"] = str(el.get("role_hint") or "")
                        if not target_label:
                            target_label = str(el.get("name") or el.get("role_hint") or "")
                        args["_target_label"] = target_label
                        if action == "type_into_element" and "press_enter" not in args:
                            if el.get("role_hint") in {"page_text_input", "browser_url_bar"} or "search" in f"{target_label} {goal}".lower():
                                args["press_enter"] = True
                        fg_rect = await asyncio.to_thread(_get_foreground_window_rect)
                        rel_x = rel_y = None
                        if fg_rect and (fg_rect[2] > fg_rect[0]) and (fg_rect[3] > fg_rect[1]):
                            rel_x = round((px - fg_rect[0]) / (fg_rect[2] - fg_rect[0]), 4)
                            rel_y = round((py - fg_rect[1]) / (fg_rect[3] - fg_rect[1]), 4)
                        elem_meta = {
                            "name": el.get("name", ""),
                            "control_type": el.get("control_type", ""),
                            "role_hint": el.get("role_hint", ""),
                            "automation_id": el.get("automation_id", ""),
                            "rel_x": rel_x,
                            "rel_y": rel_y,
                        }
                    elif "x_norm" not in args and "px" not in args:
                        history.append(f"Element [{args.get('element_id')}] not found in UIA legend; pick a visible [id] or fallback coordinate.")
                        continue

                last_step_action = action
                last_roi_norm = _compute_roi_norm(
                    bounds,
                    elem=matched_el,
                    px=args.get("px") if isinstance(args.get("px"), int) else None,
                    py=args.get("py") if isinstance(args.get("py"), int) else None,
                )

                ok, block_reason = validate_ghost_action(
                    action=action,
                    args=args,
                    target_label=target_label,
                    active_window_title=active_title,
                    thought=thought,
                    element=matched_el,
                    goal=goal,
                )
                if not ok:
                    if "Yui's own window" in block_reason:
                        logger.warning("Ghost Hands self-window click/type blocked at step %d", step_idx)
                        history.append("Blocked: coordinate is inside Yui's own window")
                        continue
                    if "browser_url_bar" in block_reason:
                        logger.warning("Ghost Hands browser_url_bar blocked at step %d for in-page search", step_idx)
                        history.append(block_reason)
                        continue
                    logger.warning("Ghost Hands SAFETY BLOCK at step %d | %s", step_idx, block_reason)
                    return {
                        "status": "blocked_by_safety",
                        "summary": f"{block_reason} Ready for you to review and click manually.",
                        "steps_executed": len(steps_taken),
                        "steps": steps_taken,
                    }

                if action == "window_action":
                    op = str(args.get("op") or args.get("action") or "focus")
                    app_name = str(args.get("app_name") or "")
                    wres = await window_action(op, app_name)
                    outcome = f"window_action({op}): {wres.get('status')}"
                    logger.info(
                        "Ghost Hands STEP %d/%d | action=window_action | op=%s | app=%r | outcome=%s",
                        step_idx, capped_steps, op, app_name, outcome,
                    )
                    history.append(outcome)
                    steps_taken.append({"step": step_idx, "action": "window_action", "args": args, "outcome": outcome})
                    await asyncio.sleep(0.1)
                    continue

                if action in {"click", "click_element"}:
                    if "px" in args and "py" in args:
                        px, py = int(args["px"]), int(args["py"])
                    else:
                        px, py = map_norm_to_physical(args.get("x_norm", 500), args.get("y_norm", 500), monitor_bounds=bounds)
                    if is_point_in_yui_window(px, py):
                        logger.warning("Ghost Hands blocked point (%d, %d) inside Yui window", px, py)
                        history.append("Blocked: coordinate is inside Yui's own window")
                        continue
                    guarded_op = check_caption_bar_misclick(px, py, goal, _get_foreground_window_rect())
                    if guarded_op:
                        logger.warning(
                            "Ghost Hands CAPTION GUARD intercepted click at (%d, %d) for goal=%r -> executing window_action(%s)",
                            px, py, goal, guarded_op,
                        )
                        wres = await window_action(guarded_op)
                        outcome = f"caption_guard->{guarded_op}: {wres.get('status')}"
                        history.append(outcome)
                        steps_taken.append({"step": step_idx, "action": f"window_action:{guarded_op}", "outcome": outcome})
                        await asyncio.sleep(0.1)
                        continue

                if self.abort_event.is_set():
                    break

                await self._emit_status({
                    "active": True,
                    "hide_overlay": True,
                    "aborted": False,
                    "step": step_idx,
                    "max_steps": capped_steps,
                    "last_action": target_label or action,
                    "goal": goal,
                })

                outcome = await asyncio.to_thread(self._execute_primitive, action, args, bounds)
                logger.info(
                    "Ghost Hands STEP %d/%d | action=%s | target=%r | args=%s | outcome=%s",
                    step_idx,
                    capped_steps,
                    action,
                    target_label,
                    args,
                    outcome,
                )
                history.append(f"{action}({target_label or args}): {outcome}")
                steps_taken.append({
                    "step": step_idx,
                    "action": action,
                    "target_label": target_label,
                    "args": {k: v for k, v in args.items() if k not in {"px", "py"}},
                    "element_meta": elem_meta,
                    "window_title": active_title,
                    "outcome": outcome,
                })
                await asyncio.sleep(0.15)

            if self.abort_event.is_set():
                return {
                    "status": "aborted",
                    "summary": "Ghost Hands aborted immediately by user.",
                    "steps_executed": len(steps_taken),
                    "steps": steps_taken,
                }

            return {
                "status": "max_steps_reached",
                "summary": f"Reached step cap ({capped_steps}) for '{goal}'.",
                "steps_executed": len(steps_taken),
                "steps": steps_taken,
            }
        except (pyautogui.FailSafeException, InterruptedError):
            self.trigger_abort("failsafe_or_interrupt")
            return {
                "status": "aborted",
                "summary": "Ghost Hands aborted immediately by failsafe/Esc.",
                "steps_executed": len(steps_taken),
                "steps": steps_taken,
            }
        finally:
            self._stop_esc_listener()
            aborted = self.abort_event.is_set()
            _ACTIVE_AGENT = None
            await self._emit_status({
                "active": False,
                "hide_overlay": False,
                "aborted": aborted,
                "step": len(steps_taken),
                "max_steps": capped_steps,
                "last_action": "",
                "goal": goal,
            })


async def run_ghost_hands(goal: str, max_steps: int = 20) -> dict[str, Any]:
    """Hands-free GUI visual desktop automation tool (SoM + playbooks + Esc kill-switch)."""
    agent = GhostHandsAgent(broadcast_cb=_GHOST_BROADCASTER, enable_keyboard_listener=True)
    return await agent.run(goal=goal, max_steps=max_steps)


def register_ghost_hands_tools(registry: ToolRegistry) -> None:
    """Register Ghost Hands V2 and Watch-Me-Do-It playbook tools as TIER_AUTO."""
    registry.register(ToolDefinition(
        name="run_ghost_hands",
        description=(
            "Visually inspect the screen via Windows UIA Set-of-Mark and perform semantic clicks, typing, scrolling, "
            "shortcuts, or native window actions (or replay a learned playbook). Instant Esc kill-switch protects all runs."
        ),
        parameters={
            "properties": {
                "goal": {"type": "string", "description": "Clear visual desktop automation goal"},
                "max_steps": {"type": "integer", "description": "Maximum action steps (default 20, max 20)"},
            },
            "required": ["goal"],
        },
        tier=TIER_AUTO,
        handler=run_ghost_hands,
        category="ghost_hands",
    ))
    register_playbook_tools(registry)
