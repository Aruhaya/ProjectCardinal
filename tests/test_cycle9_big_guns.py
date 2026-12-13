"""Cycle 9 tests: Electron launch fix, Live Screen Vision, OS/Media/Brave Tab control, and Autonomous Memory."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

from backend.orchestrator import Orchestrator
from config.constants import TIER_AUTO
from memory import autonomous_memory
from memory.vector_store import VectorStore
from tools import os_control, vision_tools
from tools.registry import ToolRegistry
from tools.tier1_tools import register_tier1_tools


def test_electron_launch_hardening_and_tray_logs():
    main_js = Path(r"D:\Ollama\project-yui\desktop\main.js").read_text(encoding="utf-8")
    assert "MAX_LOAD_RETRIES = 10" in main_js
    assert "did-fail-load" in main_js
    assert "if (!backendWasUp)" in main_js
    assert "8000" in main_js
    assert "3000" in main_js
    assert "clampOverlayBounds" in main_js
    assert "showMainWindowSafely" in main_js

    tray_py = Path(r"D:\Ollama\project-yui\scripts\yui_tray.py").read_text(encoding="utf-8")
    assert "_wait_for_health" in tray_py
    assert "timeout_s: float = 20.0" in tray_py
    assert "electron.log" in tray_py
    assert "Open Electron Log" in tray_py

    electron_exe = Path(r"D:\Ollama\project-yui\desktop\node_modules\electron\dist\electron.exe")
    assert electron_exe.exists()


@pytest.mark.asyncio
async def test_analyze_screen_vision_routing_and_prerouter(monkeypatch):
    fake_img = Image.new("RGB", (1920, 1080), color=(20, 30, 40))
    raw_bytes = fake_img.tobytes()

    class FakeShot:
        size = (1920, 1080)
        bgra = raw_bytes + b"\xff" * (1920 * 1080)

    class FakeMSS:
        monitors = [{"left": 0, "top": 0, "width": 1920, "height": 1080}, {"left": 0, "top": 0, "width": 1920, "height": 1080}]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def grab(self, region):
            return SimpleNamespace(size=(100, 100), bgra=b"\x10\x20\x30\xff" * (100 * 100))

    monkeypatch.setattr(
        vision_tools,
        "get_settings",
        lambda: SimpleNamespace(
            gemini_api_key="fake-key",
            gemini_lite_model="gemini-3.5-flash-lite",
            gemini_deep_model="gemini-4-hydrogen",
        ),
    )

    captured_models: list[str] = []

    class FakeGenAIClient:
        def __init__(self, api_key=None):
            self.models = self

        def generate_content(self, model=None, contents=None):
            captured_models.append(model)
            assert len(contents) == 2
            return SimpleNamespace(text="You have a Python TypeError on line 42 in main.py.")

    with patch("tools.vision_tools.mss.mss", FakeMSS):
        with patch("tools.vision_tools._active_non_yui_window_info", return_value=(12345, "Visual Studio Code")):
            with patch("win32gui.GetWindowRect", return_value=(0, 0, 1200, 800)):
                with patch("google.genai.Client", FakeGenAIClient):
                    res_full = await vision_tools.analyze_screen("look at my screen", scope="full_screen")
                    assert res_full["model"] == "gemini-3.5-flash-lite"
                    assert "TypeError" in res_full["findings"]

                    res_deep = await vision_tools.analyze_screen("debug this error traceback", scope="active_window")
                    assert res_deep["model"] == "gemini-4-hydrogen"
                    assert res_deep["scope"] == "active_window"

    # Pre-router test
    orch = Orchestrator()
    with patch("tools.vision_tools.analyze_screen", AsyncMock(return_value={"findings": "I see VS Code open."})):
        reply, src = await orch._try_deterministic_tier1("look at my screen", [], "sys")  # type: ignore[misc]
        assert src == "cloud"
        assert "VS Code" in reply


@pytest.mark.asyncio
async def test_os_control_tools_and_prerouter():
    registry = ToolRegistry()
    register_tier1_tools(registry)
    for name in (
        "set_volume", "adjust_volume", "toggle_mute", "media_control",
        "manage_window", "browser_tab", "read_clipboard", "write_clipboard",
        "analyze_screen", "recall_memories", "remember_fact",
    ):
        tool = registry.get_by_name(name)
        assert tool is not None, f"Missing tool {name}"
        assert tool.tier == TIER_AUTO

    orch = Orchestrator()
    with patch("tools.os_control.set_volume", AsyncMock(return_value={"volume": 50, "muted": False})):
        reply, _ = await orch._try_deterministic_tier1("volume to 50", [], "sys")  # type: ignore[misc]
        assert "50%" in reply

    with patch("tools.os_control.toggle_mute", AsyncMock(return_value={"muted": True, "volume": 50})):
        reply, _ = await orch._try_deterministic_tier1("mute", [], "sys")  # type: ignore[misc]
        assert "muted" in reply.lower()

    with patch("tools.os_control.media_control", AsyncMock(return_value={"status": "ok", "action": "play_pause"})):
        reply, _ = await orch._try_deterministic_tier1("pause music", [], "sys")  # type: ignore[misc]
        assert "playback" in reply.lower()

    with patch("tools.os_control.browser_tab", AsyncMock(return_value={"status": "ok", "action": "reopen_tab"})):
        reply, _ = await orch._try_deterministic_tier1("reopen last tab", [], "sys")  # type: ignore[misc]
        assert "Brave" in reply

    with patch("tools.os_control.manage_window", AsyncMock(return_value={"status": "ok", "action": "minimize", "window_title": "WhatsApp"})):
        reply, _ = await orch._try_deterministic_tier1("minimize whatsapp", [], "sys")  # type: ignore[misc]
        assert "WhatsApp" in reply

    with patch("tools.os_control.read_clipboard", AsyncMock(return_value={"text": "hello world", "length": 11, "truncated": False})):
        reply, _ = await orch._try_deterministic_tier1("what's on my clipboard", [], "sys")  # type: ignore[misc]
        assert "hello world" in reply


@pytest.mark.asyncio
async def test_autonomous_memory_heuristic_dedup_and_temp_chroma(tmp_path):
    chroma_dir = tmp_path / "chroma_cycle9"
    vs = VectorStore(path=str(chroma_dir))

    # Trivial greeting must be skipped without LLM call
    assert autonomous_memory.should_extract_memory("hi") is False
    res_skip = await autonomous_memory.extract_and_store_memory(vs, "hi", "Yoooo!")
    assert res_skip["skipped"] is True
    assert vs.count() == 0

    durable_msg = "I'm building a team for an open-world game jam and have a Mechanics exam tomorrow"
    assert autonomous_memory.should_extract_memory(durable_msg) is True

    fake_facts = [
        {"fact": "Arghya is building a team for an open-world game jam", "category": "project"},
        {"fact": "Arghya has an Engineering Mechanics exam tomorrow", "category": "exam"},
    ]

    with patch("memory.autonomous_memory.extract_atomic_facts", AsyncMock(return_value=fake_facts)):
        res1 = await autonomous_memory.extract_and_store_memory(vs, durable_msg, "Locked in!")
        assert res1["stored"] == 2
        assert vs.count() == 2

        # Repeated extraction must deduplicate (cosine similarity > 0.88)
        res2 = await autonomous_memory.extract_and_store_memory(vs, durable_msg, "Locked in!")
        assert res2["stored"] == 0
        assert res2["skipped_duplicates"] == 2
        assert vs.count() == 2

    recalled = vs.search("open-world game jam", top_k=2)
    assert any("game jam" in r.text.lower() for r in recalled)
