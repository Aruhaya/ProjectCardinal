"""
Deep Windows OS, Media, Window, Brave Tab, and Clipboard controls (Tier 1 auto-approved).
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import time
from typing import Any

from config.constants import TIER_AUTO
from tools.registry import ToolDefinition, ToolRegistry

logger = logging.getLogger("yui.os_control")

# Windows Virtual-Key constants
_KEYEVENTF_KEYUP = 0x0002
_VK_CONTROL = 0x11
_VK_SHIFT = 0x10
_VK_TAB = 0x09
_VK_T = 0x54
_VK_W = 0x57
_VK_R = 0x52
_VK_K = 0x4B
_VK_VOLUME_MUTE = 0xAD
_VK_MEDIA_NEXT_TRACK = 0xB0
_VK_MEDIA_PREV_TRACK = 0xB1
_VK_MEDIA_STOP = 0xB2
_VK_MEDIA_PLAY_PAUSE = 0xB3

_MEDIA_VK_MAP = {
    "play_pause": _VK_MEDIA_PLAY_PAUSE,
    "play": _VK_MEDIA_PLAY_PAUSE,
    "pause": _VK_MEDIA_PLAY_PAUSE,
    "next": _VK_MEDIA_NEXT_TRACK,
    "previous": _VK_MEDIA_PREV_TRACK,
    "prev": _VK_MEDIA_PREV_TRACK,
    "stop": _VK_MEDIA_STOP,
}

_CLIPBOARD_MAX_CHARS = 2000


def _tap_vk(vk: int) -> None:
    user32 = ctypes.windll.user32
    user32.keybd_event(vk, 0, 0, 0)
    time.sleep(0.03)
    user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)


def _send_chord(vks: list[int]) -> None:
    user32 = ctypes.windll.user32
    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
        time.sleep(0.02)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)
        time.sleep(0.02)


def _get_endpoint_volume():
    """Return Windows IAudioEndpointVolume via pycaw (caller handles CoInitialize)."""
    import comtypes
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

    dev = AudioUtilities.GetSpeakers()
    ev = getattr(dev, "EndpointVolume", None)
    if ev is not None:
        return ev
    return dev.Activate(IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None)


def _set_volume_sync(level: int) -> dict[str, Any]:
    import comtypes

    clamped = max(0, min(100, int(level)))
    comtypes.CoInitialize()
    try:
        ev = _get_endpoint_volume()
        ev.SetMasterVolumeLevelScalar(clamped / 100.0, None)
        return {"volume": clamped, "muted": bool(ev.GetMute())}
    finally:
        comtypes.CoUninitialize()


def _adjust_volume_sync(delta: int) -> dict[str, Any]:
    import comtypes

    comtypes.CoInitialize()
    try:
        ev = _get_endpoint_volume()
        current = round(float(ev.GetMasterVolumeLevelScalar()) * 100)
        target = max(0, min(100, current + int(delta)))
        ev.SetMasterVolumeLevelScalar(target / 100.0, None)
        return {"previous": current, "volume": target, "delta": int(delta)}
    finally:
        comtypes.CoUninitialize()


def _toggle_mute_sync() -> dict[str, Any]:
    import comtypes

    comtypes.CoInitialize()
    try:
        ev = _get_endpoint_volume()
        new_mute = not bool(ev.GetMute())
        ev.SetMute(1 if new_mute else 0, None)
        vol = round(float(ev.GetMasterVolumeLevelScalar()) * 100)
        return {"muted": new_mute, "volume": vol}
    except Exception:
        _tap_vk(_VK_VOLUME_MUTE)
        return {"muted": "toggled", "fallback": "vk_volume_mute"}
    finally:
        comtypes.CoUninitialize()


def _find_window_hwnd(app_name: str = "") -> tuple[int | None, str]:
    import win32gui

    query = (app_name or "").strip().lower()
    if not query:
        fg = win32gui.GetForegroundWindow()
        title = (win32gui.GetWindowText(fg) or "").strip() if fg else ""
        if fg and title and "project yui" not in title.lower():
            return fg, title

    matches: list[tuple[int, str]] = []

    def _cb(hwnd: int, _extra: Any) -> None:
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = (win32gui.GetWindowText(hwnd) or "").strip()
        if not title or "project yui" in title.lower():
            return
        if not query or query in title.lower():
            matches.append((hwnd, title))

    win32gui.EnumWindows(_cb, None)
    return matches[0] if matches else (None, "")


def _find_brave_youtube_window() -> tuple[int | None, str]:
    """Find a visible Brave window playing YouTube (excluding YouTube Music)."""
    import win32gui

    matches: list[tuple[int, str]] = []

    def _cb(hwnd: int, _extra: Any) -> None:
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = (win32gui.GetWindowText(hwnd) or "").strip()
        low = title.lower()
        if not title or "brave" not in low:
            return
        if "youtube music" in low:
            return
        if "- youtube" in low or "youtube -" in low:
            matches.append((hwnd, title))

    win32gui.EnumWindows(_cb, None)
    return matches[0] if matches else (None, "")


def _focus_and_send_youtube_k(hwnd: int, title: str) -> bool:
    """Focus a Brave YouTube window, verify focus, and send YouTube 'k' pause/play."""
    import win32gui

    _manage_window_sync("focus", title)
    time.sleep(0.12)
    fg = win32gui.GetForegroundWindow()
    if fg != hwnd:
        try:
            win32gui.SetForegroundWindow(hwnd)
            time.sleep(0.1)
        except Exception:
            pass
    _tap_vk(_VK_K)
    return True


def _manage_window_sync(action: str, app_name: str = "") -> dict[str, Any]:
    import win32api
    import win32con
    import win32gui

    act = (action or "").strip().lower()
    hwnd, title = _find_window_hwnd(app_name)
    if not hwnd:
        raise RuntimeError(f"No visible window found matching '{app_name or 'foreground'}'.")

    if act == "focus":
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.SetWindowPos(
            hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW,
        )
        win32gui.SetWindowPos(
            hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW,
        )
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
    elif act == "minimize":
        win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
    elif act == "maximize":
        win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
    elif act in {"snap_left", "snap_right"}:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        mon = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
        wx, wy, wr, wb = win32api.GetMonitorInfo(mon)["Work"]
        half_w = (wr - wx) // 2
        h = wb - wy
        x = wx if act == "snap_left" else wx + half_w
        win32gui.SetWindowPos(hwnd, 0, x, wy, half_w, h, win32con.SWP_NOZORDER | win32con.SWP_SHOWWINDOW)
    else:
        raise ValueError(f"Unsupported manage_window action '{action}'.")

    return {"status": "ok", "action": act, "window_title": title}


def _browser_tab_sync(action: str) -> dict[str, Any]:
    act = (action or "").strip().lower()
    chord_map = {
        "new_tab": [_VK_CONTROL, _VK_T],
        "close_tab": [_VK_CONTROL, _VK_W],
        "reopen_tab": [_VK_CONTROL, _VK_SHIFT, _VK_T],
        "next_tab": [_VK_CONTROL, _VK_TAB],
        "prev_tab": [_VK_CONTROL, _VK_SHIFT, _VK_TAB],
        "refresh": [_VK_CONTROL, _VK_R],
    }
    if act not in chord_map:
        raise ValueError(f"Unsupported browser_tab action '{action}'.")

    win_res = _manage_window_sync("focus", "Brave")
    time.sleep(0.15)
    _send_chord(chord_map[act])
    return {"status": "ok", "action": act, "browser": win_res.get("window_title", "Brave")}


def _read_clipboard_sync() -> dict[str, Any]:
    import win32clipboard
    import win32con

    win32clipboard.OpenClipboard()
    try:
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            text = str(win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT) or "")
        else:
            text = ""
    finally:
        win32clipboard.CloseClipboard()

    truncated = len(text) > _CLIPBOARD_MAX_CHARS
    return {
        "text": text[:_CLIPBOARD_MAX_CHARS],
        "length": len(text),
        "truncated": truncated,
    }


def _write_clipboard_sync(text: str) -> dict[str, Any]:
    import win32clipboard
    import win32con

    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()
    return {"status": "ok", "length": len(text)}


# ── Async Tool Handlers ─────────────────────────────────────────────

async def set_volume(level: int) -> dict[str, Any]:
    """Set Windows master volume (0-100)."""
    return await asyncio.to_thread(_set_volume_sync, level)


async def adjust_volume(delta: int) -> dict[str, Any]:
    """Adjust Windows master volume up or down by delta (-100 to +100)."""
    return await asyncio.to_thread(_adjust_volume_sync, delta)


async def toggle_mute() -> dict[str, Any]:
    """Mute or unmute Windows system audio."""
    return await asyncio.to_thread(_toggle_mute_sync)


async def media_control(action: str, target: str = "auto") -> dict[str, Any]:
    """Control playback: Brave YouTube video ('k' key) or global media keys."""
    act = (action or "").strip().lower()
    if act not in _MEDIA_VK_MAP:
        raise ValueError(f"Unsupported media_control action '{action}'.")

    tgt = (target or "auto").strip().lower()
    wants_video = tgt in {"youtube", "video"}

    if act in {"play_pause", "play", "pause"} and (wants_video or tgt == "auto"):
        yt_hwnd, yt_title = await asyncio.to_thread(_find_brave_youtube_window)
        if yt_hwnd:
            focused = await asyncio.to_thread(_focus_and_send_youtube_k, yt_hwnd, yt_title)
            if focused:
                return {
                    "status": "ok",
                    "action": act,
                    "method": "brave_youtube_k",
                    "target": yt_title,
                }
        if wants_video:
            return {
                "status": "not_found",
                "action": act,
                "method": "none",
                "target": tgt,
                "error": "No open YouTube video window found in Brave.",
            }

    await asyncio.to_thread(_tap_vk, _MEDIA_VK_MAP[act])
    return {
        "status": "ok",
        "action": act,
        "method": "media_key",
        "target": "system_media",
    }


async def manage_window(action: str, app_name: str = "") -> dict[str, Any]:
    """Manage desktop windows: 'focus', 'minimize', 'maximize', 'snap_left', 'snap_right'."""
    return await asyncio.to_thread(_manage_window_sync, action, app_name)


async def browser_tab(action: str) -> dict[str, Any]:
    """Control Brave tabs: 'new_tab', 'close_tab', 'reopen_tab', 'next_tab', 'prev_tab', 'refresh'."""
    return await asyncio.to_thread(_browser_tab_sync, action)


async def read_clipboard() -> dict[str, Any]:
    """Read current text on Windows clipboard (capped cleanly to avoid context overflow)."""
    return await asyncio.to_thread(_read_clipboard_sync)


async def write_clipboard(text: str) -> dict[str, Any]:
    """Write text to the Windows clipboard."""
    return await asyncio.to_thread(_write_clipboard_sync, text)


def register_os_control_tools(registry: ToolRegistry) -> None:
    """Register deep Windows OS, media, window, Brave tab, and clipboard tools as Tier 1."""
    registry.register(ToolDefinition(
        name="set_volume",
        description="Set Windows master audio volume (0 to 100).",
        parameters={
            "properties": {"level": {"type": "integer", "description": "Volume percentage (0-100)"}},
            "required": ["level"],
        },
        tier=TIER_AUTO,
        handler=set_volume,
        category="os_control",
    ))

    registry.register(ToolDefinition(
        name="adjust_volume",
        description="Increase or decrease Windows master volume by delta (e.g. +15 or -20).",
        parameters={
            "properties": {"delta": {"type": "integer", "description": "Volume delta (-100 to +100)"}},
            "required": ["delta"],
        },
        tier=TIER_AUTO,
        handler=adjust_volume,
        category="os_control",
    ))

    registry.register(ToolDefinition(
        name="toggle_mute",
        description="Mute or unmute Windows system audio.",
        parameters={"properties": {}, "required": []},
        tier=TIER_AUTO,
        handler=toggle_mute,
        category="os_control",
    ))

    registry.register(ToolDefinition(
        name="media_control",
        description="Control playback: Brave YouTube videos ('k' key) or Spotify/YT Music/system media (play_pause, next, previous, stop).",
        parameters={
            "properties": {
                "action": {"type": "string", "description": "play_pause, next, previous, or stop"},
                "target": {"type": "string", "description": "'auto' (default), 'youtube', 'video', or 'music'"},
            },
            "required": ["action"],
        },
        tier=TIER_AUTO,
        handler=media_control,
        category="os_control",
    ))

    registry.register(ToolDefinition(
        name="manage_window",
        description="Manage app windows: focus, minimize, maximize, snap_left, snap_right.",
        parameters={
            "properties": {
                "action": {"type": "string", "description": "focus, minimize, maximize, snap_left, or snap_right"},
                "app_name": {"type": "string", "description": "Optional app/window title substring"},
            },
            "required": ["action"],
        },
        tier=TIER_AUTO,
        handler=manage_window,
        category="os_control",
    ))

    registry.register(ToolDefinition(
        name="browser_tab",
        description="Control Brave browser tabs: new_tab, close_tab, reopen_tab, next_tab, prev_tab, refresh.",
        parameters={
            "properties": {"action": {"type": "string", "description": "new_tab, close_tab, reopen_tab, next_tab, prev_tab, or refresh"}},
            "required": ["action"],
        },
        tier=TIER_AUTO,
        handler=browser_tab,
        category="browser",
    ))

    registry.register(ToolDefinition(
        name="read_clipboard",
        description="Read text currently stored on the Windows clipboard.",
        parameters={"properties": {}, "required": []},
        tier=TIER_AUTO,
        handler=read_clipboard,
        category="os_control",
    ))

    registry.register(ToolDefinition(
        name="write_clipboard",
        description="Copy text to the Windows clipboard.",
        parameters={
            "properties": {"text": {"type": "string", "description": "Text to copy to clipboard"}},
            "required": ["text"],
        },
        tier=TIER_AUTO,
        handler=write_clipboard,
        category="os_control",
    ))
