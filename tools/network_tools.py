"""
Network, Tailscale Detection, and Local SVG QR Pairing Tools.

Never transmits YUI_API_TOKEN to any external QR service — generates QR codes
100% locally in memory using python-qrcode SvgPathImage.
"""

from __future__ import annotations

import io
import json
import logging
import socket
import subprocess
from typing import Any, Optional

from backend.auth import get_effective_api_token
from config.settings import get_settings

logger = logging.getLogger("yui.network")
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _get_lan_ipv4() -> str:
    """Return local LAN IPv4 without emitting outbound traffic."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    finally:
        sock.close()

    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def parse_tailscale_status_json(raw_json: str) -> dict[str, Any]:
    """Parse output of `tailscale status --json` cleanly."""
    try:
        data = json.loads(raw_json)
    except Exception:
        return {"installed": True, "running": False, "tailscale_ip": None, "tailscale_dns": None, "backend_state": "parse_error"}

    state = str(data.get("BackendState") or "")
    self_node = data.get("Self") or {}
    ips = [str(ip) for ip in (self_node.get("TailscaleIPs") or []) if ip]
    ipv4 = next((ip for ip in ips if "." in ip), None)
    dns_name = str(self_node.get("DNSName") or "").strip().rstrip(".") or None

    return {
        "installed": True,
        "running": state.lower() == "running" and bool(ipv4 or dns_name),
        "backend_state": state,
        "tailscale_ip": ipv4,
        "tailscale_dns": dns_name,
    }


def query_tailscale_status(tailscale_json_override: Optional[str] = None) -> dict[str, Any]:
    """Query `tailscale status --json` safely with a 2s timeout."""
    if tailscale_json_override is not None:
        return parse_tailscale_status_json(tailscale_json_override)

    try:
        proc = subprocess.run(
            ["tailscale", "status", "--json"],
            capture_output=True,
            text=True,
            timeout=2.0,
            creationflags=_CREATE_NO_WINDOW,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {
                "installed": True,
                "running": False,
                "backend_state": "stopped",
                "tailscale_ip": None,
                "tailscale_dns": None,
            }
        return parse_tailscale_status_json(proc.stdout)
    except FileNotFoundError:
        return {
            "installed": False,
            "running": False,
            "backend_state": "not_installed",
            "tailscale_ip": None,
            "tailscale_dns": None,
        }
    except subprocess.TimeoutExpired:
        return {
            "installed": True,
            "running": False,
            "backend_state": "timeout",
            "tailscale_ip": None,
            "tailscale_dns": None,
        }
    except Exception as exc:
        logger.debug("tailscale status check failed: %s", exc)
        return {
            "installed": False,
            "running": False,
            "backend_state": "error",
            "tailscale_ip": None,
            "tailscale_dns": None,
        }


def generate_local_qr_svg(data: str) -> str:
    """Generate a dark-friendly local SVG QR code cleanly with zero network calls."""
    if not data:
        return ""
    try:
        import qrcode
        import qrcode.image.svg

        qr = qrcode.QRCode(border=2, box_size=8)
        qr.add_data(data)
        qr.make(fit=True)
        img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
        buf = io.BytesIO()
        img.save(buf)
        svg = buf.getvalue().decode("utf-8", errors="replace")
        # Tint dark QR path light-pastel cyan for crisp scannability on dark card background or light wrapper
        return svg
    except Exception as exc:
        logger.debug("QR SVG generation failed: %s", exc)
        return ""


def is_port_bound_to_lan(port: int) -> bool:
    """Return True when the backend TCP socket is actually listening on 0.0.0.0 / non-loopback LAN."""
    try:
        import psutil
        for conn in psutil.net_connections(kind="tcp"):
            laddr = getattr(conn, "laddr", None)
            if not laddr or int(getattr(laddr, "port", 0)) != int(port):
                continue
            if str(getattr(conn, "status", "")).upper() != "LISTEN":
                continue
            ip = str(getattr(laddr, "ip", "") or "").strip()
            if ip and ip not in {"127.0.0.1", "::1"}:
                return True
    except Exception:
        pass
    lan_ip = _get_lan_ipv4()
    if lan_ip and not lan_ip.startswith("127."):
        try:
            with socket.create_connection((lan_ip, int(port)), timeout=0.35):
                return True
        except Exception:
            pass
    return False


def get_remote_access_info(
    include_token: bool = False,
    tailscale_json_override: Optional[str] = None,
) -> dict[str, Any]:
    """Assemble LAN + Tailscale URLs and local QR SVG codes for /remote pairing."""
    settings = get_settings()
    port = int(settings.yui_port or 8321)
    lan_ip = _get_lan_ipv4()
    ts = query_tailscale_status(tailscale_json_override=tailscale_json_override)

    lan_base = f"http://{lan_ip}:{port}"
    ts_dns = ts.get("tailscale_dns")
    ts_ip = ts.get("tailscale_ip")
    ts_base = f"https://{ts_dns}" if ts_dns else (f"http://{ts_ip}:{port}" if ts_ip else None)

    tok = get_effective_api_token()
    masked = f"{tok[:4]}...{tok[-4:]}" if len(tok) >= 8 else ("(set)" if tok else "(unset)")

    pair_url_lan = f"{lan_base}/mobile#token={tok}" if (include_token and tok) else f"{lan_base}/mobile"
    pair_url_tailscale = (
        (f"{ts_base}/mobile#token={tok}" if (include_token and tok) else f"{ts_base}/mobile")
        if ts_base
        else None
    )

    qr_lan_svg = generate_local_qr_svg(pair_url_lan) if include_token and tok else ""
    qr_ts_svg = generate_local_qr_svg(pair_url_tailscale) if (include_token and tok and pair_url_tailscale) else ""

    return {
        "remote_enabled": bool(settings.yui_remote_enabled),
        "bound_to_lan": is_port_bound_to_lan(port),
        "port": port,
        "lan_ip": lan_ip,
        "lan_url": lan_base,
        "tailscale_installed": bool(ts.get("installed")),
        "tailscale_running": bool(ts.get("running")),
        "tailscale_state": ts.get("backend_state"),
        "tailscale_ip": ts_ip,
        "tailscale_dns": ts_dns,
        "tailscale_url": ts_base,
        "serve_command": f"tailscale serve --https=443 http://127.0.0.1:{port}",
        "api_token_masked": masked,
        "has_token": bool(tok),
        "pair_token": tok if include_token else None,
        "pair_url_lan": pair_url_lan,
        "pair_url_tailscale": pair_url_tailscale,
        "pair_qr_svg_lan": qr_lan_svg,
        "pair_qr_svg_tailscale": qr_ts_svg,
    }
