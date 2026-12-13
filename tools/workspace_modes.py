"""
One-Command Workspace Modes, Focus Guard & Plain-English Routine Studio Compiler (Tier 1).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Callable, Optional

from config.constants import TIER_AUTO
from config.settings import get_settings
from tools.registry import ToolDefinition, ToolRegistry

logger = logging.getLogger("yui.workspace")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODES_PATH = PROJECT_ROOT / "data" / "workspace_modes.json"

DEFAULT_DISTRACTION_KEYWORDS = [
    "youtube", "valorant", "steam", "twitch", "instagram",
    "reddit", "netflix", "discord", "epic games",
]
DEFAULT_EDU_WHITELIST = [
    "mechanics", "lecture", "tutorial", "nptel", "mit", "physics", "math",
]

ALLOWED_STEP_TOOLS = {
    "open_application",
    "open_url",
    "search_brave",
    "set_volume",
    "media_control",
    "manage_window",
    "control_focus_guard",
    "get_planner_deadlines",
    "read_diary",
    "speak_note",
}

_URL_SHORTCUTS: dict[str, tuple[str, str]] = {
    "github": ("https://github.com", "GitHub"),
    "student planner": ("https://project-yui.vercel.app", "Student Planner"),
    "planner": ("https://project-yui.vercel.app", "Student Planner"),
    "youtube": ("https://www.youtube.com", "YouTube"),
    "youtube music": ("https://music.youtube.com", "YouTube Music"),
    "gmail": ("https://mail.google.com", "Gmail"),
    "google": ("https://www.google.com", "Google"),
    "chatgpt": ("https://chatgpt.com", "ChatGPT"),
    "claude": ("https://claude.ai", "Claude"),
    "notion": ("https://www.notion.so", "Notion"),
    "leetcode": ("https://leetcode.com", "LeetCode"),
    "canvas": ("https://canvas.instructure.com", "Canvas"),
}


def _slugify_id(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (text or "").strip().lower()).strip("_")
    return slug or f"routine_{int(time.time())}"


def format_step_label(tool: str, args: dict[str, Any]) -> str:
    """Create a concise human-friendly badge label for a compiled step."""
    if tool == "open_application":
        app = str(args.get("app_name") or "App").strip()
        return f"Open App: {app.title() if app.islower() and len(app) > 2 else app}"
    if tool == "open_url":
        url = str(args.get("url") or "").strip()
        low = url.lower()
        for name, (known_url, pretty) in _URL_SHORTCUTS.items():
            if known_url in low or name in low:
                return f"Open URL: {pretty}"
        host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0] or url
        return f"Open URL: {host}"
    if tool == "search_brave":
        return f"Search Brave: {str(args.get('query') or '').strip()}"
    if tool == "set_volume":
        return f"Volume: {int(args.get('level', 50))}%"
    if tool == "media_control":
        return f"Media: {str(args.get('action') or 'play_pause').replace('_', ' ').title()}"
    if tool == "manage_window":
        act = str(args.get("action") or "focus").title()
        app = str(args.get("app_name") or "").strip()
        return f"Window {act}: {app}" if app else f"Window: {act}"
    if tool == "control_focus_guard":
        act = str(args.get("action") or "start").lower()
        if act in {"start", "on", "enable"}:
            dur = int(args.get("duration_minutes", 60) or 60)
            return f"Focus Guard: ON ({dur}m)"
        if act == "pause":
            return "Focus Guard: PAUSE"
        return "Focus Guard: OFF"
    if tool == "get_planner_deadlines":
        return "Check Nearest Deadline"
    if tool == "read_diary":
        return "Read Diary"
    if tool == "speak_note":
        note = str(args.get("text") or "").strip()
        return f"Say: {note[:40]}" if len(note) > 40 else f"Say: {note}"
    return tool


def validate_and_normalize_steps(raw_steps: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Validate compiled or submitted steps against ALLOWED_STEP_TOOLS."""
    cleaned: list[dict[str, Any]] = []
    if not isinstance(raw_steps, list):
        return cleaned

    for item in raw_steps:
        if not isinstance(item, dict):
            continue
        raw_tool = str(item.get("tool") or "").strip().lower()
        if raw_tool == "launch_app":
            raw_tool = "open_application"
        if raw_tool not in ALLOWED_STEP_TOOLS:
            continue

        args = dict(item.get("args") or {})
        norm_args: dict[str, Any] = {}

        if raw_tool == "open_application":
            app = str(args.get("app_name") or args.get("app") or "").strip()
            if not app:
                continue
            norm_args = {"app_name": app}
        elif raw_tool == "open_url":
            url = str(args.get("url") or "").strip()
            if not url:
                continue
            if not re.match(r"^https?://", url, re.I):
                low = url.lower()
                url = _URL_SHORTCUTS[low][0] if low in _URL_SHORTCUTS else f"https://{url}"
            norm_args = {"url": url}
        elif raw_tool == "search_brave":
            query = str(args.get("query") or "").strip()
            if not query:
                continue
            norm_args = {"query": query}
        elif raw_tool == "set_volume":
            try:
                lvl = max(0, min(100, int(args.get("level", 50))))
            except (TypeError, ValueError):
                lvl = 50
            norm_args = {"level": lvl}
        elif raw_tool == "media_control":
            act = str(args.get("action") or "play_pause").strip().lower()
            norm_args = {"action": act}
        elif raw_tool == "manage_window":
            act = str(args.get("action") or "focus").strip().lower()
            app = str(args.get("app_name") or "").strip()
            norm_args = {"action": act, "app_name": app}
        elif raw_tool == "control_focus_guard":
            act = str(args.get("action") or "start").strip().lower()
            dur = int(args.get("duration_minutes", 60) or 60)
            blocked = [str(k).strip().lower() for k in (args.get("blocked_keywords") or []) if str(k).strip()]
            allowed = [str(k).strip().lower() for k in (args.get("allowed_keywords") or []) if str(k).strip()]
            norm_args = {"action": act}
            if act in {"start", "on", "enable"}:
                norm_args["duration_minutes"] = max(1, dur)
                if blocked:
                    norm_args["blocked_keywords"] = blocked
                if allowed:
                    norm_args["allowed_keywords"] = allowed
        elif raw_tool in {"get_planner_deadlines", "read_diary"}:
            norm_args = {}
        elif raw_tool == "speak_note":
            txt = str(args.get("text") or "").strip()
            if not txt:
                continue
            norm_args = {"text": txt}

        label = str(item.get("label") or "").strip() or format_step_label(raw_tool, norm_args)
        cleaned.append({"tool": raw_tool, "args": norm_args, "label": label})
    return cleaned


