"""
Live On-Demand Screen Vision tool (Tier 1 auto-approved).
"""

from __future__ import annotations

import asyncio
import io
import logging
from typing import Any

import mss
from PIL import Image

from config.constants import TIER_AUTO
from config.settings import get_settings
from tools.registry import ToolDefinition, ToolRegistry

logger = logging.getLogger("yui.vision")

_DEEP_VISION_KEYWORDS = (
    "debug", "error", "traceback", "exception", "stack trace", "syntax",
    "code", "function", "compile", "equation", "math", "physics", "mechanics",
    "integral", "derivative", "matrix", "circuit", "diagram", "solve", "calculate",
)


def _is_deep_vision_question(question: str) -> bool:
    low = (question or "").lower()
    return any(kw in low for kw in _DEEP_VISION_KEYWORDS)


def _active_non_yui_window_info() -> tuple[int | None, str]:
    """Return (hwnd, title) of foreground/top non-Yui window."""
    import win32gui

    fg = win32gui.GetForegroundWindow()
    fg_title = (win32gui.GetWindowText(fg) or "").strip() if fg else ""
    if fg and fg_title and "project yui" not in fg_title.lower():
        return fg, fg_title

    found: list[tuple[int, str]] = []

    def _cb(hwnd: int, _extra: Any) -> None:
        if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            return
        t = (win32gui.GetWindowText(hwnd) or "").strip()
        if t and "project yui" not in t.lower() and t not in {"Program Manager", "Default IME"}:
            found.append((hwnd, t))

    win32gui.EnumWindows(_cb, None)
    return found[0] if found else (fg or None, fg_title or "Desktop")


def _capture_screen_bytes(scope: str = "full_screen") -> tuple[bytes, str, str]:
    """Capture full primary monitor or active non-Yui window in memory as compressed JPEG."""
    import win32gui

    hwnd, win_title = _active_non_yui_window_info()
    use_window = (scope or "").strip().lower() == "active_window" and hwnd

    with mss.mss() as sct:
        if use_window and hwnd:
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            mon = sct.monitors[0]
            m_left = int(mon.get("left", 0))
            m_top = int(mon.get("top", 0))
            m_right = m_left + int(mon.get("width", 1920))
            m_bottom = m_top + int(mon.get("height", 1080))
            c_left = max(m_left, left)
            c_top = max(m_top, top)
            c_right = min(m_right, right)
            c_bottom = min(m_bottom, bottom)
            region = {
                "left": c_left,
                "top": c_top,
                "width": max(100, c_right - c_left),
                "height": max(100, c_bottom - c_top),
            }
            raw = sct.grab(region)
        else:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            raw = sct.grab(mon)

    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    if img.width > 1600:
        ratio = 1600 / img.width
        img = img.resize((1600, max(1, int(img.height * ratio))), Image.LANCZOS)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85, optimize=True)
    return buf.getvalue(), "image/jpeg", win_title or "Desktop"


async def analyze_screen(
    question: str = "Describe what is currently on my screen and highlight anything important.",
    scope: str = "full_screen",
) -> dict[str, Any]:
    """Capture screen (or active window) in memory and analyze it via Gemini Vision."""
    from google import genai
    from google.genai import types

    settings = get_settings()
    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured for screen vision.")

    from tools.ghost_hands import hidden_overlay_for_capture

    async with hidden_overlay_for_capture():
        img_bytes, mime_type, win_title = await asyncio.to_thread(_capture_screen_bytes, scope)

    use_deep = _is_deep_vision_question(question)
    primary_model = (settings.gemini_deep_model if use_deep else settings.gemini_lite_model) or "gemini-3.5-flash-lite"
    fallback_model = (settings.gemini_lite_model if use_deep else settings.gemini_deep_model) or "gemini-3.5-flash-lite"

    prompt = (
        f"Active workspace window title: {win_title}\n"
        f"User question: {question}\n\n"
        "Instructions:\n"
        "- IGNORE Yui's own floating orb or Project Yui overlay panel in the bottom-right corner and focus strictly on the user's actual workspace underneath.\n"
        "- Give clear, concise findings answering the user's question with exact text, errors, or values you see.\n"
        "- Do not invent unseen text or dump huge raw code blocks."
    )

    client = genai.Client(api_key=settings.gemini_api_key)
    part = types.Part.from_bytes(data=img_bytes, mime_type=mime_type)

    last_exc: Exception | None = None
    for model_name in dict.fromkeys([primary_model, fallback_model]):
        try:
            resp = await asyncio.to_thread(
                client.models.generate_content,
                model=model_name,
                contents=[part, prompt],
            )
            text = (resp.text or "").strip() if resp else ""
            if text:
                logger.info("analyze_screen(%s) succeeded via %s (window=%r)", scope, model_name, win_title)
                return {
                    "status": "ok",
                    "scope": scope,
                    "active_window": win_title,
                    "model": model_name,
                    "findings": text,
                }
        except Exception as exc:
            last_exc = exc
            logger.warning("analyze_screen failed on %s: %s", model_name, exc)

    raise RuntimeError(f"Screen analysis failed: {last_exc}")


def register_vision_tools(registry: ToolRegistry) -> None:
    """Register live on-demand screen vision tools as Tier 1."""
    registry.register(ToolDefinition(
        name="analyze_screen",
        description="Look at the user's current screen or active window using Gemini Vision (in-memory capture, never saved to disk).",
        parameters={
            "properties": {
                "question": {"type": "string", "description": "What to inspect or answer from the screen"},
                "scope": {"type": "string", "description": "'full_screen' (default) or 'active_window'"},
            },
            "required": [],
        },
        tier=TIER_AUTO,
        handler=analyze_screen,
        category="vision",
    ))
