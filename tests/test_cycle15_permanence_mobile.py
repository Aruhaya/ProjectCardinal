"""Cycle 15 verification suite: 24/7 Watchdog, Startup AST, Proactive Briefings/DND, Remote Auth/Guardrails & Tailscale."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import auth as auth_mod
from backend.orchestrator import Orchestrator
from backend.proactive import ProactiveEngine
from backend.routes.api import router as api_router
from backend.routes.ws import router as ws_router
from config.settings import PROJECT_ROOT, get_settings
from memory.chat_store import ChatStore
from memory.reminders import ReminderStore
from scripts.yui_tray import YuiTrayDaemon
from tools import network_tools, system_permanence
from tools.registry import ToolDefinition, ToolRegistry
from config.constants import TIER_AUTO, TIER_CONFIRM


def test_tray_watchdog_exponential_backoff_and_crash_cap(tmp_path, monkeypatch):
    sleeps: list[float] = []
    clock = {"t": 100.0}

    daemon = YuiTrayDaemon(
        sleep_fn=lambda s: sleeps.append(float(s)),
        time_fn=lambda: clock["t"],
    )
    monkeypatch.setattr("scripts.yui_tray._LOG_DIR", tmp_path)
    monkeypatch.setattr(daemon, "_record_restart_metric", lambda: None)
    monkeypatch.setattr(daemon, "stop_backend", lambda: None)
    monkeypatch.setattr(daemon, "start_backend", lambda: True)
    monkeypatch.setattr(daemon, "open_window", lambda *a, **kw: None)

    alerts: list[tuple[str, str]] = []
    daemon.icon = SimpleNamespace(notify=lambda msg, title: alerts.append((title, msg)))

    # Simulate crashed child process 3 times within 5 minutes -> backoff 3s, 10s, 30s, then cap
    daemon.backend_proc = SimpleNamespace(poll=lambda: 1)
    assert daemon.run_watchdog_step() == "restarted"
    clock["t"] += 20.0
    assert daemon.run_watchdog_step() == "restarted"
    clock["t"] += 20.0
    assert daemon.run_watchdog_step() == "restarted"
    assert sleeps == [3.0, 10.0, 30.0]

    # 4th crash inside 300s window hits the safety cap cleanly without restarting
    clock["t"] += 20.0
    assert daemon.run_watchdog_step() == "cap_reached"
    assert daemon.watchdog_tripped is True
    assert len(alerts) == 1
    assert "3 crashes" in alerts[0][1]
    assert (tmp_path / "crashes.log").is_file()

    # After reset + intentional stop pause, watchdog pauses cleanly
    daemon.watchdog_tripped = False
    daemon._intentional_stop.set()
    assert daemon.run_watchdog_step() == "paused"


def test_startup_powershell_scripts_ast_valid_and_status_isolated(tmp_path):
    install_ps = PROJECT_ROOT / "scripts" / "install_startup.ps1"
    uninstall_ps = PROJECT_ROOT / "scripts" / "uninstall_startup.ps1"
    assert install_ps.is_file()
    assert uninstall_ps.is_file()

    # Validate AST syntax strictly without running scripts against Windows Startup
    ps_cmd = (
        "$errs = $null; $toks = $null; "
        f"[void][System.Management.Automation.Language.Parser]::ParseFile('{install_ps}', [ref]$toks, [ref]$errs); "
        "if ($errs.Count -gt 0) { throw $errs[0].Message }; "
        f"[void][System.Management.Automation.Language.Parser]::ParseFile('{uninstall_ps}', [ref]$toks, [ref]$errs); "
        "if ($errs.Count -gt 0) { throw $errs[0].Message }; "
        "Write-Output 'AST_OK'"
    )
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        timeout=15.0,
    )
    assert proc.returncode == 0
    assert "AST_OK" in proc.stdout

    fake_lnk = tmp_path / "ProjectYui.lnk"
    assert system_permanence.get_startup_status(shortcut_path=fake_lnk, check_task_scheduler=False)["enabled"] is False
    fake_lnk.write_bytes(b"lnk")
    st_on = system_permanence.get_startup_status(shortcut_path=fake_lnk, check_task_scheduler=False)
    assert st_on["enabled"] is True
    assert st_on["method"] == "startup_shortcut"


def test_proactive_desk_briefings_dnd_quiet_hours_and_interval(tmp_path):
    prefs_p = tmp_path / "user_prefs.json"
    state_p = tmp_path / "proactive_state.json"
    mirror_p = tmp_path / "planner_mirror.json"
    rem_p = tmp_path / "reminders.db"
    chat_p = tmp_path / "chat_history.db"

    mirror_p.write_text(
        json.dumps({
            "quests": [
                {"title": "Mechanics Truss Assignment", "subject": "mechanics", "due": "2026-12-15", "status": "todo"},
                {"title": "Done Quiz", "subject": "bee", "due": "2026-12-10", "status": "done"},
            ]
        }),
        encoding="utf-8",
    )
    rs = ReminderStore(db_path=rem_p)
    rs.add_reminder("Drink water", 30)

    cs = ChatStore(db_path=chat_p)
    try:
        cs.upsert_session_summary("s1", "2026-12-12T10:00:00Z", "2026-12-12T11:00:00Z", 4, "- Built Vault", "Test Tailscale pairing", "mobile")
    finally:
        cs.close()

    pe = ProactiveEngine(
        prefs_path=prefs_p,
        state_path=state_p,
        planner_mirror_path=mirror_p,
        reminders_db_path=rem_p,
        chat_db_path=chat_p,
        telemetry_fn=lambda: {"gpu_temp_c": 84.0, "d_free_gb": 12.0},
    )

    br = pe.build_desk_briefing()
    assert len(br["deadlines"]) == 1
    assert br["deadlines"][0]["title"] == "Mechanics Truss Assignment"
    assert len(br["reminders"]) == 1
    assert br["last_thread"]["open_threads"] == "Test Tailscale pairing"
    assert len(br["alerts"]) == 2
    assert "arghya" not in br["summary_text"].lower()

    # Quiet hours check (01:00 - 07:30)
    assert pe.is_quiet_hours(datetime(2026, 12, 13, 2, 15)) is True
    assert pe.is_quiet_hours(datetime(2026, 12, 13, 14, 0)) is False

    # Suppressed during quiet hours
    assert pe.maybe_generate_briefing_on_session_start(now_dt=datetime(2026, 12, 13, 2, 15), now_ts=10000.0) is None

    # Allowed outside quiet hours, then gated by 4h cooldown
    day_time = datetime(2026, 12, 13, 14, 0)
    first_br = pe.maybe_generate_briefing_on_session_start(now_dt=day_time, now_ts=10000.0)
    assert first_br is not None
    assert pe.maybe_generate_briefing_on_session_start(now_dt=day_time, now_ts=10000.0 + 3600.0) is None
    assert pe.maybe_generate_briefing_on_session_start(now_dt=day_time, now_ts=10000.0 + 4 * 3600.0 + 5.0) is not None

    # DND suppresses automatic delivery
    pe.update_config({"dnd_enabled": True})
    assert pe.maybe_generate_briefing_on_session_start(now_dt=day_time, now_ts=999999.0) is None


@pytest.mark.asyncio
async def test_remote_auth_ws_4401_token_gen_and_remote_tool_guardrails(tmp_path, monkeypatch):
    # 1. ensure_api_token generates 32-char hex cleanly in isolated .env without modifying custom tokens
    env_file = tmp_path / ".env"
    env_file.write_text("YUI_API_TOKEN=\nGEMINI_API_KEY=demo\n", encoding="utf-8")
    monkeypatch.delenv("YUI_API_TOKEN", raising=False)
    monkeypatch.setattr(auth_mod, "get_settings", lambda: SimpleNamespace(yui_api_token=""))

    generated = auth_mod.ensure_api_token(env_path=env_file)
    assert len(generated) == 32
    assert f"YUI_API_TOKEN={generated}" in env_file.read_text(encoding="utf-8")

    # Test remote auth middleware cleanly against test app
    token_val = "abcdef1234567890abcdef1234567890"
    monkeypatch.setenv("YUI_API_TOKEN", token_val)
    monkeypatch.setattr(auth_mod, "get_effective_api_token", lambda: token_val)

    app = FastAPI()
    app.include_router(api_router)
    app.include_router(ws_router)
    orch = Orchestrator.__new__(Orchestrator)
    orch._active_session_id = "default"
    orch.process_message = lambda **kw: None
    app.state.orchestrator = orch

    with TestClient(app) as client:
        # Localhost passes frictionlessly
        assert client.get("/api/proactive/config").status_code == 200
        r_info_local = client.get("/api/remote/info")
        assert r_info_local.status_code == 200
        assert r_info_local.json()["pair_token"] == token_val

        # Simulated remote request via X-Forwarded-For (Tailscale Serve proxy style)
        remote_hdr = {"X-Forwarded-For": "100.64.0.22"}
        assert client.get("/api/proactive/config", headers=remote_hdr).status_code == 401
        assert client.get(
            "/api/proactive/config",
            headers={**remote_hdr, "Authorization": "Bearer wrong-token"},
        ).status_code == 401
        assert client.get(
            "/api/proactive/config",
            headers={**remote_hdr, "Authorization": f"Bearer {token_val}"},
        ).status_code == 200
        # Pairing secrets remain forbidden even with valid remote token
        assert client.get(
            "/api/remote/info",
            headers={**remote_hdr, "Authorization": f"Bearer {token_val}"},
        ).status_code == 403

        # WebSocket remote auth: unauthenticated rejected with 4401
        with pytest.raises(Exception) as exc_info:
            with client.websocket_connect("/ws", headers=remote_hdr):
                pass
        assert getattr(exc_info.value, "code", None) == 4401

        # WebSocket remote auth with valid ?token= succeeds cleanly
        with client.websocket_connect(f"/ws?token={token_val}", headers=remote_hdr) as ws:
            hello = ws.receive_json()
            assert hello["type"] == "state_change"
            ws.send_json({"type": "ping"})
            assert ws.receive_json()["type"] == "pong"

    # 2. Remote tool execution guardrails
    reg = ToolRegistry()
    calls: list[str] = []

    async def ok_handler(**_kw):
        calls.append("ran")
        return {"ok": True}

    reg.register(ToolDefinition(name="delete_file", description="del", parameters={"properties": {}, "required": []}, tier=TIER_CONFIRM, handler=ok_handler))
    reg.register(ToolDefinition(name="run_ghost_hands", description="gh", parameters={"properties": {}, "required": []}, tier=TIER_AUTO, handler=ok_handler))
    reg.register(ToolDefinition(name="run_command", description="cmd", parameters={"properties": {}, "required": []}, tier=TIER_AUTO, handler=ok_handler))
    reg.register(ToolDefinition(name="get_system_stats", description="stats", parameters={"properties": {}, "required": []}, tier=TIER_AUTO, handler=ok_handler))

    guard_orch = Orchestrator.__new__(Orchestrator)
    guard_orch.tool_registry = reg
    guard_orch.confirmation_gate = None
    guard_orch._pending_confirmations = {}

    res_del = await guard_orch._execute_single_tool("delete_file", {"path": "x"}, [], is_remote=True)
    assert res_del.get("blocked_remote") is True
    res_gh = await guard_orch._execute_single_tool("run_ghost_hands", {"goal": "click"}, [], is_remote=True)
    assert res_gh.get("blocked_remote") is True
    res_cmd = await guard_orch._execute_single_tool("run_command", {"command": "Remove-Item foo.txt"}, [], is_remote=True)
    assert res_cmd.get("blocked_remote") is True
    assert calls == []

    # Allowed remote tools execute normally
    res_stats = await guard_orch._execute_single_tool("get_system_stats", {}, [], is_remote=True)
    assert res_stats == {"ok": True}
    assert calls == ["ran"]


def test_tailscale_json_parser_and_local_qr_svg(monkeypatch):
    sample_ts = json.dumps({
        "BackendState": "Running",
        "Self": {
            "TailscaleIPs": ["100.88.12.5", "fd7a:115c::1"],
            "DNSName": "desk-pc.tail9999.ts.net.",
        },
    })
    parsed = network_tools.parse_tailscale_status_json(sample_ts)
    assert parsed["running"] is True
    assert parsed["tailscale_ip"] == "100.88.12.5"
    assert parsed["tailscale_dns"] == "desk-pc.tail9999.ts.net"

    # Graceful fallback when tailscale CLI is missing
    monkeypatch.setattr(
        network_tools.subprocess,
        "run",
        lambda *a, **kw: (_ for _ in ()).throw(FileNotFoundError("tailscale not found")),
    )
    absent = network_tools.query_tailscale_status()
    assert absent["installed"] is False
    assert absent["running"] is False

    # Local SVG QR generation (zero network calls)
    monkeypatch.setattr(network_tools, "get_effective_api_token", lambda: "abcdef1234567890abcdef1234567890")
    info = network_tools.get_remote_access_info(include_token=True, tailscale_json_override=sample_ts)
    assert info["tailscale_url"] == "https://desk-pc.tail9999.ts.net"
    assert "<svg" in info["pair_qr_svg_tailscale"].lower()
    assert "#token=abcdef1234567890abcdef1234567890" in info["pair_url_tailscale"]
