"""
Trainable 'Watch Me Do It' Playbooks & Auto-Learning Engine for Ghost Hands V2.
- Records user desktop workflows (mouse clicks + keystrokes coalesced via Windows UIA ControlFromPoint)
- Parameterizes variable inputs (e.g., sample_param -> {{query}}) with instant Esc completion
- Auto-learns clean 2..12 step Vision runs into reusable JSON playbooks
- Replays matched playbooks via live UIA lookup + relative-coordinate fallback, or hands off cleanly to Vision
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Coroutine, Optional

from config.constants import TIER_AUTO
from config.settings import PROJECT_ROOT
from tools.registry import ToolDefinition, ToolRegistry

logger = logging.getLogger("yui.ghost_playbooks")

PLAYBOOKS_PATH = PROJECT_ROOT / "data" / "ghost_playbooks.json"

_FILE_LOCK = threading.Lock()
_RECORDER: Optional["GhostTrainingRecorder"] = None
_PLAYBOOK_BROADCASTER: Optional[Callable[[dict[str, Any]], Coroutine]] = None

_MODIFIER_MAP = {
    "ctrl_l": "ctrl",
    "ctrl_r": "ctrl",
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt_l": "alt",
    "alt_r": "alt",
    "alt": "alt",
    "shift_l": "shift",
    "shift_r": "shift",
    "shift": "shift",
    "cmd": "win",
    "cmd_l": "win",
    "cmd_r": "win",
}

_STOP_WORDS = {
    "the", "a", "an", "in", "on", "to", "for", "of", "and", "or", "with", "my", "please", "use", "ghost", "hands",
}


def set_playbook_broadcaster(cb: Callable[[dict[str, Any]], Coroutine]) -> None:
    global _PLAYBOOK_BROADCASTER
    _PLAYBOOK_BROADCASTER = cb


def _emit_training_status_async(payload: dict[str, Any]) -> None:
    cb = _PLAYBOOK_BROADCASTER
    if cb is None:
        return
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(cb({"type": "ghost_training_status", **payload}))
    except RuntimeError:
        pass


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return cleaned[:48] or uuid.uuid4().hex[:10]


def classify_uia_role(
    control_type: str,
    name: str,
    automation_id: str = "",
    class_name: str = "",
) -> str:
    """Classify a UIA control into semantic role hints (e.g. browser_url_bar vs page_text_input)."""
    ct = (control_type or "").strip()
    low_name = (name or "").strip().lower()
    low_aid = (automation_id or "").strip().lower()
    low_cls = (class_name or "").strip().lower()

    if ct in {"EditControl", "ComboBoxControl", "SearchBox", "DocumentControl"}:
        if (
            "address and search bar" in low_name
            or "address bar" in low_name
            or "omnibox" in low_name
            or "omnibox" in low_aid
            or "omnibox" in low_cls
            or "search or enter" in low_name
            or "urlbar" in low_aid
            or "url" == low_name
        ):
            return "browser_url_bar"
        if ct in {"EditControl", "SearchBox", "DocumentControl"}:
            return "page_text_input"
        return "dropdown"

    if ct == "ButtonControl":
        return "button"
    if ct == "TabItemControl":
        return "tab"
    if ct == "HyperlinkControl":
        return "link"
    if ct == "MenuItemControl":
        return "menu_item"
    if ct == "CheckBoxControl":
        return "checkbox"
    return "control"


def load_playbooks(path: Path | None = None) -> list[dict[str, Any]]:
    """Read saved playbooks from JSON storage cleanly."""
    target = path or PLAYBOOKS_PATH
    with _FILE_LOCK:
        if not target.exists():
            return []
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except Exception:
            logger.warning("Failed reading playbooks file %s", target, exc_info=True)
            return []
    if isinstance(raw, dict):
        items = raw.get("playbooks") or []
    elif isinstance(raw, list):
        items = raw
    else:
        items = []
    return [dict(item) for item in items if isinstance(item, dict) and item.get("id")]


def save_playbooks(playbooks: list[dict[str, Any]], path: Path | None = None) -> None:
    """Atomically write playbooks list to disk."""
    target = path or PLAYBOOKS_PATH
    with _FILE_LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "playbooks": playbooks,
        }
        target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def save_playbook(playbook: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    """Insert or update a single playbook by ID."""
    items = load_playbooks(path)
    pb_id = str(playbook.get("id") or f"pb_{_slugify(str(playbook.get('name') or 'skill'))}")
    pb = dict(playbook)
    pb["id"] = pb_id
    pb.setdefault("trigger_examples", [])
    pb.setdefault("parameters", [])
    pb.setdefault("steps", [])
    pb.setdefault("success_count", 0)
    pb.setdefault("created_at", datetime.now(timezone.utc).isoformat())

    replaced = False
    for idx, existing in enumerate(items):
        if existing.get("id") == pb_id:
            items[idx] = pb
            replaced = True
            break
    if not replaced:
        items.append(pb)
    save_playbooks(items, path)
    return pb


def list_playbooks(path: Path | None = None) -> list[dict[str, Any]]:
    return load_playbooks(path)


def delete_playbook(playbook_id: str, path: Path | None = None) -> bool:
    items = load_playbooks(path)
    filtered = [item for item in items if item.get("id") != playbook_id]
    if len(filtered) == len(items):
        return False
    save_playbooks(filtered, path)
    return True


def _apply_param_substitution(text: str, params: dict[str, str]) -> str:
    result = text or ""
    for k, v in params.items():
        result = re.sub(r"\{\{\s*" + re.escape(k) + r"\s*\}\}", v, result)
    return result


def _derive_default_triggers(name: str, parameters: list[str]) -> list[str]:
    low = (name or "").strip().lower()
    if not low:
        return []
    triggers = [low]
    if "query" in parameters and "{{query}}" not in low:
        triggers.append(f"{low} for {{{{query}}}}")
        triggers.append(f"{low} {{{{query}}}}")
    return triggers


def match_playbook(
    goal: str,
    path: Path | None = None,
) -> tuple[dict[str, Any], dict[str, str]] | None:
    """Match a natural-language goal against saved playbooks, extracting {{param}} values."""
    q = (goal or "").strip()
    if not q:
        return None
    low_q = re.sub(r"[.!?]+$", "", q.lower()).strip()
    playbooks = load_playbooks(path)
    if not playbooks:
        return None

    best_score = 0.0
    best_match: tuple[dict[str, Any], dict[str, str]] | None = None

    for pb in playbooks:
        params_list = [str(p) for p in (pb.get("parameters") or [])]
        candidates = list(pb.get("trigger_examples") or [])
        name = str(pb.get("name") or "").strip()
        if name and name.lower() not in [c.lower() for c in candidates]:
            candidates.extend(_derive_default_triggers(name, params_list))

        # 1. Exact parameterized template match: "... {{query}} ..."
        for trig in candidates:
            trig_clean = re.sub(r"[.!?]+$", "", str(trig).strip().lower())
            if not trig_clean:
                continue
            if "{{" in trig_clean:
                # Build regex replacing {{var}} -> (?P<var>.+?)
                parts = re.split(r"(\{\{\s*[a-zA-Z0-9_]+\s*\}\})", trig_clean)
                pat_parts: list[str] = ["^"]
                for idx, part in enumerate(parts):
                    m = re.match(r"^\{\{\s*([a-zA-Z0-9_]+)\s*\}\}$", part)
                    if m:
                        pname = m.group(1)
                        # Greedy capture if at end of template
                        pat_parts.append(f"(?P<{pname}>.+)" if idx == len(parts) - 1 else f"(?P<{pname}>.+?)")
                    else:
                        pat_parts.append(re.escape(part))
                pat_parts.append("$")
                m_trig = re.match("".join(pat_parts), low_q, flags=re.IGNORECASE)
                if m_trig:
                    extracted = {k: v.strip(" '\"") for k, v in m_trig.groupdict().items() if v and v.strip()}
                    score = 0.98
                    if score > best_score:
                        best_score = score
                        best_match = (pb, extracted)
            elif trig_clean == low_q:
                score = 1.0
                if score > best_score:
                    best_score = score
                    best_match = (pb, {})

        # 2. Token overlap fallback (supports goals like "search amazon for standing desk" vs name "Search Amazon")
        q_tokens = [t for t in re.findall(r"[a-z0-9]+", low_q) if t not in _STOP_WORDS]
        ref_text = " ".join([name, *(str(t) for t in candidates if "{{" not in str(t))]).lower()
        ref_tokens = [t for t in re.findall(r"[a-z0-9]+", ref_text) if t not in _STOP_WORDS]
        if q_tokens and ref_tokens:
            q_set, r_set = set(q_tokens), set(ref_tokens)
            overlap = len(q_set & r_set) / max(1, len(r_set))
            if overlap >= 0.75:
                extracted: dict[str, str] = {}
                if "query" in params_list or len(q_tokens) > len(r_set):
                    leftover = [t for t in re.findall(r"[a-z0-9]+", low_q) if t not in r_set and t not in _STOP_WORDS]
                    if leftover and "query" in params_list:
                        # Extract original substring after last matched ref token if possible
                        extracted["query"] = " ".join(leftover)
                score = 0.65 + 0.25 * overlap
                if score > best_score:
                    best_score = score
                    best_match = (pb, extracted)

    return best_match if best_score >= 0.65 else None


class GhostTrainingRecorder:
    """Interactive 'Watch Me Do It' recorder capturing UIA element clicks & keystrokes."""

    def __init__(
        self,
        name: str,
        description: str = "",
        sample_param: str = "",
        trigger_examples: list[str] | None = None,
        enable_listeners: bool = True,
        on_auto_stop: Optional[Callable[[dict[str, Any]], None]] = None,
        save_path: Path | None = None,
    ) -> None:
        self.name = (name or "Custom Skill").strip()
        self.description = (description or self.name).strip()
        self.sample_param = (sample_param or "").strip()
        self.trigger_examples = list(trigger_examples or [])
        self.enable_listeners = enable_listeners
        self._on_auto_stop = on_auto_stop
        self._save_path = save_path

        self.active = False
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.steps: list[dict[str, Any]] = []
        self.parameters: list[str] = []
        self.target_app = ""

        self._lock = threading.Lock()
        self._mouse_listener: Any = None
        self._key_listener: Any = None
        self._pressed_modifiers: set[str] = set()
        self._text_buf: list[str] = []
        self._active_target: dict[str, Any] | None = None
        self._last_click_step_idx: int | None = None
        self._last_event_time = time.monotonic()

    def start(self) -> dict[str, Any]:
        self.active = True
        self._last_event_time = time.monotonic()
        if self.enable_listeners:
            self._start_listeners()
        _emit_training_status_async({
            "active": True,
            "name": self.name,
            "step_count": 0,
        })
        return {"status": "recording", "name": self.name, "sample_param": self.sample_param}

    def _start_listeners(self) -> None:
        try:
            from pynput import keyboard, mouse

            def _on_click(x: float, y: float, button: Any, pressed: bool) -> None:
                if pressed and self.active:
                    self.record_click(int(x), int(y), button=str(getattr(button, "name", "left")))

            def _on_press(key: Any) -> None:
                if not self.active:
                    return
                if key == keyboard.Key.esc:
                    saved = self.stop()
                    if self._on_auto_stop is not None:
                        try:
                            self._on_auto_stop(saved)
                        except Exception:
                            pass
                    return

                kname = str(getattr(key, "name", "") or "").lower()
                if kname in _MODIFIER_MAP:
                    self._pressed_modifiers.add(_MODIFIER_MAP[kname])
                    return

                char = getattr(key, "char", None)
                if char and len(char) == 1 and ord(char) >= 32 and not (self._pressed_modifiers & {"ctrl", "alt", "win"}):
                    self.record_key(char)
                elif kname:
                    if self._pressed_modifiers & {"ctrl", "alt", "win"}:
                        combo = sorted(self._pressed_modifiers) + [kname]
                        self.record_hotkey(combo)
                    else:
                        self.record_key(kname)

            def _on_release(key: Any) -> None:
                kname = str(getattr(key, "name", "") or "").lower()
                if kname in _MODIFIER_MAP:
                    self._pressed_modifiers.discard(_MODIFIER_MAP[kname])

            self._mouse_listener = mouse.Listener(on_click=_on_click)
            self._key_listener = keyboard.Listener(on_press=_on_press, on_release=_on_release)
            self._mouse_listener.daemon = True
            self._key_listener.daemon = True
            self._mouse_listener.start()
            self._key_listener.start()
        except Exception:
            logger.warning("Failed starting pynput listeners for training recorder", exc_info=True)

    def _stop_listeners(self) -> None:
        for lst_attr in ("_mouse_listener", "_key_listener"):
            lst = getattr(self, lst_attr, None)
            if lst is not None:
                try:
                    lst.stop()
                except Exception:
                    pass
                setattr(self, lst_attr, None)

    def _inspect_point_uia(self, x: int, y: int) -> dict[str, Any]:
        """Inspect the clicked Windows UIA element and owning top-level window rect."""
        info: dict[str, Any] = {
            "element_name": "",
            "control_type": "",
            "automation_id": "",
            "role_hint": "control",
            "window_title": "",
            "rel_x": None,
            "rel_y": None,
            "is_yui": False,
        }
        try:
            from tools.ghost_hands import _is_yui_window_title, is_point_in_yui_window

            if is_point_in_yui_window(x, y):
                info["is_yui"] = True
                return info

            import uiautomation as auto
            import win32gui

            fg = int(win32gui.GetForegroundWindow() or 0)
            if fg:
                wtitle = str(win32gui.GetWindowText(fg) or "").strip()
                info["window_title"] = wtitle
                if _is_yui_window_title(wtitle):
                    info["is_yui"] = True
                    return info
                l, t, r, b = win32gui.GetWindowRect(fg)
                w, h = max(1, r - l), max(1, b - t)
                info["rel_x"] = round(max(0.0, min(1.0, (x - l) / w)), 4)
                info["rel_y"] = round(max(0.0, min(1.0, (y - t) / h)), 4)

            with auto.UIAutomationInitializerInThread():
                ctrl = auto.ControlFromPoint(int(x), int(y))
                if ctrl is not None:
                    cname = str(getattr(ctrl, "Name", "") or "").strip()
                    ctype = str(getattr(ctrl, "ControlTypeName", "") or "").strip()
                    caid = str(getattr(ctrl, "AutomationId", "") or "").strip()
                    ccls = str(getattr(ctrl, "ClassName", "") or "").strip()
                    info["element_name"] = cname[:120]
                    info["control_type"] = ctype
                    info["automation_id"] = caid[:120]
                    info["role_hint"] = classify_uia_role(ctype, cname, caid, ccls)
        except Exception:
            logger.debug("UIA point inspection failed at (%d, %d)", x, y, exc_info=True)
        return info

    def _template_text(self, raw_text: str) -> str:
        if not raw_text:
            return ""
        if self.sample_param and self.sample_param.lower() in raw_text.lower():
            if "query" not in self.parameters:
                self.parameters.append("query")
            return re.sub(re.escape(self.sample_param), "{{query}}", raw_text, flags=re.IGNORECASE)
        return raw_text

    def _flush_text_locked(self, press_enter: bool = False) -> None:
        raw_text = "".join(self._text_buf)
        self._text_buf.clear()
        if not raw_text:
            return

        templated = self._template_text(raw_text)
        wait_ms = max(100, min(3000, int((time.monotonic() - self._last_event_time) * 1000)))
        self._last_event_time = time.monotonic()

        # Upgrade immediately preceding click step on same element into a clean type_into_element
        if (
            self._last_click_step_idx is not None
            and 0 <= self._last_click_step_idx < len(self.steps)
            and self.steps[self._last_click_step_idx].get("action") == "click_element"
        ):
            step = self.steps[self._last_click_step_idx]
            step["action"] = "type_into_element"
            step["text_template"] = templated
            step["press_enter"] = bool(press_enter)
            step["wait_after_ms"] = wait_ms
            self._last_click_step_idx = None
            return

        tgt = dict(self._active_target or {})
        self.steps.append({
            "action": "type_into_element",
            "element_name": tgt.get("element_name", ""),
            "control_type": tgt.get("control_type", ""),
            "role_hint": tgt.get("role_hint", "page_text_input"),
            "automation_id": tgt.get("automation_id", ""),
            "rel_x": tgt.get("rel_x"),
            "rel_y": tgt.get("rel_y"),
            "text_template": templated,
            "keys": [],
            "press_enter": bool(press_enter),
            "wait_after_ms": wait_ms,
        })
        self._last_click_step_idx = None

    def record_click(
        self,
        x: int,
        y: int,
        button: str = "left",
        uia_info: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Record a desktop click cleanly, ignoring Yui overlay targets."""
        if not self.active:
            return None
        info = dict(uia_info) if uia_info is not None else self._inspect_point_uia(x, y)
        if info.get("is_yui"):
            return None

        with self._lock:
            self._flush_text_locked(press_enter=False)
            now = time.monotonic()
            wait_ms = max(120, min(3000, int((now - self._last_event_time) * 1000)))
            self._last_event_time = now
            if not self.target_app and info.get("window_title"):
                self.target_app = str(info["window_title"]).split(" - ")[-1][:60]

            step = {
                "action": "click_element",
                "element_name": str(info.get("element_name") or ""),
                "control_type": str(info.get("control_type") or ""),
                "role_hint": str(info.get("role_hint") or "control"),
                "automation_id": str(info.get("automation_id") or ""),
                "rel_x": info.get("rel_x"),
                "rel_y": info.get("rel_y"),
                "button": button,
                "text_template": "",
                "keys": [],
                "press_enter": False,
                "wait_after_ms": wait_ms,
            }
            self.steps.append(step)
            self._active_target = info
            self._last_click_step_idx = len(self.steps) - 1
            count = len(self.steps)

        _emit_training_status_async({"active": True, "name": self.name, "step_count": count})
        return step

    def record_key(self, key_str: str) -> None:
        if not self.active:
            return
        with self._lock:
            if key_str == "backspace":
                if self._text_buf:
                    self._text_buf.pop()
                return
            if key_str == "space":
                self._text_buf.append(" ")
                return
            if key_str == "enter":
                if self._text_buf:
                    self._flush_text_locked(press_enter=True)
                else:
                    self._last_click_step_idx = None
                    self.steps.append({
                        "action": "press_hotkey",
                        "element_name": "",
                        "control_type": "",
                        "role_hint": "",
                        "automation_id": "",
                        "rel_x": None,
                        "rel_y": None,
                        "text_template": "",
                        "keys": ["enter"],
                        "press_enter": False,
                        "wait_after_ms": 200,
                    })
                return
            if key_str in {"tab", "up", "down", "left", "right"}:
                self._flush_text_locked(press_enter=False)
                self._last_click_step_idx = None
                self.steps.append({
                    "action": "press_hotkey",
                    "element_name": "",
                    "control_type": "",
                    "role_hint": "",
                    "automation_id": "",
                    "rel_x": None,
                    "rel_y": None,
                    "text_template": "",
                    "keys": [key_str],
                    "press_enter": False,
                    "wait_after_ms": 150,
                })
                return
            if len(key_str) == 1 and ord(key_str) >= 32:
                self._text_buf.append(key_str)

    def record_hotkey(self, keys: list[str]) -> None:
        if not self.active or not keys:
            return
        with self._lock:
            self._flush_text_locked(press_enter=False)
            self._last_click_step_idx = None
            self.steps.append({
                "action": "press_hotkey",
                "element_name": "",
                "control_type": "",
                "role_hint": "",
                "automation_id": "",
                "rel_x": None,
                "rel_y": None,
                "text_template": "",
                "keys": [k.lower() for k in keys],
                "press_enter": False,
                "wait_after_ms": 180,
            })

    def stop(self, path: Path | None = None) -> dict[str, Any]:
        self.active = False
        self._stop_listeners()
        with self._lock:
            self._flush_text_locked(press_enter=False)
            final_steps = [dict(s) for s in self.steps]

        _emit_training_status_async({"active": False, "name": self.name, "step_count": len(final_steps)})

        if not final_steps:
            return {"status": "empty", "saved": False, "name": self.name, "steps_recorded": 0}

        triggers = list(self.trigger_examples) or _derive_default_triggers(self.name, self.parameters)
        pb = save_playbook(
            {
                "id": f"pb_{_slugify(self.name)}",
                "name": self.name,
                "description": self.description,
                "trigger_examples": triggers,
                "target_app": self.target_app or "Desktop",
                "parameters": list(self.parameters),
                "steps": final_steps,
                "source": "user_taught",
                "success_count": 0,
            },
            path=path or self._save_path,
        )
        logger.info("Ghost Playbook SAVED (taught) | id=%s | name=%r | steps=%d", pb["id"], pb["name"], len(final_steps))
        return {"status": "saved", "saved": True, "playbook": pb, "steps_recorded": len(final_steps)}


