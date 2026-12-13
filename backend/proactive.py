"""
Quiet Proactive Desk Briefings & Do Not Disturb (DND) Engine for Project Yui.

Reads strictly verified local state:
- Next up to 3 incomplete deadlines from data/planner_mirror.json
- Active reminders from data/reminders.db
- Most recent open thread from data/chat_history.db (session_summaries)
- Hardware alert ONLY if GPU temp >= 82 C or D: drive free space < 15 GB

Never fabricates facts, never drops user names, and honors DND / quiet hours.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from config.settings import PROJECT_ROOT

logger = logging.getLogger("yui.proactive")

_LOCK = threading.Lock()

DEFAULT_PROACTIVE_CONFIG: dict[str, Any] = {
    "briefings_enabled": True,
    "dnd_enabled": False,
    "quiet_hours_start": "01:00",
    "quiet_hours_end": "07:30",
    "min_briefing_interval_hours": 4,
    "morning_briefing_time": "07:30",
    "morning_voice_wakeup": True,
    "night_owl_enabled": True,
    "night_owl_window_start": "00:00",
    "night_owl_window_end": "08:00",
    "night_owl_idle_minutes": 15,
    "night_owl_auto_lock": True,
}


def _parse_hhmm(value: str, fallback_min: int) -> int:
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(value or ""))
    if not m:
        return fallback_min
    hh = max(0, min(23, int(m.group(1))))
    mm = max(0, min(59, int(m.group(2))))
    return hh * 60 + mm


def _default_system_telemetry() -> dict[str, Any]:
    """Safely sample local GPU temperature and D: drive free space in GB."""
    gpu_temp_c: Optional[float] = None
    d_free_gb: Optional[float] = None
    try:
        import psutil
        if Path("D:\\").exists():
            usage = psutil.disk_usage("D:\\")
            d_free_gb = round(usage.free / (1024 ** 3), 2)
    except Exception:
        pass

    try:
        from tools.tier1_tools import _read_nvidia_gpu_stats
        gpu = _read_nvidia_gpu_stats()
        if gpu and gpu.get("gpu_temp_c") is not None:
            gpu_temp_c = float(gpu["gpu_temp_c"])
    except Exception:
        pass

    return {"gpu_temp_c": gpu_temp_c, "d_free_gb": d_free_gb}


class ProactiveEngine:
    """Persisted config/cooldown controller & local desk-briefing builder."""

    def __init__(
        self,
        prefs_path: Optional[Path] = None,
        state_path: Optional[Path] = None,
        planner_mirror_path: Optional[Path] = None,
        reminders_db_path: Optional[Path] = None,
        chat_db_path: Optional[Path] = None,
        telemetry_fn: Optional[Callable[[], dict[str, Any]]] = None,
    ) -> None:
        self.prefs_path = Path(prefs_path) if prefs_path else (PROJECT_ROOT / "data" / "user_prefs.json")
        self.state_path = Path(state_path) if state_path else (PROJECT_ROOT / "data" / "proactive_state.json")
        self.planner_mirror_path = (
            Path(planner_mirror_path) if planner_mirror_path else (PROJECT_ROOT / "data" / "planner_mirror.json")
        )
        self.reminders_db_path = (
            Path(reminders_db_path) if reminders_db_path else (PROJECT_ROOT / "data" / "reminders.db")
        )
        self.chat_db_path = Path(chat_db_path) if chat_db_path else (PROJECT_ROOT / "data" / "chat_history.db")
        self._telemetry_fn = telemetry_fn or _default_system_telemetry

    def _read_json(self, path: Path) -> dict[str, Any]:
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write_json(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    def get_config(self) -> dict[str, Any]:
        with _LOCK:
            prefs = self._read_json(self.prefs_path)
        nested = prefs.get("proactive") if isinstance(prefs.get("proactive"), dict) else {}
        cfg = dict(DEFAULT_PROACTIVE_CONFIG)
        for k in DEFAULT_PROACTIVE_CONFIG:
            if k in nested:
                cfg[k] = nested[k]
            elif k in prefs:
                cfg[k] = prefs[k]
        cfg["briefings_enabled"] = bool(cfg["briefings_enabled"])
        cfg["dnd_enabled"] = bool(cfg["dnd_enabled"])
        cfg["min_briefing_interval_hours"] = max(1, int(cfg.get("min_briefing_interval_hours", 4) or 4))
        cfg["morning_voice_wakeup"] = bool(cfg.get("morning_voice_wakeup", True))
        cfg["night_owl_enabled"] = bool(cfg.get("night_owl_enabled", True))
        cfg["night_owl_auto_lock"] = bool(cfg.get("night_owl_auto_lock", True))
        cfg["night_owl_idle_minutes"] = max(1, min(180, int(cfg.get("night_owl_idle_minutes", 15) or 15)))
        return cfg

    def update_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        with _LOCK:
            prefs = self._read_json(self.prefs_path)
            cfg = dict(DEFAULT_PROACTIVE_CONFIG)
            existing_nested = prefs.get("proactive") if isinstance(prefs.get("proactive"), dict) else {}
            cfg.update({k: existing_nested[k] for k in DEFAULT_PROACTIVE_CONFIG if k in existing_nested})

            bool_keys = {"briefings_enabled", "dnd_enabled", "morning_voice_wakeup", "night_owl_enabled", "night_owl_auto_lock"}
            for k in DEFAULT_PROACTIVE_CONFIG:
                if k in updates and updates[k] is not None:
                    if k in bool_keys:
                        cfg[k] = bool(updates[k])
                    elif k == "min_briefing_interval_hours":
                        cfg[k] = max(1, min(48, int(updates[k])))
                    elif k == "night_owl_idle_minutes":
                        cfg[k] = max(1, min(180, int(updates[k])))
                    else:
                        cfg[k] = str(updates[k]).strip()

            prefs["proactive"] = cfg
            self._write_json(self.prefs_path, prefs)
            return dict(cfg)

    def get_state(self) -> dict[str, Any]:
        with _LOCK:
            return self._read_json(self.state_path)

    def update_state(self, updates: dict[str, Any]) -> dict[str, Any]:
        with _LOCK:
            st = self._read_json(self.state_path)
            st.update(updates)
            self._write_json(self.state_path, st)
            return st

    def is_quiet_hours(self, now_dt: Optional[datetime] = None) -> bool:
        cfg = self.get_config()
        dt = now_dt or datetime.now()
        cur_min = dt.hour * 60 + dt.minute
        start_min = _parse_hhmm(cfg["quiet_hours_start"], 60)      # default 01:00
        end_min = _parse_hhmm(cfg["quiet_hours_end"], 450)         # default 07:30

        if start_min == end_min:
            return False
        if start_min < end_min:
            return start_min <= cur_min < end_min
        # Wraps past midnight (e.g., 23:00 -> 07:30)
        return cur_min >= start_min or cur_min < end_min

    def is_suppressed(self, now_dt: Optional[datetime] = None) -> bool:
        cfg = self.get_config()
        return bool(cfg["dnd_enabled"]) or self.is_quiet_hours(now_dt=now_dt)

    def build_desk_briefing(self) -> dict[str, Any]:
        """Compile a verified, zero-hallucination desk briefing without name-dropping."""
        deadlines: list[dict[str, Any]] = []
        if self.planner_mirror_path.is_file():
            try:
                mdata = json.loads(self.planner_mirror_path.read_text(encoding="utf-8"))
                quests = [
                    q for q in (mdata.get("quests") or [])
                    if isinstance(q, dict)
                    and str(q.get("status") or "").lower() != "done"
                    and not bool(q.get("completed"))
                ]
                quests.sort(key=lambda q: str(q.get("due") or q.get("dueDate") or "9999-12-31"))
                for q in quests[:3]:
                    deadlines.append({
                        "title": str(q.get("title") or "Untitled task"),
                        "subject": str(q.get("subject") or q.get("subj") or ""),
                        "due": str(q.get("due") or q.get("dueDate") or ""),
                        "category": str(q.get("category") or "assignment"),
                    })
            except Exception:
                logger.debug("Briefing planner mirror read skipped", exc_info=True)

        reminders: list[dict[str, Any]] = []
        if self.reminders_db_path.is_file():
            try:
                from memory.reminders import ReminderStore
                rs = ReminderStore(db_path=self.reminders_db_path)
                for r in rs.list_reminders(include_completed=False)[:5]:
                    reminders.append({
                        "id": r.get("id"),
                        "title": str(r.get("title") or ""),
                        "trigger_at": str(r.get("trigger_at") or ""),
                    })
            except Exception:
                logger.debug("Briefing reminders read skipped", exc_info=True)

        last_thread: Optional[dict[str, Any]] = None
        if self.chat_db_path.is_file():
            try:
                from memory.chat_store import ChatStore
                from memory.session_continuity import is_trivial_idle_thread, sanitize_continuity_text
                cs = ChatStore(db_path=self.chat_db_path)
                try:
                    sums = cs.get_recent_session_summaries(limit=1)
                    if sums:
                        latest = sums[0]
                        open_t = sanitize_continuity_text(str(latest.get("open_threads") or ""))
                        if is_trivial_idle_thread(open_t):
                            open_t = ""
                        topics = sanitize_continuity_text(str(latest.get("last_topics") or ""))
                        summary_clean = sanitize_continuity_text(str(latest.get("summary") or ""))
                        if is_trivial_idle_thread(topics):
                            topics = ""
                        if open_t:
                            last_thread = {
                                "session_id": latest.get("session_id"),
                                "open_threads": open_t,
                                "topics": topics,
                                "summary": summary_clean,
                            }
                finally:
                    cs.close()
            except Exception:
                logger.debug("Briefing session continuity read skipped", exc_info=True)

        alerts: list[str] = []
        telem = self._telemetry_fn() or {}
        gpu_temp = telem.get("gpu_temp_c")
        if gpu_temp is not None and float(gpu_temp) >= 82.0:
            alerts.append(f"High GPU temperature detected: {float(gpu_temp):.0f} C")
        d_free = telem.get("d_free_gb")
        if d_free is not None and float(d_free) < 15.0:
            alerts.append(f"Low disk space on D: drive ({float(d_free):.1f} GB free)")

        headlines: list[str] = []
        if deadlines:
            top = deadlines[0]
            due_part = f" (due {top['due']})" if top["due"] else ""
            headlines.append(f"Next deadline: {top['title']}{due_part}")
        if reminders:
            headlines.append(f"{len(reminders)} active reminder{'s' if len(reminders) != 1 else ''}: {reminders[0]['title']}")
        if last_thread and last_thread.get("open_threads"):
            headlines.append(f"Last session thread: {last_thread['open_threads']}")
        for al in alerts:
            headlines.append(f"Alert: {al}")
        if not headlines:
            headlines.append("Desk clear — no pending deadlines, active reminders, or system alerts.")

        summary_text = " | ".join(headlines)
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "headlines": headlines,
            "deadlines": deadlines,
            "reminders": reminders,
            "last_thread": last_thread,
            "alerts": alerts,
            "summary_text": summary_text,
        }

    def maybe_generate_briefing_on_session_start(
        self,
        now_dt: Optional[datetime] = None,
        now_ts: Optional[float] = None,
    ) -> Optional[dict[str, Any]]:
        """Generate & record a silent desk briefing ONLY when enabled, unmuted by DND/quiet hours, and off cooldown."""
        cfg = self.get_config()
        if not cfg["briefings_enabled"]:
            return None
        if self.is_suppressed(now_dt=now_dt):
            return None

        cur_ts = time.time() if now_ts is None else float(now_ts)
        st = self.get_state()
        last_ts = float(st.get("last_briefing_ts", 0.0) or 0.0)
        cooldown_s = int(cfg["min_briefing_interval_hours"]) * 3600
        if last_ts > 0 and (cur_ts - last_ts) < cooldown_s:
            return None

        briefing = self.build_desk_briefing()
        self.update_state({
            "last_briefing_ts": cur_ts,
            "last_briefing_at": briefing["generated_at"],
        })
        return briefing

    def should_run_morning_wakeup(self, now_dt: Optional[datetime] = None) -> bool:
        """True once per calendar day once `morning_briefing_time` is reached."""
        dt = now_dt or datetime.now()
        today_str = dt.strftime("%Y-%m-%d")
        st = self.get_state()
        if str(st.get("morning_last_sent_date") or "") == today_str:
            return False
        cfg = self.get_config()
        target_min = _parse_hhmm(str(cfg.get("morning_briefing_time") or "07:30"), 450)
        cur_min = dt.hour * 60 + dt.minute
        return cur_min >= target_min

    async def run_morning_wakeup_cycle(
        self,
        *,
        is_locked_fn: Optional[Callable[[], bool]] = None,
        sweep_fn: Optional[Callable[..., Any]] = None,
        telegram_send_fn: Optional[Callable[[str], Any]] = None,
        speak_fn: Optional[Callable[[str], Any]] = None,
        broadcast_fn: Optional[Callable[[dict[str, Any]], Any]] = None,
        digest_store: Any = None,
        now_dt: Optional[datetime] = None,
        now_ts: Optional[float] = None,
    ) -> dict[str, Any]:
        """Run morning Chief-of-Staff delivery cleanly on both locked and unlocked sessions."""
        import asyncio
        from memory.comms_digest import CommsDigestStore
        from tools.comms_tools import format_briefing_text, run_comms_sweep
        from tools.telegram_push import send_telegram_briefing

        dt = now_dt or datetime.now()
        cur_ts = time.time() if now_ts is None else float(now_ts)
        today_str = dt.strftime("%Y-%m-%d")
        cfg = self.get_config()
        st = self.get_state()

        if is_locked_fn is None:
            from backend.night_owl import is_workstation_locked
            locked = bool(is_workstation_locked())
        else:
            locked = bool(is_locked_fn())

        last_no_wa_ts = float(st.get("night_owl_last_sweep_ts", 0.0) or 0.0)
        night_owl_wa_recent = last_no_wa_ts > 0 and (cur_ts - last_no_wa_ts) <= 6 * 3600
        include_whatsapp = (not locked) and (not night_owl_wa_recent)

        sweeper = sweep_fn or run_comms_sweep
        store = digest_store or CommsDigestStore()
        try:
            sweep_kwargs: dict[str, Any] = {
                "include_gmail": True,
                "include_whatsapp": include_whatsapp,
                "trigger_source": "morning_wakeup",
            }
            if digest_store is not None:
                sweep_kwargs["digest_store"] = digest_store
            sweep_res = await sweeper(**sweep_kwargs)

            briefing_data = await asyncio.to_thread(
                store.get_rollover_and_today_briefing,
                today_str=today_str,
                planner_mirror_path=self.planner_mirror_path,
            )
            formatted_text = format_briefing_text(briefing_data)

            # Morning alarm ALWAYS attempts Telegram push regardless of DND/quiet hours
            tg_sender = telegram_send_fn or send_telegram_briefing
            tg_res = tg_sender(formatted_text)
            if asyncio.iscoroutine(tg_res):
                tg_res = await tg_res

            self.update_state({
                "morning_last_sent_date": today_str,
                "morning_last_sent_at": datetime.now(timezone.utc).isoformat(),
                "morning_last_mode": "gmail_only_locked" if locked else ("gmail_plus_cached_night_owl" if night_owl_wa_recent else "full_unlocked"),
            })

            if broadcast_fn is not None:
                br_card = self.build_desk_briefing()
                br_card["summary_text"] = formatted_text
                br_res = broadcast_fn({"type": "briefing_card", "briefing": br_card})
                if asyncio.iscoroutine(br_res):
                    await br_res

            spoke = False
            if (not locked) and bool(cfg.get("morning_voice_wakeup", True)) and not bool(cfg.get("dnd_enabled", False)):
                if speak_fn is not None:
                    spoken_summary = formatted_text.splitlines()[0] + ". " + (
                        f"{len(briefing_data.get('carried_over_from_yesterday') or [])} carried over from yesterday, "
                        f"{len(briefing_data.get('due_soon') or [])} due soon."
                    )
                    s_res = speak_fn(spoken_summary)
                    if asyncio.iscoroutine(s_res):
                        await s_res
                    spoke = True

            return {
                "status": "ok",
                "locked": locked,
                "include_whatsapp": include_whatsapp,
                "night_owl_reused": night_owl_wa_recent,
                "sweep": sweep_res,
                "summary_text": formatted_text,
                "telegram": tg_res,
                "spoke": spoke,
            }
        finally:
            if digest_store is None:
                store.close()
