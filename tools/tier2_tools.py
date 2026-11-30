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

from config.constants import TIER_CONFIRM
from config.settings import get_settings
from tools.registry import ToolDefinition, ToolRegistry

logger = logging.getLogger("yui.tools")

# ── App-name → executable mapping ──────────────────────────────────

APP_MAP: dict[str, str] = {
    "notepad": "notepad",
    "calculator": "calc",
    "browser": "msedge",
    "terminal": "wt",
    "explorer": "explorer",
    "code": "code",
}


# ── Helpers ─────────────────────────────────────────────────────────

def _workspace_root() -> Path:
    return Path(get_settings().yui_workspace_root).resolve()


def _assert_within_workspace(path: str | Path) -> Path:
    resolved = Path(path).resolve()
    root = _workspace_root()
    if not str(resolved).startswith(str(root)):
        raise PermissionError(
            f"Path '{resolved}' is outside the workspace root '{root}'"
        )
    return resolved


def _data_dir() -> Path:
    d = _workspace_root() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ── Tool handlers ───────────────────────────────────────────────────

async def launch_app(app_name: str) -> dict[str, Any]:
    """Launch an application by common name."""
    executable = APP_MAP.get(app_name.lower(), app_name)
    logger.info("Launching application: %s → %s", app_name, executable)
    try:
        proc = subprocess.Popen(
            executable,
            shell=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return {"launched": executable, "pid": proc.pid}
    except OSError as exc:
        raise RuntimeError(f"Failed to launch '{executable}': {exc}") from exc


async def close_app(process_name: str) -> dict[str, Any]:
    """Close an application by process name (terminates matching processes)."""
    terminated: list[int] = []
    for proc in psutil.process_iter(["name", "pid"]):
        try:
            if proc.info["name"] and proc.info["name"].lower() == process_name.lower():
                proc.terminate()
                terminated.append(proc.info["pid"])
                logger.info("Terminated process %s (PID %d)", process_name, proc.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    if not terminated:
        raise RuntimeError(f"No running process found with name '{process_name}'")
    return {"terminated_pids": terminated, "process_name": process_name}


async def write_file(path: str, content: str) -> dict[str, Any]:
    """Write content to a file within the workspace root."""
    resolved = _assert_within_workspace(path)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(content, encoding="utf-8")
    logger.info("Wrote %d bytes to %s", len(content), resolved)
    return {"path": str(resolved), "bytes_written": len(content)}


async def run_command(command: str) -> dict[str, Any]:
    """Run a PowerShell command (must be on the allowlist)."""
    settings = get_settings()
    allowed = settings.yui_allowed_shell_commands

    # Check whether the command starts with an allowed verb
    cmd_base = command.strip().split()[0] if command.strip() else ""
    if not any(cmd_base.lower() == a.lower() for a in allowed):
        raise PermissionError(
            f"Command '{cmd_base}' is not on the allowed list: {allowed}"
        )

    logger.info("Running shell command: %s", command)
    try:
        proc = await asyncio.create_subprocess_shell(
            f"powershell -NoProfile -Command {command}",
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
        tier=TIER_CONFIRM,
        handler=launch_app,
        category="os_control",
    ))

    registry.register(ToolDefinition(
        name="close_app",
        description="Close (terminate) a running application by its process name.",
        parameters={
            "properties": {
                "process_name": {"type": "string", "description": "Process name to terminate"},
            },
            "required": ["process_name"],
        },
        tier=TIER_CONFIRM,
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
        tier=TIER_CONFIRM,
        handler=write_file,
        category="filesystem",
    ))

    registry.register(ToolDefinition(
        name="run_command",
        description="Run a whitelisted PowerShell command.",
        parameters={
            "properties": {
                "command": {"type": "string", "description": "PowerShell command to execute"},
            },
            "required": ["command"],
        },
        tier=TIER_CONFIRM,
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
        tier=TIER_CONFIRM,
        handler=create_reminder,
        category="productivity",
    ))