def get_training_status() -> dict[str, Any]:
    rec = _RECORDER
    if rec is None or not rec.active:
        return {"active": False, "name": "", "step_count": 0}
    return {"active": True, "name": rec.name, "step_count": len(rec.steps), "sample_param": rec.sample_param}


async def start_ghost_training(
    name: str,
    description: str = "",
    sample_param: str = "",
    trigger_examples: list[str] | None = None,
    enable_listeners: bool = True,
) -> dict[str, Any]:
    """Start 'Watch Me Do It' training mode to learn a desktop workflow from user actions."""
    global _RECORDER
    if _RECORDER is not None and _RECORDER.active:
        _RECORDER.stop()

    def _clear_on_esc(_res: dict[str, Any]) -> None:
        global _RECORDER
        _RECORDER = None

    rec = GhostTrainingRecorder(
        name=name,
        description=description,
        sample_param=sample_param,
        trigger_examples=trigger_examples,
        enable_listeners=enable_listeners,
        on_auto_stop=_clear_on_esc,
    )
    _RECORDER = rec
    return rec.start()


async def stop_ghost_training() -> dict[str, Any]:
    """Stop 'Watch Me Do It' training mode and save the recorded playbook cleanly."""
    global _RECORDER
    rec = _RECORDER
    _RECORDER = None
    if rec is None:
        return {"status": "not_recording", "saved": False}
    return rec.stop()


