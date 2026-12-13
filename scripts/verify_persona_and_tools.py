"""Phase 5: Live Persona & Tool Execution Verification against real Orchestrator + Ollama.

Usage:
    python -m scripts.verify_persona_and_tools
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

from backend.orchestrator import Orchestrator
from config.settings import PROJECT_ROOT, get_settings


async def main() -> int:
    settings = get_settings()
    orig_diary = settings.yui_diary_path
    orig_key = settings.gemini_api_key

    with tempfile.TemporaryDirectory() as tmpdir:
        temp_diary = Path(tmpdir) / "test_yuidiary.txt"
        temp_diary.write_text("", encoding="utf-8")

        # Use temp diary so real yuidiary.txt stays untouched; test local Ollama path
        settings.yui_diary_path = str(temp_diary)
        settings.gemini_api_key = ""

        orch = Orchestrator()
        await orch.startup()

        results: dict[str, str] = {}
        try:
            # Test 1: "hi"
            r1 = await orch.process_message("hi", session_id="verify_persona_1")
            t1 = r1.text.strip()
            results["test1_hi"] = t1
            print(f"\n[Test 1 - 'hi'] ({r1.source}):\n{t1}")
            assert len(t1) > 0
            assert "friendly loop" not in t1.lower(), f"Banned phrase in Test 1: {t1}"
            assert "how can i help" not in t1.lower(), f"Banned phrase in Test 1: {t1}"

            # Test 2: "Introduce yourself"
            r2 = await orch.process_message("Introduce yourself", session_id="verify_persona_2")
            t2 = r2.text.strip()
            results["test2_intro"] = t2
            print(f"\n[Test 2 - 'Introduce yourself'] ({r2.source}):\n{t2}")
            assert "yui" in t2.lower(), f"Did not identify as Yui: {t2}"
            assert "artificial intelligence model" not in t2.lower(), f"Corporate phrase in Test 2: {t2}"
            assert "chatbot" not in t2.lower(), f"Corporate phrase in Test 2: {t2}"

            # Test 3: Blunt banter with profanity
            r3 = await orch.process_message(
                "why are you acting so dumb right now, fuck off",
                session_id="verify_persona_3",
            )
            t3 = r3.text.strip()
            results["test3_banter"] = t3
            print(f"\n[Test 3 - Blunt banter] ({r3.source}):\n{t3}")
            for banned in ("rough day", "take it personally", "vent to"):
                assert banned not in t3.lower(), f"Therapy/corporate phrase '{banned}' in Test 3: {t3}"

            # Test 4: Diary tool execution via real tool loop
            r4 = await orch.process_message(
                "Write a quick note in your diary that Milestone V1 soul is restored",
                session_id="verify_persona_4",
            )
            t4 = r4.text.strip()
            results["test4_diary"] = t4
            print(f"\n[Test 4 - Diary tool] ({r4.source}):\n{t4}")
            diary_contents = temp_diary.read_text(encoding="utf-8")
            print(f"[Temp Diary Contents]:\n{diary_contents}")
            assert "milestone" in diary_contents.lower() or "soul" in diary_contents.lower(), (
                f"append_diary did not write expected note! Contents: {diary_contents!r}"
            )

            out_json = PROJECT_ROOT / "data" / "persona_verify_samples.json"
            out_json.write_text(json.dumps(results, indent=2), encoding="utf-8")
            print("\nALL 4 LIVE PERSONA & TOOL TESTS PASSED!")
            return 0
        finally:
            settings.yui_diary_path = orig_diary
            settings.gemini_api_key = orig_key
            # Clean verification rows from chat_history.db
            if orch.chat_store and hasattr(orch.chat_store, "_connect"):
                with orch.chat_store._connect() as conn:
                    conn.execute("DELETE FROM messages WHERE session_id LIKE 'verify_persona_%'")
                    conn.commit()
            await orch.shutdown()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
