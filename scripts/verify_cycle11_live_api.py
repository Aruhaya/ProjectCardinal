"""Live SDK probe for Cycle 11: verify Gemini Live API bidiGenerateContent model & handshake."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from google import genai
from google.genai import types

from config.settings import get_settings


async def main() -> int:
    settings = get_settings()
    if not settings.gemini_api_key:
        print("ERROR: GEMINI_API_KEY missing in .env")
        return 1

    print(f"google-genai version: {genai.__version__}")
    client = genai.Client(api_key=settings.gemini_api_key, http_options={"api_version": "v1beta"})

    live_model = settings.gemini_live_model or "gemini-3.8-live"
    print(f"Testing 2-second Live API handshake with model={live_model} (v1beta)...")

    config = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=types.Content(parts=[types.Part(text="Say hi concisely.")]),
    )
    async with asyncio.timeout(8.0):
        async with client.aio.live.connect(model=live_model, config=config) as session:
            assert session is not None
            print(f"LIVE HANDSHAKE OK: connected and closed cleanly for model={live_model}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
