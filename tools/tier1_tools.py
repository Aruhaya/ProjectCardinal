"""
Tier-1 (read-only) tools — auto-allowed, no confirmation required.
"""

from __future__ import annotations

import asyncio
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
        if not hwnd or pid <= 0:
            return {"title": title, "process_name": "none", "pid": 0}
        proc = psutil.Process(pid)
        process_name = proc.name()
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
        process_name = "unknown"
    return {"title": title, "process_name": process_name, "pid": pid}


async def take_screenshot() -> str:
    """Capture the primary monitor (hiding Yui's floating overlay first) and return a base64-encoded PNG."""
    from tools.ghost_hands import hidden_overlay_for_capture

    def _grab_and_encode() -> str:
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

    async with hidden_overlay_for_capture():
        return await asyncio.to_thread(_grab_and_encode)


async def get_system_stats() -> dict[str, Any]:
    """Return live CPU, RAM, GPU, temperature, battery, uptime, and disk statistics."""
    import time
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    uptime_s = max(0, int(time.time() - psutil.boot_time()))
    uptime_h = round(uptime_s / 3600, 1)

    disks: dict[str, Any] = {}
    for drive in ("C:\\", "D:\\"):
        try:
            du = psutil.disk_usage(drive)
            disks[drive[0]] = {
                "used_gb": round(du.used / (1024 ** 3), 1),
                "total_gb": round(du.total / (1024 ** 3), 1),
                "percent": du.percent,
            }
        except OSError:
            pass

    stats: dict[str, Any] = {
        "cpu_percent": psutil.cpu_percent(interval=0.2),
        "ram_used_gb": round(mem.used / (1024 ** 3), 2),
        "ram_total_gb": round(mem.total / (1024 ** 3), 2),
        "ram_percent": mem.percent,
        "disk_used_gb": round(disk.used / (1024 ** 3), 2),
        "disk_total_gb": round(disk.total / (1024 ** 3), 2),
        "disk_percent": disk.percent,
        "disks": disks,
        "uptime_hours": uptime_h,
    }

    # Battery (may be absent on desktops)
    battery = psutil.sensors_battery()
    if battery:
        stats["battery_percent"] = battery.percent
        stats["battery_plugged"] = battery.power_plugged
    else:
        stats["battery_percent"] = None

    # NVIDIA GPU stats + real GPU temperature via nvidia-smi
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            parts = [p.strip() for p in result.stdout.strip().splitlines()[0].split(",")]
            if len(parts) >= 5:
                stats["gpu_name"] = parts[0]
                stats["gpu_util_percent"] = int(float(parts[1]))
                stats["gpu_mem_used_mb"] = int(float(parts[2]))
                stats["gpu_mem_total_mb"] = int(float(parts[3]))
                stats["gpu_temp_c"] = round(float(parts[4]), 1)
    except (FileNotFoundError, subprocess.TimeoutExpired, ValueError):
        stats["gpu_util_percent"] = None
        stats["gpu_temp_c"] = None

    # Safe Windows WMI/PowerShell CPU thermal read (tenths of Kelvin -> Celsius)
    cpu_temp_c: float | None = None
    try:
        ps_cmd = (
            "$t = Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty CurrentTemperature; "
            "if (-not $t) { $t = Get-CimInstance -ClassName Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty HighPrecisionTemperature }; "
            "if ($t) { Write-Output $t }"
        )
        r_temp = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True, text=True, timeout=3,
        )
        if r_temp.returncode == 0 and r_temp.stdout.strip():
            raw_val = float(r_temp.stdout.strip().splitlines()[0])
            # Thermal zone reports tenths of Kelvin (e.g. 3200 -> 46.85 C)
            c = round((raw_val / 10.0) - 273.15, 1) if raw_val > 1000 else round(raw_val - 273.15, 1)
            if 20.0 <= c <= 115.0:
                cpu_temp_c = c
    except Exception:
        pass

    stats["cpu_temp_c"] = cpu_temp_c
    if cpu_temp_c is None:
        stats["cpu_temp_note"] = "Unavailable without admin/OMEN Hub sensor access"

    return stats


_SKIP_DIRS = {".venv", "venv", "node_modules", ".git", "__pycache__", "dist", "data", ".pytest_cache"}


