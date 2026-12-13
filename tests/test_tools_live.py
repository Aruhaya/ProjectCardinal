"""Phase 4: Live Tier-1 read-only tools & Tier-2 security audit tests."""

from __future__ import annotations

import asyncio
import base64
from unittest.mock import AsyncMock, patch

import pytest

from config.constants import TIER_AUTO, TIER_CONFIRM
from tools.confirmation import ConfirmationGate
from tools.registry import ToolRegistry
from tools.tier1_tools import (
    get_active_window,
    get_datetime,
    get_system_stats,
    list_directory,
    read_file,
    register_tier1_tools,
    search_files,
    take_screenshot,
)
from tools.tier2_tools import register_tier2_tools, validate_shell_command


@pytest.mark.asyncio
async def test_tier1_system_stats_live():
    stats = await get_system_stats()
    assert "cpu_percent" in stats
    assert "ram_percent" in stats
    assert stats["ram_total_gb"] > 0
    assert "disk_percent" in stats


@pytest.mark.asyncio
async def test_tier1_active_window_live():
    win = await get_active_window()
    assert "title" in win
    assert "process_name" in win


@pytest.mark.asyncio
async def test_tier1_screenshot_in_memory():
    from mss.exception import ScreenShotError
    try:
        b64_png = await take_screenshot()
    except ScreenShotError:
        pytest.skip("Windows desktop HDC unavailable in locked/non-interactive session")
    assert isinstance(b64_png, str)
    raw = base64.b64decode(b64_png)
    assert len(raw) > 100


@pytest.mark.asyncio
async def test_tier1_file_search_and_read():
    dt = await get_datetime()
    assert "date" in dt and "time" in dt

    listing = await list_directory(".")
    assert len(listing) > 0

    matches = await search_files("Orchestrator")
    assert any("orchestrator.py" in m["path"].lower() for m in matches)

    content = await read_file("config/constants.py")
    assert "TIER_AUTO" in content


@pytest.mark.asyncio
async def test_tier2_blocklist_and_confirmation_flows():
    # Dangerous shell commands must be rejected
    dangerous_cmds = [
        "Get-Date; rm -rf /",
        "Remove-Item -Recurse C:\\Windows",
        "format C:",
        "diskpart",
        "reg add HKLM\\Software\\Test",
        "Get-Process | Stop-Process",
        "shutdown /s /t 0",
        "del /s C:\\temp",
    ]
    for cmd in dangerous_cmds:
        with pytest.raises(PermissionError):
            validate_shell_command(cmd)

    # Whitelisted read-only command passes validation
    assert validate_shell_command("Get-Date") == "Get-Date"

    # Registry + ConfirmationGate: approval, denial, timeout
    registry = ToolRegistry()
    register_tier1_tools(registry)
    register_tier2_tools(registry)

    # Delete tool (Tier 2 confirmation) must not execute without confirmation
    res = await registry.execute("delete_file", {"path": "nonexistent_confirm_check.txt"}, confirmed=False)
    assert res.needs_confirmation is True
    assert res.success is False

    # Mocked approval flow
    mock_handler = AsyncMock(return_value={"terminated_pids": [9999]})
    gate = ConfirmationGate()
    req_id = gate.create_request("close_app", {"process_name": "notepad.exe"}, "Close notepad", handler=mock_handler)
    approved = await gate.confirm(req_id)
    assert approved.success is True
    mock_handler.assert_awaited_once_with(process_name="notepad.exe")

    # Denial flow
    req_id_deny = gate.create_request("write_file", {"path": "x.txt", "content": "hi"}, "Write x.txt", handler=mock_handler)
    denied = await gate.deny(req_id_deny)
    assert denied.success is True
    assert "denied" in str(denied.data).lower()

    # Timeout / expiration flow
    req_id_exp = gate.create_request("launch_app", {"app_name": "notepad"}, "Launch notepad", handler=mock_handler)
    with patch("tools.confirmation.REQUEST_TTL_SECONDS", 0):
        # Force expiration check
        gate._pending[req_id_exp].created_at -= 120
        expired_res = await gate.confirm(req_id_exp)
        assert expired_res.success is False
        assert "expired" in (expired_res.error or "").lower()
