"""
Tier-1 (read-only) tools — auto-allowed, no confirmation required.
"""

from __future__ import annotations

import base64
import datetime
import io
import logging
import os
import subprocess
from pathlib import Path
from typing import Any

import mss
import psutil
from PIL import Image

from config.constants import TIER_AUTO
from config.settings import get_settings
from tools.registry import ToolDefinition, ToolRegistry

logger = logging.getLogger("yui.tools")

WHITELISTED_EXTENSIONS = {
    ".py", ".txt", ".md", ".json", ".yaml", ".toml",
    ".js", ".ts", ".html", ".css",
}


# ── Helpers ─────────────────────────────────────────────────────────

def _workspace_root() -> Path:
    return Path(get_settings().yui_workspace_root).resolve()


def _assert_within_workspace(path: str | Path) -> Path:
    """Resolve *path* and ensure it lives under the workspace root."""
    resolved = Path(path).resolve()
    root = _workspace_root()
    if not str(resolved).startswith(str(root)):
        raise PermissionError(
            f"Path '{resolved}' is outside the workspace root '{root}'"
        )
    return resolved


# ── Tool handlers ───────────────────────────────────────────────────

async def get_active_window() -> dict[str, Any]:
    """Return the title and process name of the foreground window."""
    import win32gui
    import win32process

    hwnd = win32gui.GetForegroundWindow()
    title = win32gui.GetWindowText(hwnd)
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    try:
        proc = psutil.Process(pid)
        process_name = proc.name()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        process_name = "unknown"
    return {"title": title, "process_name": process_name, "pid": pid}


async def take_screenshot() -> str:
    """Capture the primary monitor and return a base64-encoded PNG."""
    with mss.mss() as sct:
        monitor = sct.monitors[1]  # primary
        raw = sct.grab(monitor)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    # Resize to max 1280px wide
    max_width = 1280
    if img.width > max_width:
        ratio = max_width / img.width
        new_size = (max_width, int(img.height * ratio))
        img = img.resize(new_size, Image.LANCZOS)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


async def get_system_stats() -> dict[str, Any]:
    """Return CPU, RAM, GPU, battery, and disk statistics."""
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    stats: dict[str, Any] = {
        "cpu_percent": psutil.cpu_percent(interval=0.5),
        "ram_used_gb": round(mem.used / (1024 ** 3), 2),
        "ram_total_gb": round(mem.total / (1024 ** 3), 2),
        "ram_percent": mem.percent,
        "disk_used_gb": round(disk.used / (1024 ** 3), 2),
        "disk_total_gb": round(disk.total / (1024 ** 3), 2),
        "disk_percent": disk.percent,
    }

    # Battery (may be absent on desktops)
    battery = psutil.sensors_battery()
    if battery:
        stats["battery_percent"] = battery.percent
        stats["battery_plugged"] = battery.power_plugged
    else:
        stats["battery_percent"] = None

    # GPU utilisation via nvidia-smi (best-effort)
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0:
            parts = result.stdout.strip().split(", ")
            stats["gpu_util_percent"] = int(parts[0])
            stats["gpu_mem_used_mb"] = int(parts[1])
            stats["gpu_mem_total_mb"] = int(parts[2])
    except (FileNotFoundError, subprocess.TimeoutExpired):
        stats["gpu_util_percent"] = None

    return stats


async def search_files(query: str, directory: str | None = None) -> list[dict[str, Any]]:
    """Search filenames and content under the workspace root."""
    root = _workspace_root()
    search_dir = root if directory is None else _assert_within_workspace(directory)

    results: list[dict[str, Any]] = []
    query_lower = query.lower()
    max_results = 50

    for path in search_dir.rglob("*"):
        if len(results) >= max_results:
            break
        if not path.is_file():
            continue
        if path.suffix.lower() not in WHITELISTED_EXTENSIONS:
            continue

        # Filename match
        if query_lower in path.name.lower():
            results.append({"path": str(path), "match_type": "filename", "preview": ""})

        # Content match
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")[:50_000]
            for i, line in enumerate(text.splitlines(), 1):
                if query_lower in line.lower():
                    snippet = line.strip()[:200]
                    results.append({
                        "path": str(path),
                        "match_type": "content",
                        "line": i,
                        "preview": snippet,
                    })
                    break  # one match per file for content
        except OSError:
            continue

    return results