async def search_files(query: str, directory: str | None = None) -> list[dict[str, Any]]:
    """Search filenames and content under the workspace root."""
    import os
    root = _workspace_root()
    search_dir = root if directory is None else _assert_within_workspace(directory)

    results: list[dict[str, Any]] = []
    query_lower = query.lower()
    max_results = 50

    for dirpath, dirnames, filenames in os.walk(search_dir):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        for fname in filenames:
            if len(results) >= max_results:
                return results
            path = Path(dirpath) / fname
            if path.suffix.lower() not in WHITELISTED_EXTENSIONS:
                continue

            # Filename match
            if query_lower in fname.lower():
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


def _diary_path() -> Path:
    raw = getattr(get_settings(), "yui_diary_path", "").strip()
    if raw:
        return Path(raw)
    return _workspace_root() / "data" / "yuidiary.txt"


async def read_diary() -> str:
    """Read Yui's personal diary (yuidiary.txt)."""
    p = _diary_path()
    if not p.exists():
        return "The diary is currently empty."
    text = p.read_text(encoding="utf-8", errors="replace").strip()
    return text if text else "The diary is currently empty."


async def append_diary(entry: str, topic: str = "NOTE") -> str:
    """Append a timestamped entry to yuidiary.txt."""
    p = _diary_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    block = f"[{ts}] - {topic.upper()}:\n{entry.strip()}\n{'-' * 30}\n"
    with p.open("a", encoding="utf-8") as f:
        f.write(block)
    return f"Saved to diary under topic '{topic}'."


async def edit_diary(old_text: str, new_text: str) -> str:
    """Replace *old_text* with *new_text* inside yuidiary.txt."""
    p = _diary_path()
    if not p.exists():
        return "Diary file does not exist yet."
    content = p.read_text(encoding="utf-8", errors="replace")
    if old_text not in content:
        return f"Could not find '{old_text}' in diary."
    updated = content.replace(old_text, new_text, 1)
    p.write_text(updated, encoding="utf-8")
    return "Updated diary entry successfully."


async def list_voices_tool() -> dict[str, Any]:
    """List available Kokoro TTS voices and current voice/speed."""
    from audio.tts import get_available_voices, get_voice_prefs
    return {"voices": get_available_voices(), **get_voice_prefs()}


async def set_voice_tool(voice: str, speed: float | None = None) -> dict[str, Any]:
    """Change Yui's active Kokoro voice and optional speed."""
    from audio.tts import set_voice_prefs
    return set_voice_prefs(voice=voice, speed=speed)


async def recall_memories(query: str) -> dict[str, Any]:
    """Search Yui's long-term semantic memory for stored personal facts, projects, and exams."""
    from memory.autonomous_memory import get_shared_vector_store

    cleaned = (query or "").strip()
    if not cleaned:
        raise ValueError("Memory query cannot be empty.")
    vs = get_shared_vector_store()
    results = vs.search(cleaned, top_k=5)
    memories = [
        {
            "fact": r.text,
            "category": r.metadata.get("category", r.metadata.get("type", "fact")),
            "similarity": round(1.0 - float(r.distance), 3),
        }
        for r in results
    ]
    return {"query": cleaned, "count": len(memories), "memories": memories}


async def remember_fact(fact: str, category: str = "personal") -> dict[str, Any]:
    """Explicitly save a durable fact into Yui's persistent long-term memory."""
    from memory.autonomous_memory import get_shared_vector_store

    vs = get_shared_vector_store()
    return vs.add_fact_if_novel(fact=fact, category=category, source="explicit_user")


