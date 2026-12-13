"""Cycle 12.5 Live Diagnostic Probe: Vercel /api/planner reachability + Electron JS syntax checks."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import get_settings


def main() -> int:
    settings = get_settings()
    base = (settings.yui_site_url or "https://project-yui.vercel.app").strip().rstrip("/")
    url = f"{base}/api/planner"

    print(f"=== Probing Live Planner Endpoint: {url} ===")
    try:
        resp = httpx.get(url, headers={"Cache-Control": "no-store"}, timeout=15.0)
        print(f"GET status={resp.status_code}")
        print("Headers:", {k: v for k, v in resp.headers.items() if k.lower() in ("content-type", "cache-control", "server", "x-vercel-error")})
        print("Body preview:", resp.text[:400])
        if resp.status_code == 404:
            print("DIAGNOSIS: Vercel returned HTTP 404 (survival-hud api/planner.ts has not been pushed/deployed yet).")
    except Exception as exc:
        print(f"GET error: {type(exc).__name__}: {exc}")

    for js_rel in ("desktop/main.js", "desktop/preload.js"):
        js_path = ROOT / js_rel
        res = subprocess.run(["node", "--check", str(js_path)], capture_output=True, text=True)
        if res.returncode != 0:
            print(f"FAIL {js_rel}: {res.stderr}")
            return res.returncode
        print(f"OK {js_rel} (node --check)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
