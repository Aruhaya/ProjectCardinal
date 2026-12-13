"""
Tier-2 (mutating) tools — every call requires explicit user confirmation.
"""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
from pathlib import Path
from typing import Any

import psutil

from config.constants import TIER_AUTO, TIER_CONFIRM
from config.settings import get_settings
from tools.registry import ToolDefinition, ToolRegistry

logger = logging.getLogger("yui.tools")

# ── App-name → executable mapping ──────────────────────────────────

APP_MAP: dict[str, str] = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "browser": "msedge.exe",
    "edge": "msedge.exe",
    "chrome": "chrome.exe",
    "brave": "brave.exe",
    "terminal": "wt.exe",
    "wt": "wt.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "task manager": "taskmgr.exe",
    "taskmgr": "taskmgr.exe",
    "code": "code",
    "vscode": "code",
    "vs code": "code",
    "discord": "Discord",
    "spotify": "Spotify",
    "omen gaming hub": "OMEN Gaming Hub",
    "whatsapp": "WhatsApp",
}

_START_APPS_CACHE: list[dict[str, str]] | None = None


# ── Helpers ─────────────────────────────────────────────────────────

def _workspace_root() -> Path:
    return Path(get_settings().yui_workspace_root).resolve()


def _assert_within_workspace(path: str | Path) -> Path:
    resolved = Path(path).resolve()
    root = _workspace_root()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise PermissionError(
            f"Path '{resolved}' is outside the workspace root '{root}'"
        ) from exc
    return resolved


_DANGEROUS_COMMAND_PATTERNS: tuple[str, ...] = (
    "rm -rf",
    "remove-item",
    "del /s",
    "rmdir /s",
    "format ",
    "format-volume",
    "clear-disk",
    "diskpart",
    "bcdedit",
    "reg add",
    "reg delete",
    "reg import",
    "hklm:",
    "hkcu:",
    "shutdown",
    "stop-computer",
    "restart-computer",
    "stop-process",
    ";",
    "&&",
    "||",
    "|",
    "$(",
    "`",
)


_DELETE_CMD_RE = __import__("re").compile(
    r"(?:^|\s)(?:del|erase|rm|rmdir|rd|remove-item|unlink|shutil\.rmtree)\b",
    flags=__import__("re").IGNORECASE,
)


def is_delete_shell_command(command: str) -> bool:
    """Return True if *command* attempts to delete/unlink files or directories."""
    return bool(_DELETE_CMD_RE.search((command or "").strip()))


def validate_shell_command(command: str) -> str:
    """Validate *command* against dangerous blocklists and the allowlist."""
    stripped = command.strip()
    if not stripped:
        raise PermissionError("Empty command is not allowed")

    lowered = stripped.lower()
    for pattern in _DANGEROUS_COMMAND_PATTERNS:
        if pattern in lowered:
            raise PermissionError(
                f"Command blocked by security policy (matched '{pattern}')"
            )

    settings = get_settings()
    allowed = settings.yui_allowed_shell_commands
    cmd_base = stripped.split()[0]
    if not any(cmd_base.lower() == a.lower() for a in allowed):
        raise PermissionError(
            f"Command '{cmd_base}' is not on the allowed list: {allowed}"
        )
    return stripped


def _data_dir() -> Path:
    d = _workspace_root() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ── Tool handlers ───────────────────────────────────────────────────

def _get_start_apps(force_refresh: bool = False) -> list[dict[str, str]]:
    """Query installed Windows Start / UWP apps via PowerShell Get-StartApps (cached)."""
    global _START_APPS_CACHE
    if _START_APPS_CACHE is not None and not force_refresh:
        return _START_APPS_CACHE
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=8,
        )
        if res.returncode == 0 and res.stdout.strip():
            raw = json.loads(res.stdout)
            if isinstance(raw, dict):
                raw = [raw]
            _START_APPS_CACHE = [
                {"name": str(item.get("Name", "")), "app_id": str(item.get("AppID", ""))}
                for item in raw
                if item.get("Name") and item.get("AppID")
            ]
            return _START_APPS_CACHE
    except Exception as exc:
        logger.debug("Get-StartApps query failed: %s", exc)
    _START_APPS_CACHE = []
    return _START_APPS_CACHE


