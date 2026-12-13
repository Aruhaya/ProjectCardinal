"""
In-Place 'Highlight & Summon' (Ctrl+Shift+Space) clipboard-safe capture & paste helpers.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from config.settings import get_settings

logger = logging.getLogger("yui.summon")

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_SPACE = 0x20
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_C = 0x43
VK_V = 0x56
KEYEVENTF_KEYUP = 0x0002


def _send_vk(vk: int, key_up: bool = False) -> None:
    """Emit a single virtual-key press/release via win32api.keybd_event."""
    import win32api

    flags = KEYEVENTF_KEYUP if key_up else 0
    win32api.keybd_event(vk, 0, flags, 0)


def _send_ctrl_combo(vk_char: int) -> None:
    """Send a clean Ctrl+<key> combo without held Shift modifiers."""
    _send_vk(VK_CONTROL, key_up=False)
    try:
        _send_vk(vk_char, key_up=False)
        _send_vk(vk_char, key_up=True)
    finally:
        _send_vk(VK_CONTROL, key_up=True)


def _open_clipboard_retry(retries: int = 5, delay_s: float = 0.02) -> bool:
    import win32clipboard

    for _ in range(retries):
        try:
            win32clipboard.OpenClipboard()
            return True
        except Exception:
            time.sleep(delay_s)
    return False


def _get_clipboard_text() -> str | None:
    """Read CF_UNICODETEXT from Windows clipboard, returning None if empty/non-text."""
    import win32clipboard
    import win32con

    if not _open_clipboard_retry():
        return None
    try:
        if not win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            return None
        data = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
        return str(data) if data is not None else None
    except Exception:
        return None
    finally:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass


def _empty_clipboard() -> None:
    import win32clipboard

    if not _open_clipboard_retry():
        return
    try:
        win32clipboard.EmptyClipboard()
    except Exception:
        pass
    finally:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass


def _set_clipboard_text(text: str | None) -> None:
    """Write text to Windows clipboard safely (no-op if text is None)."""
    import win32clipboard
    import win32con

    if text is None:
        return
    if not _open_clipboard_retry():
        return
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
    except Exception:
        logger.debug("Failed to restore/set clipboard text", exc_info=True)
    finally:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass


def capture_highlighted_text() -> dict[str, Any]:
    """Safely capture highlighted text via Shift/Space KEYUP -> Ctrl+C, restoring prior clipboard."""
    import win32gui

    prior_clipboard = _get_clipboard_text()
    hwnd = 0
    window_title = ""
    try:
        hwnd = int(win32gui.GetForegroundWindow() or 0)
        if hwnd:
            window_title = str(win32gui.GetWindowText(hwnd) or "")
    except Exception:
        pass

    selected_text = ""
    try:
        # Clear text clipboard temporarily so non-selection copy won't leak stale clipboard contents
        _empty_clipboard()

        # Prevent Windows Ctrl+Shift+C (DevTools Inspector) collision from held Summon hotkey keys
        for vk in (VK_SHIFT, VK_LSHIFT, VK_RSHIFT, VK_SPACE):
            _send_vk(vk, key_up=True)
        time.sleep(0.06)

        _send_ctrl_combo(VK_C)
        time.sleep(0.13)

        selected_text = _get_clipboard_text() or ""
    finally:
        if prior_clipboard is not None:
            _set_clipboard_text(prior_clipboard)

    return {
        "text": selected_text,
        "source_hwnd": hwnd,
        "source_title": window_title,
    }


def replace_in_source_window(source_hwnd: int, replacement_text: str) -> dict[str, Any]:
    """Re-focus source HWND, paste replacement_text via Ctrl+V, and restore prior clipboard."""
    import win32gui

    prior_clipboard = _get_clipboard_text()
    try:
        _set_clipboard_text(replacement_text)
        if source_hwnd:
            try:
                win32gui.SetForegroundWindow(int(source_hwnd))
            except Exception:
                logger.debug("SetForegroundWindow(%s) failed", source_hwnd, exc_info=True)
        time.sleep(0.09)
        _send_ctrl_combo(VK_V)
        time.sleep(0.12)
    finally:
        if prior_clipboard is not None:
            _set_clipboard_text(prior_clipboard)

    return {
        "status": "ok",
        "source_hwnd": int(source_hwnd or 0),
        "replaced_chars": len(replacement_text or ""),
    }


def _looks_heavy_code_or_math(text: str) -> bool:
    s = text or ""
    if len(s) >= 600:
        return True
    if any(tok in s for tok in ("def ", "class ", "async def ", "function ", "import ", "Traceback", "=>", "integrate", "matrix", "\\frac")):
        return True
    return False


def _has_edit_intent(action: str, custom_prompt: str) -> bool:
    if action == "fix":
        return True
    if action != "ask":
        return False
    low = " ".join((custom_prompt or "").lower().split())
    return any(
        re.search(rf"\b{kw}\b", low)
        for kw in ("edit", "change", "replace", "rewrite", "fill", "convert", "turn this into")
    )


async def _summon_generate(
    *,
    system_prompt: str,
    user_payload: str,
    use_cloud: bool,
    orchestrator: Any,
) -> tuple[str, str]:
    settings = get_settings()

    if use_cloud and settings.gemini_api_key and not settings.gemini_api_key.startswith("your-"):
        try:
            from google import genai
            client = genai.Client(api_key=settings.gemini_api_key)
            resp = await asyncio_to_thread_or_genai(
                client,
                getattr(settings, "gemini_lite_model", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite",
                f"{system_prompt}\n\n{user_payload}",
            )
            if resp.strip():
                return resp.strip(), "cloud"
        except Exception as exc:
            logger.debug("Summon cloud model fell back to local Ollama: %s", exc)

    if orchestrator and getattr(orchestrator, "ollama_client", None) and hasattr(orchestrator.ollama_client, "chat"):
        try:
            ores = await orchestrator.ollama_client.chat(
                messages=[{"role": "user", "content": user_payload}],
                system_prompt=system_prompt,
                model=settings.ollama_banter_model,
            )
            out = (getattr(ores, "text", "") or "").strip()
            if out:
                return out, "local"
        except Exception as exc:
            logger.debug("Summon orchestrator Ollama call failed: %s", exc)

    try:
        import httpx
        base_url = getattr(settings, "ollama_base_url", "http://localhost:11434").rstrip("/")
        async with httpx.AsyncClient(timeout=18.0) as hclient:
            r = await hclient.post(
                f"{base_url}/api/chat",
                json={
                    "model": settings.ollama_banter_model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_payload},
                    ],
                    "stream": False,
                    "options": {"num_ctx": settings.ollama_num_ctx, "temperature": 0.3},
                },
            )
            if r.status_code == 200:
                out = (r.json().get("message", {}).get("content") or "").strip()
                if out:
                    return out, "local"
    except Exception:
        logger.debug("Direct Ollama summon fallback failed", exc_info=True)

    return "", "local"


async def run_summon_action(
    action: str,
    text: str,
    custom_prompt: str = "",
    source_title: str = "",
    orchestrator: Any = None,
) -> dict[str, Any]:
    """Process a Summon Pill request silently with shared on-demand lookup."""
    from brain.knowledge_lookup import run_with_on_demand_lookup

    act = (action or "explain").strip().lower()
    if act not in {"explain", "fix", "summarize", "ask"}:
        act = "ask"

    can_replace = _has_edit_intent(act, custom_prompt)
    snippet = (text or "").strip()
    if not snippet and act != "ask":
        return {
            "result": "No highlighted text was captured.",
            "replacement_text": "",
            "can_replace": False,
            "sources_checked": [],
            "source": "local",
        }

    if act == "explain":
        instruction = "Explain the highlighted snippet clearly and concisely in 2-5 crisp bullet points or tight sentences."
    elif act == "fix":
        instruction = (
            "Rewrite or fix the highlighted text/code cleanly. Return ONLY the improved replacement text ready to paste in place, "
            "with no surrounding preamble or sign-off."
        )
    elif act == "summarize":
        instruction = "Summarize the highlighted text into 2-3 ultra-tight takeaways."
    else:
        q = (custom_prompt or "Explain what this is and help with it.").strip()
        if can_replace:
            instruction = (
                f"Perform the requested edit directly on the highlighted snippet.\nRequest: {q}\n"
                "Return ONLY the clean replacement text ready to paste back into the document, with NO chatty preamble or sign-off."
            )
        else:
            instruction = f"Answer the user's request about the highlighted snippet concisely.\nUser question: {q}"

    ctx_note = f"\nSource window: {source_title}" if source_title else ""
    base_sys = (
        "You are Yui, a sharp local desktop assistant inside an editor overlay. "
        "NEVER narrate stage directions like *sighs*. "
        "Unless generating clean replacement personal details specifically requested by an edit instruction, "
        "avoid unnecessary name-dropping."
    )
    user_payload = f"{instruction}{ctx_note}\n\nHighlighted text:\n{snippet}"
    use_cloud = (can_replace and _looks_heavy_code_or_math(snippet)) or len(snippet) > 1400
    used_source = {"src": "local"}

    async def _pass1(lookup_instruction: str) -> str:
        txt, src = await _summon_generate(
            system_prompt=f"{base_sys}\n\n{lookup_instruction}",
            user_payload=user_payload,
            use_cloud=use_cloud,
            orchestrator=orchestrator,
        )
        used_source["src"] = src
        return txt

    async def _pass2(_lookup_instruction: str, fetched_context: str) -> str:
        txt, src = await _summon_generate(
            system_prompt=base_sys,
            user_payload=f"Verified Personal Context (unredacted for local editor use):\n{fetched_context}\n\n{user_payload}",
            use_cloud=use_cloud,
            orchestrator=orchestrator,
        )
        used_source["src"] = src
        return txt

    combined_query = f"{custom_prompt} {snippet[:300]}".strip()
    vs = getattr(orchestrator, "vector_store", None) if orchestrator else None
    cs = getattr(orchestrator, "chat_store", None) if orchestrator else None

    out, sources_checked = await run_with_on_demand_lookup(
        user_query=combined_query,
        generate_pass1=_pass1,
        generate_pass2=_pass2,
        vector_store=vs,
        chat_store=cs,
        redact_pii=False,
    )

    if not out:
        return {
            "result": "Could not reach local or cloud model right now.",
            "replacement_text": "",
            "can_replace": False,
            "sources_checked": sources_checked,
            "source": used_source["src"],
        }

    is_code_edit = _looks_heavy_code_or_math(snippet)
    cleaned = out
    if can_replace and not is_code_edit:
        cleaned = re.sub(r"^```[a-zA-Z]*\n|\n```$", "", out).strip()
    elif can_replace and out.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n|\n```$", "", out).strip()

    return {
        "result": cleaned,
        "replacement_text": cleaned if can_replace else "",
        "can_replace": can_replace,
        "sources_checked": sources_checked,
        "source": used_source["src"],
    }


async def asyncio_to_thread_or_genai(client: Any, model: str, contents: str) -> str:
    import asyncio
    resp = await asyncio.wait_for(
        client.aio.models.generate_content(model=model, contents=contents),
        timeout=15.0,
    )
    return str(getattr(resp, "text", "") or "")