async def read_file(path: str) -> str:
    """Read file content (max 10 KB), must be within workspace root."""
    resolved = _assert_within_workspace(path)
    if not resolved.is_file():
        raise FileNotFoundError(f"'{resolved}' is not a file")
    content = resolved.read_text(encoding="utf-8", errors="ignore")
    max_bytes = 10 * 1024
    if len(content) > max_bytes:
        content = content[:max_bytes] + "\n... [truncated at 10 KB]"
    return content


async def get_datetime() -> dict[str, str]:
    """Current date, time, day of week, timezone."""
    now = datetime.datetime.now().astimezone()
    return {
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "day_of_week": now.strftime("%A"),
        "timezone": str(now.tzinfo),
    }


async def list_directory(path: str) -> list[dict[str, Any]]:
    """List files and folders in a directory (within workspace root)."""
    resolved = _assert_within_workspace(path)
    if not resolved.is_dir():
        raise NotADirectoryError(f"'{resolved}' is not a directory")

    entries: list[dict[str, Any]] = []
    for entry in sorted(resolved.iterdir()):
        entries.append({
            "name": entry.name,
            "type": "directory" if entry.is_dir() else "file",
            "size": entry.stat().st_size if entry.is_file() else None,
        })
    return entries


# ── Registration ────────────────────────────────────────────────────

def register_tier1_tools(registry: ToolRegistry) -> None:
    """Register all tier-1 tools with the given registry."""

    registry.register(ToolDefinition(
        name="get_active_window",
        description="Get the title and process name of the currently active window.",
        parameters={"properties": {}, "required": []},
        tier=TIER_AUTO,
        handler=get_active_window,
        category="system",
    ))

    registry.register(ToolDefinition(
        name="take_screenshot",
        description="Capture a screenshot of the primary monitor (base64 PNG).",
        parameters={"properties": {}, "required": []},
        tier=TIER_AUTO,
        handler=take_screenshot,
        category="system",
    ))

    registry.register(ToolDefinition(
        name="get_system_stats",
        description="Return CPU, RAM, GPU, battery, and disk usage statistics.",
        parameters={"properties": {}, "required": []},
        tier=TIER_AUTO,
        handler=get_system_stats,
        category="system",
    ))

    registry.register(ToolDefinition(
        name="search_files",
        description="Search filenames and file content in the workspace.",
        parameters={
            "properties": {
                "query": {"type": "string", "description": "Search query string"},
                "directory": {"type": "string", "description": "Subdirectory to search (optional, defaults to workspace root)"},
            },
            "required": ["query"],
        },
        tier=TIER_AUTO,
        handler=search_files,
        category="filesystem",
    ))

    registry.register(ToolDefinition(
        name="read_file",
        description="Read the content of a file (max 10 KB, must be within workspace).",
        parameters={
            "properties": {
                "path": {"type": "string", "description": "Path to the file"},
            },
            "required": ["path"],
        },
        tier=TIER_AUTO,
        handler=read_file,
        category="filesystem",
    ))

    registry.register(ToolDefinition(
        name="get_datetime",
        description="Get the current date, time, day of week, and timezone.",
        parameters={"properties": {}, "required": []},
        tier=TIER_AUTO,
        handler=get_datetime,
        category="system",
    ))

    registry.register(ToolDefinition(
        name="list_directory",
        description="List files and folders in a directory within the workspace.",
        parameters={
            "properties": {
                "path": {"type": "string", "description": "Directory path to list"},
            },
            "required": ["path"],
        },
        tier=TIER_AUTO,
        handler=list_directory,
        category="filesystem",
    ))
