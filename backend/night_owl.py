"""
Night Owl Idle Sweep & Auto-Lock Controller (`backend/night_owl.py`).

Inside the configured night window (default 00:00-08:00), detects genuine user
idle (default >=15 min), defers for fullscreen apps or >=35% GPU load, runs a
20-second cancelable WS/UI countdown, prevents display sleep only during the
sweep, runs the read-only Gmail + WhatsApp sweep, exports `morning_snapshot.json`,
and cleanly locks Windows (`LockWorkStation`) unless user activity resumed.
"""

from __future__ import annotations

import asyncio
import ctypes
import datetime
import logging
import threading
import time
from typing import Any, Callable, Optional

from backend.proactive import ProactiveEngine, _parse_hhmm
from memory.comms_digest import CommsDigestStore

logger = logging.getLogger("yui.night_owl")

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_ES_DISPLAY_REQUIRED = 0x00000002
_DESKTOP_SWITCHDESKTOP = 0x0100


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def get_idle_seconds() -> float:
    """Return seconds elapsed since the last Windows mouse/keyboard input event."""
    try:
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        now_ticks = int(ctypes.windll.kernel32.GetTickCount())
        elapsed_ms = (now_ticks - int(lii.dwTime)) & 0xFFFFFFFF
        return max(0.0, elapsed_ms / 1000.0)
    except Exception:
        return 0.0


def is_workstation_locked() -> bool:
    """Return True when Windows interactive input desktop is locked (Winlogon active)."""
    try:
        user32 = ctypes.windll.user32
        hdesk = user32.OpenInputDesktop(0, False, _DESKTOP_SWITCHDESKTOP)
        if not hdesk:
            return True
        try:
            user32.CloseDesktop(hdesk)
        except Exception:
            pass
        return False
    except Exception:
        return False


def _default_gpu_util() -> Optional[float]:
    try:
        from tools.tier1_tools import get_system_stats
        stats = get_system_stats()
        val = stats.get("gpu_util_percent")
        return float(val) if val is not None else None
    except Exception:
        return None


def _default_is_fullscreen_non_yui() -> bool:
    try:
        import mss
        import win32gui

        fg = int(win32gui.GetForegroundWindow() or 0)
        if not fg or not win32gui.IsWindowVisible(fg):
            return False
        title = (win32gui.GetWindowText(fg) or "").strip()
        low = title.lower()
        if not title or low in {"program manager", "windows input experience", "project yui", "yui summon"}:
            return False

        l, t, r, b = win32gui.GetWindowRect(fg)
        w, h = r - l, b - t
        with mss.mss() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            mw = int(mon.get("width", 1920))
            mh = int(mon.get("height", 1080))
        return w >= (mw - 4) and h >= (mh - 4)
    except Exception:
        return False


def is_user_media_or_gpu_busy(
    gpu_util_fn: Optional[Callable[[], Optional[float]]] = None,
    fullscreen_fn: Optional[Callable[[], bool]] = None,
    gpu_threshold: float = 35.0,
) -> bool:
    """Defer Night Owl when active non-Yui fullscreen window or >=35% GPU utilization is running."""
    fs_check = fullscreen_fn or _default_is_fullscreen_non_yui
    try:
        if fs_check():
            return True
    except Exception:
        pass

    gpu_check = gpu_util_fn or _default_gpu_util
    try:
        util = gpu_check()
        if util is not None and float(util) >= float(gpu_threshold):
            return True
    except Exception:
        pass
    return False


def set_sweep_awake_state(keep_awake: bool) -> bool:
    """Set ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED during sweep, and clear in finally."""
    try:
        flags = (_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED | _ES_DISPLAY_REQUIRED) if keep_awake else _ES_CONTINUOUS
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
        return True
    except Exception:
        return False


def lock_workstation() -> bool:
    """Lock Windows workstation via user32.LockWorkStation."""
    try:
        return bool(ctypes.windll.user32.LockWorkStation())
    except Exception:
        return False