def auto_learn_playbook(
    goal: str,
    steps_taken: list[dict[str, Any]],
    window_title: str = "",
    path: Path | None = None,
) -> dict[str, Any] | None:
    """Distill a clean 2..12 step Vision Ghost Hands run into an auto_learned playbook."""
    actionable = [s for s in (steps_taken or []) if s.get("action") not in {"done", "stop_for_user", None}]
    if not (2 <= len(actionable) <= 12):
        return None

    clean_steps: list[dict[str, Any]] = []
    target_app = (window_title or "").split(" - ")[-1][:60]
    for st in actionable:
        act = str(st.get("action") or "")
        args = dict(st.get("args") or {})
        meta = dict(st.get("element_meta") or {})
        if not target_app and st.get("window_title"):
            target_app = str(st["window_title"]).split(" - ")[-1][:60]

        if act in {"click_element", "click"}:
            clean_steps.append({
                "action": "click_element",
                "element_name": str(meta.get("name") or st.get("target_label") or ""),
                "control_type": str(meta.get("control_type") or ""),
                "role_hint": str(meta.get("role_hint") or "control"),
                "automation_id": str(meta.get("automation_id") or ""),
                "rel_x": meta.get("rel_x"),
                "rel_y": meta.get("rel_y"),
                "text_template": "",
                "keys": [],
                "press_enter": False,
                "wait_after_ms": 200,
            })
        elif act in {"type_into_element", "type_text"}:
            clean_steps.append({
                "action": "type_into_element",
                "element_name": str(meta.get("name") or st.get("target_label") or ""),
                "control_type": str(meta.get("control_type") or ""),
                "role_hint": str(meta.get("role_hint") or "page_text_input"),
                "automation_id": str(meta.get("automation_id") or ""),
                "rel_x": meta.get("rel_x"),
                "rel_y": meta.get("rel_y"),
                "text_template": str(args.get("text") or ""),
                "keys": [],
                "press_enter": bool(args.get("press_enter", False)),
                "wait_after_ms": 250,
            })
        elif act == "press_hotkey":
            clean_steps.append({
                "action": "press_hotkey",
                "element_name": "",
                "control_type": "",
                "role_hint": "",
                "automation_id": "",
                "rel_x": None,
                "rel_y": None,
                "text_template": "",
                "keys": list(args.get("keys") or []),
                "press_enter": False,
                "wait_after_ms": 180,
            })
        elif act == "scroll":
            clean_steps.append({
                "action": "scroll",
                "element_name": "",
                "control_type": "",
                "role_hint": "",
                "automation_id": "",
                "rel_x": None,
                "rel_y": None,
                "text_template": "",
                "keys": [],
                "amount": int(args.get("amount", -300)),
                "wait_after_ms": 150,
            })

    if len(clean_steps) < 2:
        return None

    pb_id = f"pb_auto_{_slugify(goal)}"
    existing = next((p for p in load_playbooks(path) if p.get("id") == pb_id), None)
    succ = (int(existing.get("success_count", 0)) + 1) if existing else 1
    saved = save_playbook(
        {
            "id": pb_id,
            "name": goal.strip()[:80],
            "description": f"Auto-learned from Ghost Hands run: {goal.strip()}",
            "trigger_examples": [goal.strip().lower()],
            "target_app": target_app or "Desktop",
            "parameters": [],
            "steps": clean_steps,
            "source": "auto_learned",
            "success_count": succ,
        },
        path=path,
    )
    logger.info("Ghost Playbook AUTO-LEARNED | id=%s | steps=%d", pb_id, len(clean_steps))
    return saved


