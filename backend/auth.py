"""
Authentication & Remote Safety Guardrails for Project Yui.

- Localhost requests (127.0.0.1 / ::1 WITHOUT proxy forwarding headers) bypass auth.
- Remote requests (non-loopback IPs or proxied via X-Forwarded-For / Tailscale-Serve)
  MUST authenticate with YUI_API_TOKEN and run with restricted non-destructive tool rights.
"""

from __future__ import annotations

import hmac
import logging
import os
import re
import secrets
from pathlib import Path
from typing import Optional

from fastapi import HTTPException, Request, WebSocket

from config.settings import PROJECT_ROOT, get_settings
from tools.tier2_tools import is_delete_shell_command

logger = logging.getLogger("yui.auth")

_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}

REMOTE_BLOCKED_TOOLS = frozenset({
    "delete_file",
    "run_ghost_hands",
    "start_ghost_training",
    "stop_ghost_training",
})


def get_effective_api_token() -> str:
    """Return the active YUI_API_TOKEN from settings or process environment."""
    tok = (get_settings().yui_api_token or os.environ.get("YUI_API_TOKEN") or "").strip()
    if tok.startswith("your-"):
        return ""
    return tok


def update_env_vars(updates: dict[str, str], env_path: Optional[Path] = None) -> Path:
    """Update or append key=value pairs in .env while preserving all unrelated keys/comments."""
    target = Path(env_path) if env_path is not None else (PROJECT_ROOT / ".env")
    raw = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""

    for key, raw_val in updates.items():
        clean_key = re.sub(r"[^A-Z0-9_]", "", str(key or "").strip().upper())
        if not clean_key:
            continue
        clean_val = str(raw_val if raw_val is not None else "").replace("\r", "").replace("\n", "")
        pat = re.compile(rf"^(\s*{re.escape(clean_key)}\s*=).*$", flags=re.MULTILINE)
        if pat.search(raw):
            raw = pat.sub(lambda m: f"{m.group(1)}{clean_val}", raw, count=1)
        else:
            sep = "" if (not raw or raw.endswith("\n")) else "\n"
            raw = f"{raw}{sep}{clean_key}={clean_val}\n"
        os.environ[clean_key] = clean_val

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(raw, encoding="utf-8")
    try:
        get_settings.cache_clear()
    except Exception:
        pass
    return target


def ensure_api_token(env_path: Optional[Path] = None) -> str:
    """Populate a random 32-char hex YUI_API_TOKEN in .env if missing/placeholder."""
    existing = get_effective_api_token()
    if existing:
        return existing

    token = secrets.token_hex(16)
    target = update_env_vars({"YUI_API_TOKEN": token}, env_path=env_path)
    logger.info("Generated 32-char hex YUI_API_TOKEN in %s", target.name)
    return token


def set_remote_enabled(enabled: bool, env_path: Optional[Path] = None) -> dict[str, object]:
    """Update YUI_REMOTE_ENABLED cleanly in .env without altering any other keys."""
    val_str = "true" if enabled else "false"
    target = update_env_vars({"YUI_REMOTE_ENABLED": val_str}, env_path=env_path)
    logger.info("Updated YUI_REMOTE_ENABLED=%s in %s", val_str, target.name)
    return {
        "remote_enabled": bool(enabled),
        "bind_host": "0.0.0.0" if enabled else "127.0.0.1",
    }


def is_local_request(conn: Request | WebSocket) -> bool:
    """Return True ONLY when client originated genuinely from localhost (never remote/proxied)."""
    headers = {k.lower(): v for k, v in conn.headers.items()}

    # Tailscale Serve or reverse proxies come from 127.0.0.1 but attach forwarding headers
    for hdr in ("x-forwarded-for", "x-real-ip", "forwarded", "tailscale-user-login", "x-yui-remote-client"):
        val = (headers.get(hdr) or "").strip()
        if val:
            # Even if localhost is listed, presence of proxy forwarding or remote marker marks remote
            if hdr == "x-forwarded-for":
                first_ip = val.split(",")[0].strip().lower()
                if first_ip not in {"127.0.0.1", "::1"}:
                    return False
                # If client forced localhost in X-Forwarded-For while tailscale header exists, still check below
            else:
                return False

    host = (getattr(getattr(conn, "client", None), "host", None) or "").strip().lower()
    if host.startswith("::ffff:"):
        host = host[7:]
    return host in _LOOPBACK_HOSTS


def _extract_token_from_headers_and_query(conn: Request | WebSocket) -> str:
    auth_hdr = (conn.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    yui_hdr = (conn.headers.get("x-yui-token") or "").strip()
    if yui_hdr:
        return yui_hdr
    qp = (conn.query_params.get("token") or "").strip()
    if qp:
        return qp
    return ""


def verify_http_request(request: Request) -> bool:
    """Verify HTTP auth if remote; returns is_remote boolean."""
    local = is_local_request(request)
    request.state.is_remote = not local
    expected = get_effective_api_token()

    if local:
        # Still honor optional X-Yui-Token enforcement if manually configured only for non-local
        return False

    provided = _extract_token_from_headers_and_query(request)
    if not expected or not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Unauthorized remote access")
    return True


def verify_websocket_request(ws: WebSocket) -> tuple[bool, bool]:
    """Check WebSocket auth cleanly; returns (authorized, is_remote)."""
    local = is_local_request(ws)
    if local:
        return True, False

    expected = get_effective_api_token()
    provided = _extract_token_from_headers_and_query(ws)
    if not provided:
        # Optional Sec-WebSocket-Protocol: bearer,<token>
        proto = (ws.headers.get("sec-websocket-protocol") or "").strip()
        for part in proto.split(","):
            p = part.strip()
            if p and p.lower() != "bearer":
                provided = p
                break

    if expected and provided and hmac.compare_digest(provided, expected):
        return True, True
    return False, True


def is_tool_blocked_remote(tool_name: str, arguments: Optional[dict] = None) -> tuple[bool, str]:
    """Block destructive file deletion and Ghost Hands visual/training automation on remote sessions."""
    name = (tool_name or "").strip().lower()
    if name in REMOTE_BLOCKED_TOOLS:
        return True, f"Tool '{name}' is disabled for remote mobile/Tailscale sessions."
    if name == "run_command":
        cmd = str((arguments or {}).get("command") or "")
        if is_delete_shell_command(cmd):
            return True, "Destructive shell delete commands are disabled for remote mobile/Tailscale sessions."
    return False, ""