class NightOwlController:
    """Safety-first idle Night Owl comms sweeper and auto-lock controller."""

    def __init__(
        self,
        proactive_engine: Optional[ProactiveEngine] = None,
        digest_store: Optional[CommsDigestStore] = None,
        idle_fn: Optional[Callable[[], float]] = None,
        locked_fn: Optional[Callable[[], bool]] = None,
        busy_fn: Optional[Callable[[], bool]] = None,
        awake_fn: Optional[Callable[[bool], Any]] = None,
        lock_fn: Optional[Callable[[], Any]] = None,
        sweep_fn: Optional[Callable[..., Any]] = None,
        broadcast_fn: Optional[Callable[[dict[str, Any]], Any]] = None,
        sleep_fn: Optional[Callable[[float], Any]] = None,
    ) -> None:
        self.proactive = proactive_engine or ProactiveEngine()
        self.digest_store = digest_store
        self._idle_fn = idle_fn or get_idle_seconds
        self._locked_fn = locked_fn or is_workstation_locked
        self._busy_fn = busy_fn or is_user_media_or_gpu_busy
        self._awake_fn = awake_fn or set_sweep_awake_state
        self._lock_fn = lock_fn or lock_workstation
        self._sweep_fn = sweep_fn
        self._broadcast_fn = broadcast_fn
        self._sleep_fn = sleep_fn or asyncio.sleep
        self._cancel_event = threading.Event()

    def cancel_countdown(self) -> None:
        """Externally cancel an active Night Owl countdown cleanly."""
        self._cancel_event.set()

    def _cycle_date_for(self, now_dt: datetime.datetime, start_s: str, end_s: str) -> str:
        start_min = _parse_hhmm(start_s, 0)
        end_min = _parse_hhmm(end_s, 480)
        cur_min = now_dt.hour * 60 + now_dt.minute
        if start_min > end_min and cur_min < end_min:
            return (now_dt - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        return now_dt.strftime("%Y-%m-%d")

    def is_within_window(self, now_dt: Optional[datetime.datetime] = None) -> bool:
        dt = now_dt or datetime.datetime.now()
        cfg = self.proactive.get_config()
        start_min = _parse_hhmm(str(cfg.get("night_owl_window_start") or "00:00"), 0)
        end_min = _parse_hhmm(str(cfg.get("night_owl_window_end") or "08:00"), 480)
        cur_min = dt.hour * 60 + dt.minute
        if start_min == end_min:
            return True
        if start_min < end_min:
            return start_min <= cur_min < end_min
        return cur_min >= start_min or cur_min < end_min

    def should_trigger(self, now_dt: Optional[datetime.datetime] = None) -> tuple[bool, str]:
        dt = now_dt or datetime.datetime.now()
        cfg = self.proactive.get_config()
        if not bool(cfg.get("night_owl_enabled", True)):
            return False, "disabled"
        if not self.is_within_window(dt):
            return False, "outside_window"

        cycle_date = self._cycle_date_for(
            dt,
            str(cfg.get("night_owl_window_start") or "00:00"),
            str(cfg.get("night_owl_window_end") or "08:00"),
        )
        st = self.proactive.get_state()
        if str(st.get("night_owl_last_run_date") or "") == cycle_date:
            return False, "already_ran_tonight"

        if bool(self._locked_fn()):
            return False, "already_locked"
        if bool(self._busy_fn()):
            return False, "fullscreen_or_gpu_busy"

        idle_req_s = max(1, int(cfg.get("night_owl_idle_minutes", 15) or 15)) * 60.0
        idle_s = float(self._idle_fn())
        if idle_s < idle_req_s:
            return False, f"idle_{idle_s:.0f}s_below_{idle_req_s:.0f}s"

        return True, cycle_date

    async def _emit(self, payload: dict[str, Any]) -> None:
        if self._broadcast_fn is None:
            return
        try:
            res = self._broadcast_fn(payload)
            if asyncio.iscoroutine(res):
                await res
        except Exception:
            pass

    async def maybe_run_night_owl(
        self,
        now_dt: Optional[datetime.datetime] = None,
        now_ts: Optional[float] = None,
        countdown_seconds: int = 20,
    ) -> dict[str, Any]:
        """Run cancelable countdown -> awake sweep -> snapshot -> workstation lock (never pushes Telegram at night)."""
        from tools.comms_tools import run_comms_sweep

        dt = now_dt or datetime.datetime.now()
        cur_ts = time.time() if now_ts is None else float(now_ts)
        ok, reason = self.should_trigger(now_dt=dt)
        if not ok:
            return {"triggered": False, "reason": reason, "locked": False}

        cycle_date = reason
        cfg = self.proactive.get_config()
        self._cancel_event.clear()

        # 20s cancelable countdown
        total_secs = max(0, int(countdown_seconds))
        for rem in range(total_secs, 0, -1):
            if self._cancel_event.is_set() or float(self._idle_fn()) < 5.0:
                await self._emit({"type": "night_owl_countdown", "active": False, "cancelled": True})
                return {"triggered": False, "reason": "cancelled_by_user_activity", "locked": False}

            await self._emit({
                "type": "night_owl_countdown",
                "active": True,
                "cancelled": False,
                "seconds_remaining": rem,
                "message": f"Night Owl sweep & lock in {rem}s — move mouse or press a key to cancel",
            })
            sleep_res = self._sleep_fn(1.0)
            if asyncio.iscoroutine(sleep_res):
                await sleep_res

        if self._cancel_event.is_set() or float(self._idle_fn()) < 5.0:
            await self._emit({"type": "night_owl_countdown", "active": False, "cancelled": True})
            return {"triggered": False, "reason": "cancelled_by_user_activity", "locked": False}

        await self._emit({"type": "night_owl_countdown", "active": False, "cancelled": False})

        sweep_res: dict[str, Any] = {}
        try:
            self._awake_fn(True)
            sweeper = self._sweep_fn or run_comms_sweep
            sweep_kwargs: dict[str, Any] = {
                "include_gmail": True,
                "include_whatsapp": True,
                "trigger_source": "night_owl",
            }
            if self.digest_store is not None:
                sweep_kwargs["digest_store"] = self.digest_store
            res = sweeper(**sweep_kwargs)
            sweep_res = await res if asyncio.iscoroutine(res) else res

            if self.digest_store is not None:
                await asyncio.to_thread(
                    self.digest_store.export_cloud_snapshot,
                    planner_mirror_path=self.proactive.planner_mirror_path,
                )

            self.proactive.update_state({
                "night_owl_last_run_date": cycle_date,
                "night_owl_last_sweep_ts": cur_ts,
                "night_owl_last_run_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "night_owl_last_status": str(sweep_res.get("status") or "ok"),
            })
        finally:
            self._awake_fn(False)

        locked_now = False
        if bool(cfg.get("night_owl_auto_lock", True)):
            if not self._cancel_event.is_set() and float(self._idle_fn()) >= 5.0:
                locked_now = bool(self._lock_fn())
                if locked_now:
                    self.proactive.update_state({
                        "night_owl_last_lock_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    })
                    logger.info("Night Owl sweep complete — workstation locked")
            else:
                logger.info("Night Owl sweep finished, skipping lock because user activity resumed")

        return {
            "triggered": True,
            "cycle_date": cycle_date,
            "sweep": sweep_res,
            "locked": locked_now,
            "telegram_sent": False,
        }
