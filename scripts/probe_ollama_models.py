"""Probe all locally installed Ollama models for speed and native tool-calling support.

Usage:
    python -m scripts.probe_ollama_models
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

from config.settings import PROJECT_ROOT, get_settings

SAMPLE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get the current weather for a city.",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "City name"},
                },
                "required": ["city"],
            },
        },
    }
]


def assign_role(name: str, supports_tools: bool) -> str:
    lower = name.lower()
    if "richardyoung/llama-3.1-8b-instruct-abliterated" in lower:
        return "casual_banter_primary"
    if lower == "llama3.1:8b":
        return "casual_banter_fallback"
    if supports_tools and ("granite4.1:8b" in lower or "qwythos-9b" in lower):
        return "local_tool_calling_primary"
    if supports_tools:
        return "local_tool_calling"
    return "local_text_only"


def _is_valid_tool_call(tcalls: object) -> tuple[bool, str | None]:
    """Strictly verify Ollama's message.tool_calls payload."""
    if not isinstance(tcalls, list) or len(tcalls) == 0:
        return False, "No tool_calls returned (plain text or empty)"
    for call in tcalls:
        if not isinstance(call, dict):
            continue
        fn = call.get("function")
        if not isinstance(fn, dict):
            continue
        if fn.get("name") != "get_weather":
            continue
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                continue
        if isinstance(args, dict) and "city" in args and bool(str(args["city"]).strip()):
            return True, None
    return False, f"Invalid tool_calls schema: {str(tcalls)[:120]}"


def probe_models(base_url: str | None = None, num_ctx: int = 8192) -> dict:
    settings = get_settings()
    url = (base_url or settings.ollama_base_url).rstrip("/")

    with httpx.Client(timeout=120.0) as client:
        tags_resp = client.get(f"{url}/api/tags")
        tags_resp.raise_for_status()
        models = tags_resp.json().get("models", [])

        results: list[dict] = []
        for m in models:
            name = m["name"]
            size_gb = round(m.get("size", 0) / (1024 ** 3), 2)
            print(f"Probing {name} ({size_gb} GB)...", flush=True)

            # 1. Basic generation latency & tok/s
            gen_ok = False
            latency_s = None
            tok_per_s = 0.0
            gen_error = None
            try:
                t0 = time.perf_counter()
                r = client.post(
                    f"{url}/api/chat",
                    json={
                        "model": name,
                        "messages": [{"role": "user", "content": "Reply with one short word: Ready."}],
                        "stream": False,
                        "options": {"num_ctx": num_ctx},
                    },
                )
                latency_s = round(time.perf_counter() - t0, 2)
                if r.status_code == 200:
                    data = r.json()
                    gen_ok = True
                    eval_count = data.get("eval_count", 0) or 0
                    eval_dur_ns = data.get("eval_duration", 0) or 0
                    if eval_dur_ns > 0:
                        tok_per_s = round(eval_count / (eval_dur_ns / 1e9), 1)
                else:
                    gen_error = f"HTTP {r.status_code}: {r.text[:160]}"
            except Exception as exc:
                gen_error = str(exc)

            # 2. Native tool-calling check
            supports_tools = False
            tool_error = None
            try:
                r2 = client.post(
                    f"{url}/api/chat",
                    json={
                        "model": name,
                        "messages": [
                            {
                                "role": "user",
                                "content": "What is the weather in Tokyo right now? Use the get_weather tool.",
                            }
                        ],
                        "tools": SAMPLE_TOOLS,
                        "stream": False,
                        "options": {"num_ctx": num_ctx},
                    },
                )
                if r2.status_code == 200:
                    msg = r2.json().get("message", {})
                    tcalls = msg.get("tool_calls")
                    supports_tools, tool_error = _is_valid_tool_call(tcalls)
                else:
                    tool_error = f"HTTP {r2.status_code}: {r2.text[:160]}"
            except Exception as exc:
                tool_error = str(exc)

            role = assign_role(name, supports_tools)
            entry = {
                "name": name,
                "size_gb": size_gb,
                "generation_ok": gen_ok,
                "latency_s": latency_s,
                "tok_per_s": tok_per_s,
                "supports_tools": supports_tools,
                "role": role,
                "gen_error": gen_error,
                "tool_error": tool_error,
            }
            results.append(entry)
            print(
                f"  -> gen={gen_ok} ({tok_per_s} tok/s, {latency_s}s) | tools={supports_tools} | role={role}",
                flush=True,
            )

    payload = {
        "probed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "base_url": url,
        "num_ctx": num_ctx,
        "models": results,
    }
    out_path = PROJECT_ROOT / "data" / "model_capabilities.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\nSaved capability cache to {out_path}")
    return payload


if __name__ == "__main__":
    try:
        probe_models()
    except Exception as exc:
        print(f"Probe failed: {exc}", file=sys.stderr)
        sys.exit(1)