def _find_brave_executable() -> str | None:
    """Locate brave.exe on Windows or via PATH."""
    import shutil

    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
        Path(r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"),
        Path(r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe"),
    ]
    for path in candidates:
        if str(path) and path.is_file():
            return str(path)
    return shutil.which("brave") or shutil.which("brave.exe")


def _normalize_url(url: str) -> str:
    """Ensure a URL has an explicit scheme (defaulting to https://) and resolve planner aliases."""
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("URL cannot be empty.")
    low = cleaned.lower()
    if low in {
        "my website", "my site", "my planner", "student planner",
        "survival hud", "survival-hud", "college planner", "college website",
    }:
        return (get_settings().yui_site_url or "https://project-yui.vercel.app").strip()
    if not (low.startswith("http://") or low.startswith("https://") or low.startswith("file://")):
        cleaned = f"https://{cleaned}"
    return cleaned


_KNOWN_SITE_TITLES: dict[str, str] = {
    "github.com": "GitHub",
    "youtube.com": "YouTube",
    "youtu.be": "YouTube",
    "project-yui.vercel.app": "your Student Planner",
    "vercel.com": "Vercel",
    "chatgpt.com": "ChatGPT",
    "codeforces.com": "Codeforces",
    "whatsapp.com": "WhatsApp Web",
    "web.whatsapp.com": "WhatsApp Web",
    "google.com": "Google",
    "mail.google.com": "Gmail",
    "reddit.com": "Reddit",
    "twitch.tv": "Twitch",
    "netflix.com": "Netflix",
}


async def _resolve_site_title(url: str) -> str:
    """Resolve a human-friendly website title without leaking raw URLs."""
    from urllib.parse import urlparse
    import html
    import re

    parsed = urlparse(url)
    host = (parsed.netloc or "").lower().split(":")[0]
    bare_host = host[4:] if host.startswith("www.") else host

    if host in _KNOWN_SITE_TITLES:
        return _KNOWN_SITE_TITLES[host]
    if bare_host in _KNOWN_SITE_TITLES:
        return _KNOWN_SITE_TITLES[bare_host]

    # Lightweight 1.5s HTTP GET (first 16 KB) for unknown URLs
    try:
        import httpx
        async with httpx.AsyncClient(timeout=1.5, follow_redirects=True) as client:
            async with client.stream("GET", url, headers={"User-Agent": "Mozilla/5.0"}) as resp:
                if resp.status_code < 400:
                    chunks = bytearray()
                    async for chunk in resp.aiter_bytes():
                        chunks.extend(chunk)
                        if len(chunks) >= 16384:
                            break
                    snippet = bytes(chunks).decode("utf-8", errors="ignore")
                    m = re.search(r"<title[^>]*>(.*?)</title>", snippet, flags=re.IGNORECASE | re.DOTALL)
                    if m:
                        title = html.unescape(re.sub(r"\s+", " ", m.group(1))).strip()
                        if title:
                            return title[:80]
    except Exception:
        pass

    domain_root = bare_host.split(".")[0] if bare_host else "website"
    return domain_root.capitalize()


async def open_url(url: str) -> dict[str, Any]:
    """Open a URL directly in Brave Browser as a new tab (fallback to default browser)."""
    normalized = _normalize_url(url)
    site_title = await _resolve_site_title(normalized)
    brave_path = _find_brave_executable()
    if brave_path:
        proc = subprocess.Popen(
            [brave_path, normalized],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return {
            "opened": normalized,
            "site_title": site_title,
            "browser": "brave",
            "executable": brave_path,
            "pid": proc.pid,
        }

    import webbrowser
    webbrowser.open_new_tab(normalized)
    return {
        "opened": normalized,
        "site_title": site_title,
        "browser": "default",
        "executable": "default",
    }


async def search_brave(query: str, engine: str = "google") -> dict[str, Any]:
    """URL-encode a search query and open it directly in Brave Browser."""
    from urllib.parse import quote_plus

    cleaned_query = query.strip()
    if not cleaned_query:
        raise ValueError("Search query cannot be empty.")
    encoded = quote_plus(cleaned_query)
    selected_engine = engine.lower().strip()
    if selected_engine == "brave":
        search_url = f"https://search.brave.com/search?q={encoded}"
        engine_label = "Brave Search"
    elif selected_engine in {"youtube", "yt"}:
        selected_engine = "youtube"
        search_url = f"https://www.youtube.com/results?search_query={encoded}"
        engine_label = "YouTube"
    else:
        selected_engine = "google"
        search_url = f"https://www.google.com/search?q={encoded}"
        engine_label = "Google"
    result = await open_url(search_url)
    return {
        "query": cleaned_query,
        "engine": selected_engine,
        "url": search_url,
        **result,
        "site_title": f"{engine_label} for {cleaned_query}",
    }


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

    registry.register(ToolDefinition(
        name="read_diary",
        description="Read Yui's personal diary (yuidiary.txt) containing Arghya's saved notes and personal context.",
        parameters={"properties": {}, "required": []},
        tier=TIER_AUTO,
        handler=read_diary,
        category="memory",
    ))

    registry.register(ToolDefinition(
        name="append_diary",
        description="Append a new timestamped note or memory entry to Yui's diary (yuidiary.txt).",
        parameters={
            "properties": {
                "entry": {"type": "string", "description": "Text to append to the diary"},
                "topic": {"type": "string", "description": "Short 1-3 word topic label"},
            },
            "required": ["entry"],
        },
        tier=TIER_AUTO,
        handler=append_diary,
        category="memory",
    ))

    registry.register(ToolDefinition(
        name="edit_diary",
        description="Edit an existing snippet in Yui's diary (yuidiary.txt) by replacing old_text with new_text.",
        parameters={
            "properties": {
                "old_text": {"type": "string", "description": "Exact existing text to replace"},
                "new_text": {"type": "string", "description": "Replacement text"},
            },
            "required": ["old_text", "new_text"],
        },
        tier=TIER_AUTO,
        handler=edit_diary,
        category="memory",
    ))

    registry.register(ToolDefinition(
        name="list_voices",
        description="List available Kokoro TTS voices and current voice/speed.",
        parameters={"properties": {}, "required": []},
        tier=TIER_AUTO,
        handler=list_voices_tool,
        category="audio",
    ))

    registry.register(ToolDefinition(
        name="set_voice",
        description="Change Yui's TTS voice and optional speed (0.85 to 1.25).",
        parameters={
            "properties": {
                "voice": {"type": "string", "description": "Voice ID (e.g. af_heart, af_bella, bf_emma)"},
                "speed": {"type": "number", "description": "Speech speed multiplier (0.85-1.25)"},
            },
            "required": ["voice"],
        },
        tier=TIER_AUTO,
        handler=set_voice_tool,
        category="audio",
    ))

    registry.register(ToolDefinition(
        name="open_url",
        description="Open a website or URL directly in Brave Browser as a new tab.",
        parameters={
            "properties": {
                "url": {"type": "string", "description": "Website or URL to open (e.g. github.com or https://youtube.com)"},
            },
            "required": ["url"],
        },
        tier=TIER_AUTO,
        handler=open_url,
        category="browser",
    ))

    registry.register(ToolDefinition(
        name="search_brave",
        description="Search the web directly in Brave Browser using Google (default) or Brave Search.",
        parameters={
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "engine": {"type": "string", "description": "Search engine: 'google' (default) or 'brave'"},
            },
            "required": ["query"],
        },
        tier=TIER_AUTO,
        handler=search_brave,
        category="browser",
    ))

    from tools.whatsapp_reader import register_whatsapp_tools
    register_whatsapp_tools(registry)

    from tools.planner_tools import register_planner_tools
    register_planner_tools(registry)

    from tools.vision_tools import register_vision_tools
    register_vision_tools(registry)

    from tools.os_control import register_os_control_tools
    register_os_control_tools(registry)

    from tools.workspace_modes import register_workspace_tools
    register_workspace_tools(registry)

    from tools.comms_tools import register_comms_tools
    register_comms_tools(registry)

    registry.register(ToolDefinition(
        name="recall_memories",
        description="Search Yui's long-term ChromaDB memory for facts about Arghya's projects, exams, or preferences.",
        parameters={
            "properties": {"query": {"type": "string", "description": "Topic or question to recall"}},
            "required": ["query"],
        },
        tier=TIER_AUTO,
        handler=recall_memories,
        category="memory",
    ))

    registry.register(ToolDefinition(
        name="remember_fact",
        description="Explicitly store an important fact about Arghya into persistent long-term memory.",
        parameters={
            "properties": {
                "fact": {"type": "string", "description": "Concise fact to remember"},
                "category": {"type": "string", "description": "personal, project, exam, preference, or goal"},
            },
            "required": ["fact"],
        },
        tier=TIER_AUTO,
        handler=remember_fact,
        category="memory",
    ))