def _steps_from_legacy_cfg(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Synthesize ordered steps from legacy urls/apps/volume/read_deadline/focus_guard fields."""
    steps: list[dict[str, Any]] = []
    for url in cfg.get("urls", []) or []:
        steps.append({"tool": "open_url", "args": {"url": str(url)}})
    for app in cfg.get("apps", []) or []:
        steps.append({"tool": "open_application", "args": {"app_name": str(app)}})
    if cfg.get("volume") is not None:
        steps.append({"tool": "set_volume", "args": {"level": int(cfg["volume"])}})
    if cfg.get("read_deadline"):
        steps.append({"tool": "get_planner_deadlines", "args": {}})
    fg_raw = cfg.get("focus_guard")
    fg_enabled = fg_raw.get("enabled", False) if isinstance(fg_raw, dict) else bool(fg_raw)
    if fg_enabled:
        dur = (
            int(fg_raw.get("duration_minutes", 60) or 60)
            if isinstance(fg_raw, dict)
            else int(cfg.get("duration_minutes", 60) or 60)
        )
        blocked = (
            fg_raw.get("blocked_keywords") if isinstance(fg_raw, dict) else cfg.get("distraction_keywords")
        ) or list(DEFAULT_DISTRACTION_KEYWORDS)
        allowed = (
            fg_raw.get("allowed_keywords") if isinstance(fg_raw, dict) else cfg.get("educational_whitelist")
        ) or list(DEFAULT_EDU_WHITELIST)
        steps.append({
            "tool": "control_focus_guard",
            "args": {
                "action": "start",
                "duration_minutes": dur,
                "blocked_keywords": blocked,
                "allowed_keywords": allowed,
            },
        })
    return validate_and_normalize_steps(steps)


def normalize_mode_config(mode_id: str, raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a mode/routine entry so both legacy and Cycle 11.5 schemas work identically."""
    cfg = dict(raw or {})
    mid = str(cfg.get("id") or mode_id).strip().lower().replace(" ", "_")
    title = str(cfg.get("title") or mid.replace("_", " ").title()).strip()

    raw_triggers = cfg.get("triggers") or cfg.get("aliases") or [title.lower()]
    if isinstance(raw_triggers, str):
        raw_triggers = [t.strip() for t in raw_triggers.split(",") if t.strip()]
    triggers: list[str] = []
    seen_tr: set[str] = set()
    for t in [*raw_triggers, *(cfg.get("aliases") or [])]:
        s = str(t).strip().lower()
        if s and s not in seen_tr:
            seen_tr.add(s)
            triggers.append(s)

    fg_raw = cfg.get("focus_guard")
    if isinstance(fg_raw, dict):
        fg_obj = {
            "enabled": bool(fg_raw.get("enabled", False)),
            "duration_minutes": int(fg_raw.get("duration_minutes", 60) or 60),
            "blocked_keywords": list(fg_raw.get("blocked_keywords") or DEFAULT_DISTRACTION_KEYWORDS),
            "allowed_keywords": list(fg_raw.get("allowed_keywords") or DEFAULT_EDU_WHITELIST),
        }
    else:
        fg_obj = {
            "enabled": bool(fg_raw),
            "duration_minutes": int(cfg.get("duration_minutes", 60) or 60),
            "blocked_keywords": list(cfg.get("distraction_keywords") or DEFAULT_DISTRACTION_KEYWORDS),
            "allowed_keywords": list(cfg.get("educational_whitelist") or DEFAULT_EDU_WHITELIST),
        }

    steps = (
        validate_and_normalize_steps(cfg["steps"])
        if isinstance(cfg.get("steps"), list)
        else _steps_from_legacy_cfg(cfg)
    )

    return {
        "id": mid,
        "title": title,
        "triggers": triggers or [title.lower()],
        "aliases": triggers or [title.lower()],
        "description": str(cfg.get("description") or "").strip(),
        "include_in_checkin": bool(cfg.get("include_in_checkin", False)),
        "focus_guard": fg_obj,
        "steps": steps,
    }


DEFAULT_WORKSPACE_MODES: dict[str, dict[str, Any]] = {
    "mechanics_study": normalize_mode_config("mechanics_study", {
        "id": "mechanics_study",
        "title": "Study / Mechanics",
        "triggers": ["study", "mechanics", "mechanics mode", "study mode", "exam mode", "mechanics study"],
        "description": "Opens Student Planner, sets volume to 35%, checks nearest deadline, and arms Focus Guard for 60 minutes.",
        "include_in_checkin": True,
        "focus_guard": {
            "enabled": True,
            "duration_minutes": 60,
            "blocked_keywords": list(DEFAULT_DISTRACTION_KEYWORDS),
            "allowed_keywords": list(DEFAULT_EDU_WHITELIST),
        },
        "steps": [
            {"tool": "open_url", "args": {"url": "https://project-yui.vercel.app"}, "label": "Open URL: Student Planner"},
            {"tool": "set_volume", "args": {"level": 35}, "label": "Volume: 35%"},
            {"tool": "get_planner_deadlines", "args": {}, "label": "Check Nearest Deadline"},
            {
                "tool": "control_focus_guard",
                "args": {
                    "action": "start",
                    "duration_minutes": 60,
                    "blocked_keywords": list(DEFAULT_DISTRACTION_KEYWORDS),
                    "allowed_keywords": list(DEFAULT_EDU_WHITELIST),
                },
                "label": "Focus Guard: ON (60m)",
            },
        ],
    }),
    "gaming": normalize_mode_config("gaming", {
        "id": "gaming",
        "title": "Gaming",
        "triggers": ["game", "gaming", "gaming mode", "play games"],
        "description": "Launches Steam, boosts volume to 70%, and disables Focus Guard.",
        "include_in_checkin": True,
        "focus_guard": {
            "enabled": False,
            "duration_minutes": 0,
            "blocked_keywords": list(DEFAULT_DISTRACTION_KEYWORDS),
            "allowed_keywords": list(DEFAULT_EDU_WHITELIST),
        },
        "steps": [
            {"tool": "open_application", "args": {"app_name": "steam"}, "label": "Open App: Steam"},
            {"tool": "set_volume", "args": {"level": 70}, "label": "Volume: 70%"},
            {"tool": "control_focus_guard", "args": {"action": "stop"}, "label": "Focus Guard: OFF"},
        ],
    }),
    "game_jam": normalize_mode_config("game_jam", {
        "id": "game_jam",
        "title": "Code / Game Jam",
        "triggers": ["code", "coding", "game jam", "game jam mode", "dev mode", "coding mode"],
        "description": "Opens GitHub, launches VS Code and Antigravity, sets volume to 55%, and turns off Focus Guard.",
        "include_in_checkin": True,
        "focus_guard": {
            "enabled": False,
            "duration_minutes": 0,
            "blocked_keywords": list(DEFAULT_DISTRACTION_KEYWORDS),
            "allowed_keywords": list(DEFAULT_EDU_WHITELIST),
        },
        "steps": [
            {"tool": "open_url", "args": {"url": "https://github.com"}, "label": "Open URL: GitHub"},
            {"tool": "open_application", "args": {"app_name": "vscode"}, "label": "Open App: VS Code"},
            {"tool": "open_application", "args": {"app_name": "antigravity"}, "label": "Open App: Antigravity"},
            {"tool": "set_volume", "args": {"level": 55}, "label": "Volume: 55%"},
            {"tool": "control_focus_guard", "args": {"action": "stop"}, "label": "Focus Guard: OFF"},
        ],
    }),
    "chill": normalize_mode_config("chill", {
        "id": "chill",
        "title": "Chill",
        "triggers": ["chill", "chill mode", "relax mode", "break mode"],
        "description": "Opens YouTube and Spotify at 65% volume with Focus Guard off.",
        "include_in_checkin": False,
        "focus_guard": {
            "enabled": False,
            "duration_minutes": 0,
            "blocked_keywords": list(DEFAULT_DISTRACTION_KEYWORDS),
            "allowed_keywords": list(DEFAULT_EDU_WHITELIST),
        },
        "steps": [
            {"tool": "open_url", "args": {"url": "https://www.youtube.com"}, "label": "Open URL: YouTube"},
            {"tool": "open_application", "args": {"app_name": "spotify"}, "label": "Open App: Spotify"},
            {"tool": "set_volume", "args": {"level": 65}, "label": "Volume: 65%"},
            {"tool": "control_focus_guard", "args": {"action": "stop"}, "label": "Focus Guard: OFF"},
        ],
    }),
}


_RELOAD_HOOK: Optional[Callable[[], None]] = None


def set_routine_reload_hook(cb: Callable[[], None]) -> None:
    global _RELOAD_HOOK
    _RELOAD_HOOK = cb


def notify_routine_reload() -> None:
    if _RELOAD_HOOK is not None:
        try:
            _RELOAD_HOOK()
        except Exception:
            logger.debug("Routine reload hook failed", exc_info=True)


def load_workspace_modes(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load and normalize workspace mode presets, initializing defaults if missing."""
    target = path or MODES_PATH
    if not target.exists():
        save_workspace_modes(DEFAULT_WORKSPACE_MODES, path=target)
        return json.loads(json.dumps(DEFAULT_WORKSPACE_MODES))
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data:
            return {k: normalize_mode_config(k, v) for k, v in data.items() if isinstance(v, dict)}
    except Exception:
        logger.warning("Failed to parse %s; falling back to defaults", target, exc_info=True)
    return json.loads(json.dumps(DEFAULT_WORKSPACE_MODES))


def save_workspace_modes(modes: dict[str, dict[str, Any]], path: Path | None = None) -> dict[str, dict[str, Any]]:
    target = path or MODES_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    normalized = {k: normalize_mode_config(k, v) for k, v in modes.items()}
    target.write_text(json.dumps(normalized, indent=2) + "\n", encoding="utf-8")
    notify_routine_reload()
    return normalized


def list_routines(path: Path | None = None) -> list[dict[str, Any]]:
    modes = load_workspace_modes(path=path)
    return list(modes.values())


def save_routine(routine_data: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    modes = load_workspace_modes(path=path)
    raw_id = str(routine_data.get("id") or _slugify_id(str(routine_data.get("title") or ""))).strip()
    norm = normalize_mode_config(raw_id, routine_data)
    modes[norm["id"]] = norm
    save_workspace_modes(modes, path=path)
    return norm


def delete_routine(mode_id: str, path: Path | None = None) -> bool:
    modes = load_workspace_modes(path=path)
    key = resolve_mode_key(mode_id, modes) or mode_id.strip().lower()
    if key not in modes:
        return False
    del modes[key]
    save_workspace_modes(modes, path=path)
    return True


def _phrase_in_text(phrase: str, text_low: str) -> bool:
    p = phrase.strip().lower()
    if not p:
        return False
    if p == text_low:
        return True
    return bool(re.search(rf"(?<!\w){re.escape(p)}(?!\w)", text_low))


def resolve_mode_key(mode_name: str, modes: dict[str, dict[str, Any]]) -> str | None:
    """Resolve a mode ID, title, or trigger phrase against saved workspace modes."""
    q = re.sub(r"[.!?]+$", "", (mode_name or "").strip().lower())
    if not q:
        return None
    if q in modes:
        return q
    for key, cfg in modes.items():
        if key.lower() == q or str(cfg.get("title", "")).strip().lower() == q:
            return key
    # Check longest triggers/aliases first so multi-word phrases win over short tokens
    candidates: list[tuple[int, str, str]] = []
    for key, cfg in modes.items():
        title = str(cfg.get("title", "")).strip().lower()
        if title:
            candidates.append((len(title), key, title))
        for tr in [*(cfg.get("triggers") or []), *(cfg.get("aliases") or [])]:
            s = str(tr).strip().lower()
            if s:
                candidates.append((len(s), key, s))
    candidates.sort(key=lambda item: item[0], reverse=True)
    for _, key, phrase in candidates:
        if _phrase_in_text(phrase, q):
            return key
    return None


def match_routine_trigger(user_text: str, modes: dict[str, dict[str, Any]] | None = None) -> str | None:
    """Detect whether a general user command explicitly asks to run/switch to a routine."""
    catalog = modes if modes is not None else load_workspace_modes()
    q = re.sub(r"[.!?]+$", "", " ".join((user_text or "").strip().lower().split()))
    if not q:
        return None

    has_action_verb = bool(
        re.match(r"^(?:please\s+)?(?:turn on|start|activate|run|enable|switch to|enter|launch|open)\b", q)
        or any(w in q for w in ("mode", "routine", "workspace"))
    )

    candidates: list[tuple[int, str, str]] = []
    for key, cfg in catalog.items():
        for phrase in [key, str(cfg.get("title", "")), *(cfg.get("triggers") or []), *(cfg.get("aliases") or [])]:
            s = str(phrase).strip().lower()
            if s:
                candidates.append((len(s), key, s))
    candidates.sort(key=lambda item: item[0], reverse=True)

    for _, key, phrase in candidates:
        is_exact = q == phrase
        is_explicit_multi = len(phrase.split()) >= 2 and _phrase_in_text(phrase, q)
        is_verb_command = has_action_verb and _phrase_in_text(phrase, q)
        if is_exact or is_explicit_multi or is_verb_command:
            return key
    return None


class FocusGuardState:
    """In-memory controller tracking Focus Guard arm/pause/distraction streak & cooldown."""

    def __init__(self, cooldown_s: float = 180.0) -> None:
        self.armed: bool = False
        self.paused: bool = False
        self.mode: str = "custom"
        self.expires_at: float | None = None
        self.distraction_keywords: list[str] = list(DEFAULT_DISTRACTION_KEYWORDS)
        self.educational_whitelist: list[str] = list(DEFAULT_EDU_WHITELIST)
        self.consecutive_hits: int = 0
        self.last_roast_ts: float = 0.0
        self.cooldown_s: float = cooldown_s

    def start(
        self,
        duration_minutes: int = 60,
        mode: str = "study",
        distraction_keywords: list[str] | None = None,
        educational_whitelist: list[str] | None = None,
    ) -> dict[str, Any]:
        self.armed = True
        self.paused = False
        self.mode = mode
        self.consecutive_hits = 0
        if duration_minutes > 0:
            self.expires_at = time.monotonic() + (duration_minutes * 60.0)
        else:
            self.expires_at = None
        if distraction_keywords is not None:
            self.distraction_keywords = [k.lower() for k in distraction_keywords]
        if educational_whitelist is not None:
            self.educational_whitelist = [k.lower() for k in educational_whitelist]
        logger.info("Focus Guard ARMED (mode=%s, duration=%dm)", mode, duration_minutes)
        return self.status()

    def pause(self) -> dict[str, Any]:
        if self.armed:
            self.paused = True
            self.consecutive_hits = 0
            logger.info("Focus Guard PAUSED")
        return self.status()

    def stop(self) -> dict[str, Any]:
        self.armed = False
        self.paused = False
        self.expires_at = None
        self.consecutive_hits = 0
        logger.info("Focus Guard STOPPED")
        return self.status()

    def status(self) -> dict[str, Any]:
        remaining_min = 0
        if self.armed and self.expires_at is not None:
            remaining_min = max(0, int((self.expires_at - time.monotonic()) / 60.0))
        return {
            "armed": self.armed,
            "paused": self.paused,
            "active": self.armed and not self.paused,
            "mode": self.mode,
            "remaining_minutes": remaining_min,
            "consecutive_hits": self.consecutive_hits,
        }

    def is_distraction_title(self, title: str) -> str | None:
        low = (title or "").strip().lower()
        if not low or "project yui" in low:
            return None
        if any(edu in low for edu in self.educational_whitelist):
            return None
        for kw in self.distraction_keywords:
            if kw in low:
                return kw
        return None

    def check_window_title(self, title: str, now: float | None = None) -> dict[str, Any]:
        t = time.monotonic() if now is None else now
        if self.armed and self.expires_at is not None and t >= self.expires_at:
            self.stop()
            return {"trigger": False, "reason": "expired"}

        if not self.armed or self.paused:
            self.consecutive_hits = 0
            return {"trigger": False, "reason": "disarmed_or_paused"}

        matched = self.is_distraction_title(title)
        if not matched:
            self.consecutive_hits = 0
            return {"trigger": False, "reason": "clean"}

        self.consecutive_hits += 1
        if self.consecutive_hits < 2:
            return {"trigger": False, "reason": "streak_1", "keyword": matched, "window_title": title}

        if self.last_roast_ts > 0 and (t - self.last_roast_ts) < self.cooldown_s:
            return {"trigger": False, "reason": "cooldown", "keyword": matched, "window_title": title}

        self.last_roast_ts = t
        self.consecutive_hits = 0
        return {"trigger": True, "keyword": matched, "window_title": title}


_FOCUS_GUARD = FocusGuardState()
_STATUS_BROADCAST_CB: Any = None


def get_focus_guard() -> FocusGuardState:
    return _FOCUS_GUARD


def set_focus_guard_broadcaster(cb: Any) -> None:
    global _STATUS_BROADCAST_CB
    _STATUS_BROADCAST_CB = cb


async def _notify_focus_guard_change() -> None:
    if _STATUS_BROADCAST_CB is not None:
        try:
            await _STATUS_BROADCAST_CB(_FOCUS_GUARD.status())
        except Exception:
            pass


async def control_focus_guard(
    action: str,
    duration_minutes: int = 60,
    blocked_keywords: list[str] | None = None,
    allowed_keywords: list[str] | None = None,
    mode: str = "custom",
) -> dict[str, Any]:
    """Start, pause, stop, or check status of Focus Guard."""
    act = (action or "").strip().lower()
    if act in {"start", "resume", "on", "enable"}:
        if act == "resume" and _FOCUS_GUARD.armed:
            _FOCUS_GUARD.paused = False
            st = _FOCUS_GUARD.status()
        else:
            st = _FOCUS_GUARD.start(
                duration_minutes=duration_minutes,
                mode=mode,
                distraction_keywords=blocked_keywords,
                educational_whitelist=allowed_keywords,
            )
    elif act == "pause":
        st = _FOCUS_GUARD.pause()
    elif act in {"stop", "off", "disable"}:
        st = _FOCUS_GUARD.stop()
    elif act == "status":
        st = _FOCUS_GUARD.status()
    else:
        raise ValueError(f"Unsupported Focus Guard action '{action}'. Use start, pause, stop, or status.")

    await _notify_focus_guard_change()
    return st


async def activate_workspace_mode(mode_name: str, path: Path | None = None) -> dict[str, Any]:
    """Execute a workspace preset or custom routine step-by-step."""
    from tools.os_control import manage_window, media_control, set_volume
    from tools.planner_tools import get_planner_deadlines
    from tools.tier1_tools import open_url, read_diary, search_brave
    from tools.tier2_tools import launch_app

    modes = load_workspace_modes(path=path)
    key = resolve_mode_key(mode_name, modes)
    if not key:
        raise ValueError(f"Unknown workspace mode '{mode_name}'. Available: {', '.join(modes.keys())}")

    cfg = modes[key]
    steps = list(cfg.get("steps") or [])
    fg_cfg = cfg.get("focus_guard") or {}

    opened_urls: list[str] = []
    launched_apps: list[str] = []
    vol_set: int | None = None
    nearest_deadline: dict[str, Any] | None = None
    notes: list[str] = []
    diary_excerpt: str | None = None
    step_results: list[dict[str, Any]] = []
    fg_handled_in_steps = False

    for idx, step in enumerate(steps):
        tool = str(step.get("tool") or "")
        args = dict(step.get("args") or {})
        label = str(step.get("label") or format_step_label(tool, args))
        try:
            if tool == "open_url":
                res = await open_url(str(args.get("url") or ""))
                opened_urls.append(res.get("site_title") or str(args.get("url")))
                step_results.append({"index": idx, "tool": tool, "label": label, "ok": True, "result": res})
            elif tool == "open_application":
                res = await launch_app(str(args.get("app_name") or ""))
                launched_apps.append(res.get("launched") or str(args.get("app_name")))
                step_results.append({"index": idx, "tool": tool, "label": label, "ok": True, "result": res})
            elif tool == "search_brave":
                res = await search_brave(str(args.get("query") or ""))
                step_results.append({"index": idx, "tool": tool, "label": label, "ok": True, "result": res})
            elif tool == "set_volume":
                res = await set_volume(int(args.get("level", 50)))
                vol_set = res.get("volume")
                step_results.append({"index": idx, "tool": tool, "label": label, "ok": True, "result": res})
            elif tool == "media_control":
                res = await media_control(str(args.get("action") or "play_pause"))
                step_results.append({"index": idx, "tool": tool, "label": label, "ok": True, "result": res})
            elif tool == "manage_window":
                res = await manage_window(str(args.get("action") or "focus"), str(args.get("app_name") or ""))
                step_results.append({"index": idx, "tool": tool, "label": label, "ok": True, "result": res})
            elif tool == "control_focus_guard":
                fg_handled_in_steps = True
                act = str(args.get("action") or "start")
                dur = int(args.get("duration_minutes") or fg_cfg.get("duration_minutes") or 60)
                blocked = args.get("blocked_keywords") or fg_cfg.get("blocked_keywords")
                allowed = args.get("allowed_keywords") or fg_cfg.get("allowed_keywords")
                fg_res = await control_focus_guard(
                    act,
                    duration_minutes=dur,
                    blocked_keywords=blocked,
                    allowed_keywords=allowed,
                    mode=key,
                )
                step_results.append({"index": idx, "tool": tool, "label": label, "ok": True, "result": fg_res})
            elif tool == "get_planner_deadlines":
                deadlines_res = await get_planner_deadlines()
                items = deadlines_res.get("deadlines") or []
                active_items = [d for d in items if str(d.get("status", "ACTIVE")).upper() == "ACTIVE"]
                if active_items:
                    active_items.sort(key=lambda d: str(d.get("due") or "9999-99-99"))
                    top = active_items[0]
                    nearest_deadline = {"title": top.get("title"), "due": top.get("due"), "type": top.get("type")}
                step_results.append({"index": idx, "tool": tool, "label": label, "ok": True, "result": nearest_deadline or "clear"})
            elif tool == "read_diary":
                d_res = await read_diary()
                diary_excerpt = str(d_res)[:240]
                step_results.append({"index": idx, "tool": tool, "label": label, "ok": True})
            elif tool == "speak_note":
                txt = str(args.get("text") or "").strip()
                if txt:
                    notes.append(txt)
                step_results.append({"index": idx, "tool": tool, "label": label, "ok": True, "note": txt})
        except Exception as exc:
            logger.debug("Routine %s step '%s' warning: %s", key, label, exc)
            step_results.append({"index": idx, "tool": tool, "label": label, "ok": False, "error": str(exc)})

    if not fg_handled_in_steps:
        if fg_cfg.get("enabled"):
            fg_status = await control_focus_guard(
                "start",
                duration_minutes=int(fg_cfg.get("duration_minutes", 60) or 60),
                blocked_keywords=fg_cfg.get("blocked_keywords"),
                allowed_keywords=fg_cfg.get("allowed_keywords"),
                mode=key,
            )
        else:
            fg_status = await control_focus_guard("stop")
    else:
        fg_status = _FOCUS_GUARD.status()

    return {
        "status": "ok",
        "mode": key,
        "title": cfg.get("title", key),
        "opened_urls": opened_urls,
        "launched_apps": launched_apps,
        "volume": vol_set,
        "nearest_deadline": nearest_deadline,
        "diary_excerpt": diary_excerpt,
        "notes": notes,
        "focus_guard": fg_status,
        "step_results": step_results,
    }


def _heuristic_compile_steps(
    prompt: str,
    focus_guard_enabled: bool | None = None,
    duration_minutes: int = 60,
    blocked_keywords: list[str] | None = None,
    allowed_keywords: list[str] | None = None,
) -> tuple[list[dict[str, Any]], bool, int]:
    """Deterministic plain-English clause parser fallback for Routine Studio."""
    steps: list[dict[str, Any]] = []
    fg_on = bool(focus_guard_enabled) if focus_guard_enabled is not None else False
    fg_dur = duration_minutes or 60

    clauses = re.split(r"(?:\s*,\s*(?:and\s+)?|\s+\band\b\s+|\s+\bthen\b\s+|[\n;]+)", prompt or "", flags=re.I)
    for raw_clause in clauses:
        clause = raw_clause.strip()
        if not clause:
            continue
        low = clause.lower()

        # Focus guard directives
        if "focus guard" in low:
            m_dur = re.search(r"(\d+)\s*(?:min|mins|minute|minutes|m\b)", low)
            if m_dur:
                fg_dur = max(1, int(m_dur.group(1)))
            if any(w in low for w in ("off", "stop", "disable")):
                fg_on = False
                steps.append({"tool": "control_focus_guard", "args": {"action": "stop"}})
            else:
                fg_on = True
                args: dict[str, Any] = {"action": "start", "duration_minutes": fg_dur}
                if blocked_keywords:
                    args["blocked_keywords"] = blocked_keywords
                if allowed_keywords:
                    args["allowed_keywords"] = allowed_keywords
                steps.append({"tool": "control_focus_guard", "args": args})
            continue

        # Volume
        m_vol = re.search(r"volume(?:\s+(?:to|at))?\s*(\d{1,3})\s*%?", low)
        if m_vol:
            steps.append({"tool": "set_volume", "args": {"level": max(0, min(100, int(m_vol.group(1))))}})
            continue

        # Planner deadlines / diary
        if any(k in low for k in ("deadline", "deadlines", "planner due", "assignments", "exams")):
            if "open" not in low or "deadline" in low:
                steps.append({"tool": "get_planner_deadlines", "args": {}})
                continue
        if "diary" in low or "journal" in low:
            steps.append({"tool": "read_diary", "args": {}})
            continue

        # Search Brave
        m_search = re.search(r"search(?:\s+brave)?(?:\s+for)?\s+(.+)$", clause, flags=re.I)
        if m_search:
            steps.append({"tool": "search_brave", "args": {"query": m_search.group(1).strip()}})
            continue

        # Media control
        if any(k in low for k in ("pause music", "play music", "pause media", "next track", "skip track", "previous track")):
            act = "next" if ("next" in low or "skip" in low) else ("previous" if "prev" in low else "play_pause")
            steps.append({"tool": "media_control", "args": {"action": act}})
            continue

        # Say / speak note
        m_say = re.match(r"^(?:say|speak|remind me to|tell me)\s+['\"]?(.+?)['\"]?$", clause, flags=re.I)
        if m_say:
            steps.append({"tool": "speak_note", "args": {"text": m_say.group(1).strip()}})
            continue

        # Open URL or Open App
        m_open = re.match(r"^(?:open|launch|start)\s+(.+)$", clause, flags=re.I)
        if m_open:
            target = m_open.group(1).strip()
            t_low = re.sub(r"\s+in\s+brave$", "", target, flags=re.I).strip().lower()
            if t_low in _URL_SHORTCUTS:
                steps.append({"tool": "open_url", "args": {"url": _URL_SHORTCUTS[t_low][0]}})
            elif re.search(r"https?://|\.[a-z]{2,}\b", t_low) or "in brave" in target.lower():
                url = re.sub(r"\s+in\s+brave$", "", target, flags=re.I).strip()
                steps.append({"tool": "open_url", "args": {"url": url}})
            else:
                steps.append({"tool": "open_application", "args": {"app_name": target}})

    if focus_guard_enabled is True and not any(s.get("tool") == "control_focus_guard" for s in steps):
        args = {"action": "start", "duration_minutes": fg_dur}
        if blocked_keywords:
            args["blocked_keywords"] = blocked_keywords
        if allowed_keywords:
            args["allowed_keywords"] = allowed_keywords
        steps.append({"tool": "control_focus_guard", "args": args})

    return validate_and_normalize_steps(steps), fg_on, fg_dur


async def compile_routine_from_prompt(
    title: str,
    triggers: list[str] | str,
    prompt: str,
    focus_guard_enabled: bool | None = None,
    duration_minutes: int = 60,
    blocked_keywords: list[str] | None = None,
    allowed_keywords: list[str] | None = None,
    include_in_checkin: bool = True,
    mode_id: str | None = None,
) -> dict[str, Any]:
    """Compile a plain-English routine prompt into a validated step chain."""
    clean_title = (title or "").strip() or "Custom Routine"
    if isinstance(triggers, str):
        trigger_list = [t.strip().lower() for t in triggers.split(",") if t.strip()]
    else:
        trigger_list = [str(t).strip().lower() for t in (triggers or []) if str(t).strip()]
    if not trigger_list:
        base = clean_title.lower()
        trigger_list = [base] if "mode" in base else [base, f"{base} mode"]

    compiled_steps: list[dict[str, Any]] = []
    compiler_source = "heuristic"
    fg_enabled = bool(focus_guard_enabled) if focus_guard_enabled is not None else False
    fg_duration = int(duration_minutes or 60)

    settings = get_settings()
    sys_instruction = (
        "Compile the user's plain-English desktop routine into JSON ONLY (no markdown). "
        "Schema: {\"description\": str, \"steps\": [{\"tool\": str, \"args\": dict}]}. "
        "Allowed tools ONLY: open_application(app_name), open_url(url), search_brave(query), "
        "set_volume(level 0-100), media_control(action), manage_window(action, app_name), "
        "control_focus_guard(action, duration_minutes), get_planner_deadlines(), read_diary(), speak_note(text)."
    )
    user_msg = f"Title: {clean_title}\nPrompt: {prompt}\nFocus Guard UI toggle: {focus_guard_enabled} (duration={fg_duration}m)"

    # 1. Try Gemini 3.5 Flash-Lite
    if settings.gemini_api_key and not settings.gemini_api_key.startswith("your-"):
        try:
            from google import genai
            client = genai.Client(api_key=settings.gemini_api_key)
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=getattr(settings, "gemini_lite_model", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite",
                    contents=f"{sys_instruction}\n\n{user_msg}",
                ),
                timeout=12.0,
            )
            raw_text = (getattr(resp, "text", "") or "").strip()
            raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.S).strip()
            parsed = json.loads(raw_text)
            if isinstance(parsed, dict) and isinstance(parsed.get("steps"), list):
                compiled_steps = validate_and_normalize_steps(parsed["steps"])
                if compiled_steps:
                    compiler_source = "gemini-3.5-flash-lite"
        except Exception as exc:
            logger.debug("Gemini routine compiler fell back (%s)", exc)

    # 2. Fallback to local Ollama
    if not compiled_steps:
        try:
            import httpx
            raw_base = getattr(settings, "ollama_base_url", None)
            if not isinstance(raw_base, str) or not raw_base.startswith("http"):
                raw_base = getattr(settings, "ollama_url", "http://localhost:11434")
            ollama_base = str(raw_base).rstrip("/")
            async with httpx.AsyncClient(timeout=8.0) as hclient:
                oresp = await hclient.post(
                    f"{ollama_base}/api/generate",
                    json={
                        "model": settings.ollama_banter_model,
                        "prompt": f"{sys_instruction}\n\n{user_msg}",
                        "format": "json",
                        "stream": False,
                        "options": {"num_ctx": settings.ollama_num_ctx, "temperature": 0.1},
                    },
                )
                if oresp.status_code == 200:
                    oparsed = json.loads(oresp.json().get("response", "{}"))
                    if isinstance(oparsed, dict) and isinstance(oparsed.get("steps"), list):
                        compiled_steps = validate_and_normalize_steps(oparsed["steps"])
                        if compiled_steps:
                            compiler_source = "ollama"
        except Exception as exc:
            logger.debug("Ollama routine compiler fell back (%s)", exc)

    # 3. Deterministic heuristic fallback (always works offline)
    if not compiled_steps:
        compiled_steps, heur_fg, heur_dur = _heuristic_compile_steps(
            prompt,
            focus_guard_enabled=focus_guard_enabled,
            duration_minutes=fg_duration,
            blocked_keywords=blocked_keywords,
            allowed_keywords=allowed_keywords,
        )
        fg_enabled = heur_fg
        fg_duration = heur_dur
        compiler_source = "heuristic"

    # Reconcile UI Focus Guard toggle with compiled steps cleanly
    if focus_guard_enabled is True:
        fg_enabled = True
        if not any(s["tool"] == "control_focus_guard" and s["args"].get("action") == "start" for s in compiled_steps):
            fg_args: dict[str, Any] = {"action": "start", "duration_minutes": fg_duration}
            if blocked_keywords:
                fg_args["blocked_keywords"] = blocked_keywords
            if allowed_keywords:
                fg_args["allowed_keywords"] = allowed_keywords
            compiled_steps.append({
                "tool": "control_focus_guard",
                "args": fg_args,
                "label": format_step_label("control_focus_guard", fg_args),
            })
    elif focus_guard_enabled is False:
        fg_enabled = False
        compiled_steps = [s for s in compiled_steps if not (s["tool"] == "control_focus_guard" and s["args"].get("action") == "start")]

    rid = _slugify_id(mode_id or clean_title)
    return {
        "id": rid,
        "title": clean_title,
        "triggers": trigger_list,
        "description": (prompt or "").strip(),
        "include_in_checkin": bool(include_in_checkin),
        "focus_guard": {
            "enabled": fg_enabled,
            "duration_minutes": fg_duration if fg_enabled else 0,
            "blocked_keywords": list(blocked_keywords or DEFAULT_DISTRACTION_KEYWORDS),
            "allowed_keywords": list(allowed_keywords or DEFAULT_EDU_WHITELIST),
        },
        "steps": compiled_steps,
        "compiler_source": compiler_source,
    }


async def manage_workspace_mode(action: str, mode_name: str = "", config_json: str = "") -> dict[str, Any]:
    """List, inspect, customize, or delete workspace mode presets."""
    act = (action or "").strip().lower()
    modes = load_workspace_modes()
    if act == "list":
        return {"modes": list(modes.keys()), "presets": modes}
    if act == "get":
        key = resolve_mode_key(mode_name, modes)
        if not key:
            raise ValueError(f"Unknown mode '{mode_name}'")
        return {"mode": key, "config": modes[key]}
    if act in {"set", "save", "update"}:
        if not mode_name.strip():
            raise ValueError("mode_name is required")
        cfg = json.loads(config_json) if config_json.strip() else {}
        if not isinstance(cfg, dict):
            raise ValueError("config_json must decode to a JSON object")
        key = mode_name.strip().lower().replace(" ", "_")
        modes[key] = normalize_mode_config(key, {**modes.get(key, {}), **cfg})
        save_workspace_modes(modes)
        return {"status": "saved", "mode": key, "config": modes[key]}
    if act == "delete":
        key = resolve_mode_key(mode_name, modes) or mode_name.strip().lower()
        if key in modes:
            del modes[key]
            save_workspace_modes(modes)
            return {"status": "deleted", "mode": key}
        raise ValueError(f"Mode '{mode_name}' not found")
    raise ValueError(f"Unsupported manage_workspace_mode action '{action}'.")


def register_workspace_tools(registry: ToolRegistry) -> None:
    """Register Workspace Modes & Focus Guard tools as Tier 1."""
    registry.register(ToolDefinition(
        name="activate_workspace_mode",
        description="Activate a workspace preset or custom routine (e.g. mechanics_study, gaming, game_jam, chill).",
        parameters={
            "properties": {"mode_name": {"type": "string", "description": "Mode name, ID, or trigger phrase"}},
            "required": ["mode_name"],
        },
        tier=TIER_AUTO,
        handler=activate_workspace_mode,
        category="workspace",
    ))

    registry.register(ToolDefinition(
        name="control_focus_guard",
        description="Start, pause, stop, or inspect Focus Guard distraction monitoring.",
        parameters={
            "properties": {
                "action": {"type": "string", "description": "'start', 'pause', 'stop', or 'status'"},
                "duration_minutes": {"type": "integer", "description": "Duration in minutes when starting (default 60)"},
            },
            "required": ["action"],
        },
        tier=TIER_AUTO,
        handler=control_focus_guard,
        category="workspace",
    ))

    registry.register(ToolDefinition(
        name="manage_workspace_mode",
        description="List, inspect, create/update, or delete workspace mode presets.",
        parameters={
            "properties": {
                "action": {"type": "string", "description": "'list', 'get', 'set', or 'delete'"},
                "mode_name": {"type": "string", "description": "Preset key or alias"},
                "config_json": {"type": "string", "description": "JSON config object when action='set'"},
            },
            "required": ["action"],
        },
        tier=TIER_AUTO,
        handler=manage_workspace_mode,
        category="workspace",
    ))
