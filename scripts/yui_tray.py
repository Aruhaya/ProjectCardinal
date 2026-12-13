"""24/7 Windows System Tray Resident for Project Yui (with Watchdog & Companion Controls)."""

from __future__ import annotations

import atexit
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# Guard against pythonw.exe setting sys.stdout/stderr to None
_LOG_DIR = _PROJECT_ROOT / "logs"
_LOG_DIR.mkdir(exist_ok=True)
if sys.stdout is None:
    sys.stdout = open(_LOG_DIR / "tray.log", "a", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(_LOG_DIR / "tray.log", "a", encoding="utf-8")

import httpx
import pystray
from PIL import Image, ImageDraw

from config.settings import PROJECT_ROOT, get_settings

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


class YuiTrayDaemon:
    """Manages Ollama, Uvicorn backend, self-healing Watchdog, Electron UI & tray menu."""

    WATCHDOG_POLL_INTERVAL_S = 15.0
    MAX_RESTARTS_PER_WINDOW = 3
    RESTART_WINDOW_S = 300.0
    BACKOFF_DELAYS = (3.0, 10.0, 30.0)

    def __init__(
        self,
        sleep_fn: Callable[[float], None] = time.sleep,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = get_settings()
        self.backend_proc: subprocess.Popen | None = None
        self.electron_proc: subprocess.Popen | None = None
        self.icon: pystray.Icon | None = None

        self._sleep = sleep_fn
        self._now = time_fn
        self._watchdog_stop = threading.Event()
        self._intentional_stop = threading.Event()
        self._consecutive_health_failures = 0
        self._restart_timestamps: list[float] = []
        self.restart_count = 0
        self.watchdog_tripped = False

    def _local_base_url(self) -> str:
        # Always connect locally via 127.0.0.1 even if server binds 0.0.0.0 for Tailscale/LAN
        host = "127.0.0.1" if self.settings.yui_host in {"0.0.0.0", "::", ""} else self.settings.yui_host
        return f"http://{host}:{self.settings.yui_port}"

    def _bind_host(self) -> str:
        if getattr(self.settings, "yui_remote_enabled", False):
            return "0.0.0.0"
        return self.settings.yui_host or "127.0.0.1"

    def _create_icon_image(self) -> Image.Image:
        img = Image.new("RGBA", (64, 64), (10, 10, 15, 0))
        draw = ImageDraw.Draw(img)
        draw.ellipse((4, 4, 60, 60), fill=(17, 17, 29, 255), outline=(0, 212, 255, 255), width=4)
        draw.ellipse((18, 18, 46, 46), fill=(168, 85, 247, 255))
        draw.ellipse((24, 24, 40, 40), fill=(0, 212, 255, 255))
        return img

    def _log_crash(self, message: str) -> None:
        crash_log = _LOG_DIR / "crashes.log"
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        try:
            with crash_log.open("a", encoding="utf-8") as fh:
                fh.write(f"[{stamp}] [TRAY-WATCHDOG] {message}\n")
        except Exception:
            pass

    def _record_restart_metric(self) -> None:
        state_file = PROJECT_ROOT / "data" / "proactive_state.json"
        try:
            data = json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else {}
            if not isinstance(data, dict):
                data = {}
            data["backend_restart_count"] = int(self.restart_count)
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _check_health_once(self) -> bool:
        try:
            r = httpx.get(f"{self._local_base_url()}/health", timeout=2.0)
            return r.status_code == 200
        except Exception:
            return False

    def ensure_ollama(self) -> None:
        try:
            httpx.get("http://127.0.0.1:11434/api/tags", timeout=2.0)
            return
        except Exception:
            pass
        try:
            subprocess.Popen(
                ["ollama", "serve"],
                creationflags=_CREATE_NO_WINDOW,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(20):
                self._sleep(0.5)
                try:
                    httpx.get("http://127.0.0.1:11434/api/tags", timeout=1.5)
                    return
                except Exception:
                    pass
        except Exception:
            pass

    def _wait_for_health(self, timeout_s: float = 20.0) -> bool:
        """Poll backend /health until HTTP 200 or timeout_s elapses."""
        url = f"{self._local_base_url()}/health"
        deadline = self._now() + timeout_s
        while self._now() < deadline:
            try:
                r = httpx.get(url, timeout=1.5)
                if r.status_code == 200:
                    return True
            except Exception:
                pass
            self._sleep(0.25)
        return False

    def start_backend(self) -> bool:
        if self.backend_proc and self.backend_proc.poll() is None:
            return self._wait_for_health(timeout_s=5.0)
        python_exe = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
        uvicorn_log = open(_LOG_DIR / "uvicorn.log", "a", encoding="utf-8")
        self.backend_proc = subprocess.Popen(
            [
                str(python_exe),
                "-m",
                "uvicorn",
                "backend.main:app",
                "--host",
                self._bind_host(),
                "--port",
                str(self.settings.yui_port),
                "--no-use-colors",
            ],
            cwd=str(PROJECT_ROOT),
            creationflags=_CREATE_NO_WINDOW,
            stdout=uvicorn_log,
            stderr=uvicorn_log,
        )
        ok = self._wait_for_health(timeout_s=20.0)
        if ok:
            self._consecutive_health_failures = 0
        return ok

    def stop_backend(self) -> None:
        proc = self.backend_proc
        self.backend_proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:
            pass

    def run_watchdog_step(self) -> str:
        """Execute a single watchdog tick; returns status tag for diagnostics & unit tests."""
        if self._intentional_stop.is_set() or self.watchdog_tripped:
            return "paused"

        proc_dead = self.backend_proc is not None and self.backend_proc.poll() is not None
        if not proc_dead:
            if self._check_health_once():
                self._consecutive_health_failures = 0
                return "healthy"
            self._consecutive_health_failures += 1
            if self._consecutive_health_failures < 3:
                return f"health_miss_{self._consecutive_health_failures}"

        reason = (
            f"Backend process exited unexpectedly (code={self.backend_proc.poll()})"
            if proc_dead
            else "Backend failed 3 consecutive /health checks"
        )
        self._log_crash(reason)

        now = self._now()
        self._restart_timestamps = [t for t in self._restart_timestamps if (now - t) <= self.RESTART_WINDOW_S]
        if len(self._restart_timestamps) >= self.MAX_RESTARTS_PER_WINDOW:
            self.watchdog_tripped = True
            msg = "Backend auto-restart paused (hit 3 crashes in 5 min). Inspect logs/crashes.log."
            self._log_crash(msg)
            if self.icon is not None:
                try:
                    self.icon.notify(msg, "Project Yui Watchdog")
                except Exception:
                    pass
            return "cap_reached"

        delay = self.BACKOFF_DELAYS[min(len(self._restart_timestamps), len(self.BACKOFF_DELAYS) - 1)]
        self._sleep(delay)

        self.stop_backend()
        restarted = self.start_backend()
        self._restart_timestamps.append(now)
        self.restart_count += 1
        self._consecutive_health_failures = 0
        self._record_restart_metric()
        if restarted and (self.electron_proc is None or self.electron_proc.poll() is not None):
            self.open_window()
        return "restarted" if restarted else "restart_failed"

    def _watchdog_loop(self) -> None:
        rebind_flag = PROJECT_ROOT / "data" / ".rebind_requested"
        last_health_check = self._now()
        while not self._watchdog_stop.is_set():
            self._watchdog_stop.wait(timeout=2.0)
            if self._watchdog_stop.is_set():
                break
            try:
                if rebind_flag.is_file() and not self._intentional_stop.is_set():
                    try:
                        rebind_flag.unlink()
                    except Exception:
                        pass
                    self.settings = get_settings()
                    try:
                        get_settings.cache_clear()
                        self.settings = get_settings()
                    except Exception:
                        pass
                    self.restart_backend()
                    last_health_check = self._now()
                    continue

                if (self._now() - last_health_check) >= self.WATCHDOG_POLL_INTERVAL_S:
                    last_health_check = self._now()
                    self.run_watchdog_step()
            except Exception as exc:
                self._log_crash(f"Watchdog loop error: {exc}")

    def stop_overlay(self) -> None:
        """Terminate the entire Electron overlay process tree cleanly."""
        proc = self.electron_proc
        self.electron_proc = None
        if proc is None:
            return
        pid = proc.pid
        try:
            import psutil

            if psutil.pid_exists(pid):
                parent = psutil.Process(pid)
                children = parent.children(recursive=True)
                for ch in children:
                    try:
                        ch.terminate()
                    except Exception:
                        pass
                try:
                    parent.terminate()
                except Exception:
                    pass
                _, alive = psutil.wait_procs([*children, parent], timeout=2.5)
                for p in alive:
                    try:
                        p.kill()
                    except Exception:
                        pass
        except Exception:
            pass

        if sys.platform == "win32":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    creationflags=_CREATE_NO_WINDOW,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                )
            except Exception:
                pass

    def open_window(self, icon=None, item=None) -> None:
        url = self._local_base_url()
        desktop_dir = PROJECT_ROOT / "desktop"
        electron_exe = desktop_dir / "node_modules" / "electron" / "dist" / "electron.exe"

        self._wait_for_health(timeout_s=20.0)

        if self.electron_proc and self.electron_proc.poll() is None:
            return
        self.electron_proc = None

        electron_log = open(_LOG_DIR / "electron.log", "a", encoding="utf-8")
        env = os.environ.copy()
        env["YUI_UI_URL"] = url

        if electron_exe.exists():
            cmd = [str(electron_exe), str(desktop_dir)]
        else:
            cmd = ["npx.cmd", "electron", "."]

        try:
            self.electron_proc = subprocess.Popen(
                cmd,
                cwd=str(desktop_dir),
                env=env,
                creationflags=_CREATE_NO_WINDOW,
                stdout=electron_log,
                stderr=electron_log,
            )
            return
        except Exception as exc:
            electron_log.write(f"Failed to launch Electron ({cmd}): {exc}\n")
            electron_log.flush()

        candidates = [
            Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", "")) / "Google/Chrome/Application/chrome.exe",
        ]
        browser = next((p for p in candidates if p.exists()), None)
        if browser:
            subprocess.Popen([str(browser), f"--app={url}", "--window-size=460,760"])
        else:
            os.startfile(url)

    def _open_local_route(self, route: str) -> None:
        os.startfile(f"{self._local_base_url()}{route}")

    def open_memory_vault(self, icon=None, item=None) -> None:
        self._open_local_route("/memory")

    def open_routines_studio(self, icon=None, item=None) -> None:
        self._open_local_route("/routines")

    def open_mobile_pairing(self, icon=None, item=None) -> None:
        self._open_local_route("/remote")

    def _is_dnd_enabled(self, item=None) -> bool:
        try:
            from backend.proactive import ProactiveEngine
            return bool(ProactiveEngine().get_config().get("dnd_enabled", False))
        except Exception:
            return False

    def toggle_dnd(self, icon=None, item=None) -> None:
        nxt = not self._is_dnd_enabled()
        url = f"{self._local_base_url()}/api/proactive/config"
        headers = {"X-Yui-Token": self.settings.yui_api_token} if self.settings.yui_api_token else {}
        try:
            httpx.post(url, json={"dnd_enabled": nxt}, headers=headers, timeout=3.0)
        except Exception:
            try:
                from backend.proactive import ProactiveEngine
                ProactiveEngine().update_config({"dnd_enabled": nxt})
            except Exception:
                pass

    def _is_startup_enabled(self, item=None) -> bool:
        try:
            from tools.system_permanence import get_startup_status
            return bool(get_startup_status().get("enabled", False))
        except Exception:
            return False

    def toggle_startup(self, icon=None, item=None) -> None:
        try:
            from tools.system_permanence import get_startup_status, set_startup_enabled
            cur = bool(get_startup_status().get("enabled", False))
            set_startup_enabled(not cur)
        except Exception as exc:
            self._log_crash(f"Toggle Windows startup failed: {exc}")

    def toggle_voice(self, icon=None, item=None) -> None:
        url = f"{self._local_base_url()}/api/voice/toggle"
        headers = {"X-Yui-Token": self.settings.yui_api_token} if self.settings.yui_api_token else {}
        try:
            httpx.post(url, headers=headers, timeout=3.0)
        except Exception:
            pass

    def open_diary(self, icon=None, item=None) -> None:
        diary = Path(self.settings.yui_diary_path)
        if not diary.exists():
            diary.parent.mkdir(parents=True, exist_ok=True)
            diary.write_text("", encoding="utf-8")
        os.startfile(str(diary))

    def open_crash_log(self, icon=None, item=None) -> None:
        log = PROJECT_ROOT / "logs" / "crashes.log"
        if not log.exists():
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("", encoding="utf-8")
        os.startfile(str(log))

    def open_live_log(self, icon=None, item=None) -> None:
        log = PROJECT_ROOT / "logs" / "yui.log"
        if not log.exists():
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("", encoding="utf-8")
        os.startfile(str(log))

    def open_electron_log(self, icon=None, item=None) -> None:
        log = PROJECT_ROOT / "logs" / "electron.log"
        if not log.exists():
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("", encoding="utf-8")
        os.startfile(str(log))

    def restart_backend(self, icon=None, item=None) -> None:
        self._intentional_stop.set()
        try:
            self.watchdog_tripped = False
            self._restart_timestamps.clear()
            try:
                get_settings.cache_clear()
            except Exception:
                pass
            self.settings = get_settings()
            self.stop_backend()
            self.start_backend()
        finally:
            self._intentional_stop.clear()

    def _cleanup_all(self) -> None:
        self._intentional_stop.set()
        self._watchdog_stop.set()
        self.stop_overlay()
        self.stop_backend()

    def quit_yui(self, icon=None, item=None) -> None:
        self._cleanup_all()
        if self.icon:
            self.icon.stop()

    def run(self) -> None:
        atexit.register(self._cleanup_all)

        def _boot():
            self.ensure_ollama()
            self.start_backend()
            self.open_window()
            threading.Thread(target=self._watchdog_loop, daemon=True).start()

        threading.Thread(target=_boot, daemon=True).start()

        menu = pystray.Menu(
            pystray.MenuItem("Open Yui Window", self.open_window, default=True),
            pystray.MenuItem("Open Memory Vault", self.open_memory_vault),
            pystray.MenuItem("Open Routines Studio", self.open_routines_studio),
            pystray.MenuItem("Open Mobile Pairing", self.open_mobile_pairing),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Toggle Voice/Wake-Word", self.toggle_voice),
            pystray.MenuItem("Do Not Disturb", self.toggle_dnd, checked=self._is_dnd_enabled),
            pystray.MenuItem("Launch on Windows Startup", self.toggle_startup, checked=self._is_startup_enabled),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open yuidiary.txt", self.open_diary),
            pystray.MenuItem("Open Live Log", self.open_live_log),
            pystray.MenuItem("Open Electron Log", self.open_electron_log),
            pystray.MenuItem("Open Crash Log", self.open_crash_log),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Restart Backend", self.restart_backend),
            pystray.MenuItem("Quit Yui", self.quit_yui),
        )
        self.icon = pystray.Icon(
            "project-yui",
            self._create_icon_image(),
            "Project Yui (24/7 Resident)",
            menu,
        )
        self.icon.run()


if __name__ == "__main__":
    YuiTrayDaemon().run()