def _find_matching_uia_element(
    step: dict[str, Any],
    elements: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Resolve a playbook step against live foreground UIA elements."""
    if not elements:
        return None
    aid = (step.get("automation_id") or "").strip().lower()
    ctype = (step.get("control_type") or "").strip().lower()
    ename = (step.get("element_name") or "").strip().lower()
    role = (step.get("role_hint") or "").strip().lower()

    if aid:
        for el in elements:
            if (el.get("automation_id") or "").strip().lower() == aid:
                if not ctype or (el.get("control_type") or "").strip().lower() == ctype:
                    return el

    if ename:
        for el in elements:
            el_name = (el.get("name") or "").strip().lower()
            el_ct = (el.get("control_type") or "").strip().lower()
            if el_name == ename and (not ctype or el_ct == ctype):
                return el
        for el in elements:
            el_name = (el.get("name") or "").strip().lower()
            el_role = (el.get("role_hint") or "").strip().lower()
            if (ename in el_name or el_name in ename) and (not role or el_role == role):
                return el

    if role in {"browser_url_bar", "page_text_input"}:
        for el in elements:
            if (el.get("role_hint") or "").strip().lower() == role:
                return el

    return None


async def replay_playbook(
    playbook: dict[str, Any],
    goal: str,
    agent: Any,
    params: dict[str, str] | None = None,
    path: Path | None = None,
) -> dict[str, Any]:
    """Replay a learned playbook step-by-step using live UIA lookup + rel_x/rel_y fallback."""
    from tools.ghost_hands import (
        _get_foreground_window_rect,
        _get_last_non_yui_hwnd,
        get_primary_monitor_bounds,
        get_yui_window_rects,
        inspect_foreground_uia_elements,
        is_point_in_yui_window,
        validate_ghost_action,
    )

    steps = list(playbook.get("steps") or [])
    if not steps:
        return {"status": "fallback_to_vision", "reason": "Empty playbook"}

    render_params = dict(params or {})
    if "query" not in render_params and "query" in (playbook.get("parameters") or []):
        # Sensible fallback if caller matched without named group
        render_params["query"] = goal

    replayed: list[dict[str, Any]] = []
    for idx, step in enumerate(steps, start=1):
        if getattr(agent, "abort_event", None) and agent.abort_event.is_set():
            return {"status": "aborted", "summary": "Ghost Hands aborted during playbook replay.", "steps_executed": idx - 1, "steps": replayed}

        act = str(step.get("action") or "").strip().lower()
        rendered_text = _apply_param_substitution(str(step.get("text_template") or ""), render_params)
        if "{{" in rendered_text:
            return {"status": "fallback_to_vision", "reason": "Unresolved playbook template parameter"}

        await agent._emit_status({
            "active": True,
            "hide_overlay": True,
            "aborted": False,
            "step": idx,
            "max_steps": len(steps),
            "last_action": f"Replay: {step.get('element_name') or act}",
            "goal": goal,
        })

        args: dict[str, Any] = {}
        active_title = str(playbook.get("target_app") or "Desktop")
        target_label = str(step.get("element_name") or step.get("role_hint") or act)

        if act in {"click_element", "type_into_element"}:
            yui_rects = await asyncio.to_thread(get_yui_window_rects)
            fg_hwnd = await asyncio.to_thread(_get_last_non_yui_hwnd, str(playbook.get("target_app") or ""))
            elements = await asyncio.to_thread(
                inspect_foreground_uia_elements,
                fg_hwnd,
                12,
                0.5,
                40,
                yui_rects,
            )
            matched_el = _find_matching_uia_element(step, elements)
            bounds = await asyncio.to_thread(get_primary_monitor_bounds)

            if matched_el is not None:
                px, py = int(matched_el["center"][0]), int(matched_el["center"][1])
            elif step.get("rel_x") is not None and step.get("rel_y") is not None:
                rect = await asyncio.to_thread(_get_foreground_window_rect) or (
                    bounds[0],
                    bounds[1],
                    bounds[0] + bounds[2],
                    bounds[1] + bounds[3],
                )
                rw = max(1, rect[2] - rect[0])
                rh = max(1, rect[3] - rect[1])
                px = rect[0] + int(round(float(step["rel_x"]) * rw))
                py = rect[1] + int(round(float(step["rel_y"]) * rh))
            else:
                return {
                    "status": "fallback_to_vision",
                    "reason": f"Element '{target_label}' not found at step {idx}",
                }

            if is_point_in_yui_window(px, py, yui_rects):
                return {
                    "status": "fallback_to_vision",
                    "reason": "Blocked: replay target fell inside Yui's own window",
                }

            args = {
                "px": px,
                "py": py,
                "clicks": int(step.get("clicks", 1) or 1),
                "button": str(step.get("button") or "left"),
            }
            if act == "type_into_element":
                args["text"] = rendered_text
                args["press_enter"] = bool(step.get("press_enter", False))
                args["clear_first"] = bool(step.get("clear_first", True))

        elif act == "press_hotkey":
            args = {"keys": list(step.get("keys") or [])}
        elif act == "scroll":
            args = {"amount": int(step.get("amount", -300)), "x_norm": 500, "y_norm": 500}
        elif act == "wait":
            args = {"seconds": min(3.0, max(0.1, float(step.get("wait_after_ms", 500)) / 1000.0))}

        ok, block_reason = validate_ghost_action(
            action=act,
            args=args,
            target_label=target_label,
            active_window_title=active_title,
        )
        if not ok:
            return {
                "status": "blocked_by_safety",
                "summary": f"{block_reason} Ready for you to review and click manually.",
                "steps_executed": idx - 1,
                "steps": replayed,
            }

        bounds = await asyncio.to_thread(get_primary_monitor_bounds)
        outcome = await asyncio.to_thread(agent._execute_primitive, act, args, bounds)
        replayed.append({"step": idx, "action": act, "target": target_label, "outcome": outcome})

        wait_s = max(0.05, min(2.0, float(step.get("wait_after_ms", 180)) / 1000.0))
        await asyncio.sleep(wait_s)

    # Increment success counter cleanly
    items = load_playbooks(path)
    for item in items:
        if item.get("id") == playbook.get("id"):
            item["success_count"] = int(item.get("success_count", 0)) + 1
            save_playbooks(items, path)
            break

    return {
        "status": "completed",
        "summary": f"Replayed '{playbook.get('name')}' ({len(replayed)} steps).",
        "replayed_playbook": playbook.get("id"),
        "source": "playbook_replay",
        "steps_executed": len(replayed),
        "steps": replayed,
    }


async def _tool_list_playbooks() -> dict[str, Any]:
    pbs = list_playbooks()
    return {
        "count": len(pbs),
        "playbooks": [
            {
                "id": p.get("id"),
                "name": p.get("name"),
                "source": p.get("source"),
                "steps": len(p.get("steps") or []),
                "success_count": p.get("success_count", 0),
                "triggers": p.get("trigger_examples") or [],
            }
            for p in pbs
        ],
    }


def register_playbook_tools(registry: ToolRegistry) -> None:
    registry.register(ToolDefinition(
        name="start_ghost_training",
        description="Watch the user's mouse clicks and keystrokes to learn a reusable desktop workflow playbook (Esc finishes recording).",
        parameters={
            "properties": {
                "name": {"type": "string", "description": "Short skill name (e.g. 'Search YouTube')"},
                "description": {"type": "string", "description": "What this workflow does"},
                "sample_param": {"type": "string", "description": "Optional sample text to parameterize as {{query}}"},
            },
            "required": ["name"],
        },
        tier=TIER_AUTO,
        handler=start_ghost_training,
        category="ghost_hands",
    ))
    registry.register(ToolDefinition(
        name="stop_ghost_training",
        description="Stop 'Watch Me Do It' recording and save the learned desktop playbook.",
        parameters={"properties": {}, "required": []},
        tier=TIER_AUTO,
        handler=stop_ghost_training,
        category="ghost_hands",
    ))
    registry.register(ToolDefinition(
        name="list_ghost_playbooks",
        description="List all taught and auto-learned Ghost Hands playbooks.",
        parameters={"properties": {}, "required": []},
        tier=TIER_AUTO,
        handler=_tool_list_playbooks,
        category="ghost_hands",
    ))