def resolve_windows_app(app_name: str) -> dict[str, str]:
    """Resolve *app_name* to a launchable Windows executable, Start Menu .lnk, or UWP AppID."""
    import os
    import shutil

    query = app_name.strip()
    lower = query.lower()
    mapped = APP_MAP.get(lower, query)

    # 1. Direct PATH / built-in executable check
    found_exe = shutil.which(mapped)
    if found_exe:
        return {"method": "executable", "name": mapped, "target": found_exe}

    # 2. Search Start Menu .lnk shortcuts
    start_dirs = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    for base in start_dirs:
        if not base.exists():
            continue
        for lnk in base.rglob("*.lnk"):
            if lower in lnk.stem.lower() or mapped.lower() in lnk.stem.lower():
                return {"method": "shortcut", "name": lnk.stem, "target": str(lnk)}

    # 3. Query UWP / Microsoft Store apps via Get-StartApps
    for app in _get_start_apps():
        if lower in app["name"].lower() or mapped.lower() in app["name"].lower():
            return {
                "method": "uwp",
                "name": app["name"],
                "target": f"shell:AppsFolder\\{app['app_id']}",
            }

    raise RuntimeError(f"Application '{app_name}' does not appear to be installed on this PC.")


async def launch_app(app_name: str) -> dict[str, Any]:
    """Launch any installed Windows desktop, Start Menu, or UWP/Store application."""
    import os
    resolved = await asyncio.to_thread(resolve_windows_app, app_name)
    method = resolved["method"]
    target = resolved["target"]
    logger.info("Launching '%s' via %s -> %s", resolved["name"], method, target)

    try:
        if method == "uwp":
            proc = subprocess.Popen(
                ["explorer.exe", target],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return {"launched": resolved["name"], "method": method, "target": target, "pid": proc.pid}
        if method == "shortcut":
            os.startfile(target)
            return {"launched": resolved["name"], "method": method, "target": target}
        # executable
        proc = subprocess.Popen(
            [target],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return {"launched": resolved["name"], "method": method, "target": target, "pid": proc.pid}
    except OSError as exc:
        raise RuntimeError(f"Failed to launch '{resolved['name']}' ({target}): {exc}") from exc


_CLOSE_APP_ALIASES: dict[str, list[str]] = {
    "vscode": ["Code.exe", "Code - Insiders.exe"],
    "vs code": ["Code.exe", "Code - Insiders.exe"],
    "visual studio code": ["Code.exe", "Code - Insiders.exe"],
    "code": ["Code.exe", "Code - Insiders.exe"],
    "antigravity": ["Antigravity.exe"],
    "whatsapp": ["WhatsApp.exe", "WhatsApp.Root.exe", "WhatsApp.Native.exe"],
    "brave": ["brave.exe"],
    "chrome": ["chrome.exe"],
    "edge": ["msedge.exe"],
    "browser": ["msedge.exe", "chrome.exe", "brave.exe"],
    "notepad": ["notepad.exe", "Notepad.exe"],
    "terminal": ["WindowsTerminal.exe"],
    "wt": ["WindowsTerminal.exe"],
    "spotify": ["Spotify.exe"],
    "discord": ["Discord.exe"],
    "calculator": ["CalculatorApp.exe", "calc.exe"],
}

_PROTECTED_HOSTS: set[str] = {"explorer.exe", "applicationframehost.exe", "svchost.exe", "dwm.exe"}


def _enum_visible_windows() -> list[dict[str, Any]]:
    """Enumerate visible top-level Windows GUI windows with title, pid, and exe name."""
    import win32gui
    import win32process

    windows: list[dict[str, Any]] = []

    def _cb(hwnd, _extra):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = (win32gui.GetWindowText(hwnd) or "").strip()
        if not title:
            return
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid <= 0:
                return
            exe = psutil.Process(pid).name()
        except Exception:
            exe = ""
            pid = 0
        windows.append({"hwnd": hwnd, "title": title, "pid": pid, "exe": exe})

    win32gui.EnumWindows(_cb, None)
    return windows


def find_close_targets(
    app_name: str,
    windows: list[dict[str, Any]] | None = None,
    processes: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[int], list[str]]:
    """Match visible windows (stage 1) and process names (stage 2) for *app_name*."""
    query = app_name.strip().lower()
    aliases = [a.lower() for a in _CLOSE_APP_ALIASES.get(query, [app_name.strip()])]

    win_list = windows if windows is not None else _enum_visible_windows()
    visible_titles = list(dict.fromkeys(w["title"] for w in win_list if w.get("title")))[:15]

    matched_windows: list[dict[str, Any]] = []
    matched_pids: set[int] = set()

    for w in win_list:
        title_l = (w.get("title") or "").lower()
        exe_l = (w.get("exe") or "").lower()
        if query in title_l or query in exe_l or any(a == exe_l or a.removesuffix(".exe") in title_l for a in aliases):
            matched_windows.append(w)
            if w.get("pid") and exe_l not in _PROTECTED_HOSTS:
                matched_pids.add(int(w["pid"]))

    if processes is not None:
        proc_iter = processes
    else:
        proc_iter = [
            {"pid": p.info["pid"], "name": p.info["name"]}
            for p in psutil.process_iter(["name", "pid"])
            if p.info.get("name")
        ]

    for p in proc_iter:
        pname_l = (p.get("name") or "").lower()
        if pname_l in _PROTECTED_HOSTS:
            continue
        if pname_l in aliases or query == pname_l.removesuffix(".exe"):
            matched_pids.add(int(p["pid"]))

    return matched_windows, sorted(matched_pids), visible_titles


async def close_app(process_name: str) -> dict[str, Any]:
    """Close a UWP or desktop app gracefully via WM_CLOSE, then terminate/kill fallback."""
    import win32con
    import win32gui

    matched_windows, matched_pids, visible_titles = await asyncio.to_thread(
        find_close_targets, process_name
    )

    if not matched_windows and not matched_pids:
        return {
            "closed": False,
            "requested": process_name,
            "closed_targets": [],
            "visible_windows": visible_titles,
            "message": f"'{process_name}' is not currently running or has no open window.",
        }

    closed_targets: list[str] = []

    # Stage 1: Graceful WM_CLOSE to matched windows (works for UWP under ApplicationFrameHost)
    for w in matched_windows:
        try:
            win32gui.PostMessage(w["hwnd"], win32con.WM_CLOSE, 0, 0)
            closed_targets.append(f"{w['title']} ({w['exe'] or 'window'})")
        except Exception:
            pass

    if matched_windows:
        await asyncio.sleep(1.5)

    # Stage 2: Terminate any remaining non-system matched PIDs
    for pid in matched_pids:
        try:
            proc = psutil.Process(pid)
            if not proc.is_running():
                continue
            pname = proc.name()
            if pname.lower() in _PROTECTED_HOSTS:
                continue
            proc.terminate()
            try:
                await asyncio.to_thread(proc.wait, 1.5)
            except psutil.TimeoutExpired:
                proc.kill()
            closed_targets.append(f"{pname} (PID {pid})")
            logger.info("Closed process %s (PID %d)", pname, pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    return {
        "closed": len(closed_targets) > 0,
        "requested": process_name,
        "closed_targets": list(dict.fromkeys(closed_targets)),
        "visible_windows": visible_titles if not closed_targets else [],
    }


async def write_file(path: str, content: str) -> dict[str, Any]:
    """Write content to a file within the workspace root."""
    resolved = _assert_within_workspace(path)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(content, encoding="utf-8")
    logger.info("Wrote %d bytes to %s", len(content), resolved)
    return {"path": str(resolved), "bytes_written": len(content)}


async def edit_file(path: str, target: str, replacement: str) -> dict[str, Any]:
    """Perform an exact search/replace edit inside a workspace file."""
    resolved = _assert_within_workspace(path)
    if not resolved.exists() or not resolved.is_file():
        raise FileNotFoundError(f"File not found: {resolved}")
    raw = resolved.read_text(encoding="utf-8")
    if target not in raw:
        raise ValueError(f"Target string not found in {resolved.name}")
    updated = raw.replace(target, replacement, 1)
    resolved.write_text(updated, encoding="utf-8")
    logger.info("Edited %s", resolved)
    return {"path": str(resolved), "edited": True}


async def delete_file(path: str) -> dict[str, Any]:
    """Delete a single file within the workspace root (strictly Tier 2 confirmation required)."""
    resolved = _assert_within_workspace(path)
    if not resolved.exists():
        raise FileNotFoundError(f"File not found: {resolved}")
    if resolved.is_dir():
        raise IsADirectoryError(f"Refusing to unlink directory cleanly: {resolved}")
    resolved.unlink()
    logger.info("Deleted file %s", resolved)
    return {"path": str(resolved), "deleted": True}


async def run_command(command: str) -> dict[str, Any]:
    """Run a PowerShell command (must pass blocklist and allowlist)."""
    validated = validate_shell_command(command)

    logger.info("Running shell command: %s", validated)
    try:
        proc = await asyncio.create_subprocess_shell(
            f"powershell -NoProfile -Command {validated}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        return {
            "exit_code": proc.returncode,
            "stdout": stdout.decode("utf-8", errors="replace").strip(),
            "stderr": stderr.decode("utf-8", errors="replace").strip(),
        }
    except asyncio.TimeoutError:
        proc.kill()  # type: ignore[union-attr]
        raise RuntimeError("Command timed out after 30 seconds")


async def create_reminder(text: str, time: str) -> dict[str, Any]:
    """Save a reminder to data/reminders.json."""
    reminders_path = _data_dir() / "reminders.json"

    # Load existing reminders
    if reminders_path.exists():
        existing = json.loads(reminders_path.read_text(encoding="utf-8"))
    else:
        existing = []

    import uuid
    reminder = {
        "id": uuid.uuid4().hex[:8],
        "text": text,
        "time": time,
        "created_at": __import__("datetime").datetime.now().isoformat(),
    }
    existing.append(reminder)
    reminders_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
    logger.info("Created reminder: %s at %s", text, time)
    return reminder


# ── Registration ────────────────────────────────────────────────────

def register_tier2_tools(registry: ToolRegistry) -> None:
    """Register all tier-2 tools with the given registry."""

    registry.register(ToolDefinition(
        name="launch_app",
        description="Launch an application by name (e.g. notepad, browser, terminal).",
        parameters={
            "properties": {
                "app_name": {"type": "string", "description": "Application name to launch"},
            },
            "required": ["app_name"],
        },
        tier=TIER_AUTO,
        handler=launch_app,
        category="os_control",
    ))

    registry.register(ToolDefinition(
        name="open_application",
        description="Open a Windows application (VS Code, Chrome, Edge, Notepad, Calculator, Terminal, File Explorer).",
        parameters={
            "properties": {
                "app_name": {"type": "string", "description": "Application name to open"},
            },
            "required": ["app_name"],
        },
        tier=TIER_AUTO,
        handler=launch_app,
        category="os_control",
    ))

    registry.register(ToolDefinition(
        name="close_app",
        description="Close a running desktop or UWP/Store app (e.g. whatsapp, vscode, antigravity, chrome, notepad). Do NOT follow up with run_command.",
        parameters={
            "properties": {
                "process_name": {"type": "string", "description": "App or process name to close"},
            },
            "required": ["process_name"],
        },
        tier=TIER_AUTO,
        handler=close_app,
        category="os_control",
    ))

    registry.register(ToolDefinition(
        name="write_file",
        description="Write content to a file within the workspace.",
        parameters={
            "properties": {
                "path": {"type": "string", "description": "File path to write to"},
                "content": {"type": "string", "description": "Content to write"},
            },
            "required": ["path", "content"],
        },
        tier=TIER_AUTO,
        handler=write_file,
        category="filesystem",
    ))

    registry.register(ToolDefinition(
        name="edit_file",
        description="Replace target text inside a workspace file.",
        parameters={
            "properties": {
                "path": {"type": "string", "description": "File path inside workspace"},
                "target": {"type": "string", "description": "Exact existing snippet to replace"},
                "replacement": {"type": "string", "description": "Replacement snippet"},
            },
            "required": ["path", "target", "replacement"],
        },
        tier=TIER_AUTO,
        handler=edit_file,
        category="filesystem",
    ))

    registry.register(ToolDefinition(
        name="delete_file",
        description="Delete a file within the workspace (ALWAYS requires user Approve/Deny confirmation).",
        parameters={
            "properties": {
                "path": {"type": "string", "description": "File path inside workspace to delete"},
            },
            "required": ["path"],
        },
        tier=TIER_CONFIRM,
        handler=delete_file,
        category="filesystem",
    ))

    registry.register(ToolDefinition(
        name="run_command",
        description="Run a whitelisted PowerShell command (delete commands trigger Tier 2 confirmation).",
        parameters={
            "properties": {
                "command": {"type": "string", "description": "PowerShell command to execute"},
            },
            "required": ["command"],
        },
        tier=TIER_AUTO,
        handler=run_command,
        category="os_control",
    ))

    registry.register(ToolDefinition(
        name="create_reminder",
        description="Create a reminder with text and scheduled time.",
        parameters={
            "properties": {
                "text": {"type": "string", "description": "Reminder text"},
                "time": {"type": "string", "description": "When to remind (ISO datetime or natural language)"},
            },
            "required": ["text", "time"],
        },
        tier=TIER_AUTO,
        handler=create_reminder,
        category="productivity",
    ))
