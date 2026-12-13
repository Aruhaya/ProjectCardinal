"""Real Windows hardware & Vision OCR verification script for Cycle 8."""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import numpy as np
import sounddevice as sd

from audio.audio_manager import list_input_devices, select_best_input_device
from tools.whatsapp_reader import _find_whatsapp_hwnd, _read_whatsapp_window_via_vision


async def main() -> int:
    # 1. Real WASAPI input check
    wasapi_devs = [d for d in list_input_devices(deduplicate=False) if "wasapi" in d["hostapi"].lower()]
    print(f"Detected {len(wasapi_devs)} WASAPI input devices:")
    for d in wasapi_devs:
        print(f"  #{d['index']}: {d['name']} (ch={d['channels']}, rate={d['default_samplerate']})")

    idx, name, rate = select_best_input_device()
    dev_info = next((d for d in list_input_devices(deduplicate=False) if d["index"] == idx), None)
    ch = min(2, max(1, int(dev_info["channels"]))) if dev_info else 1
    print(f"Selected physical input: #{idx} '{name}' [{dev_info['short_hostapi'] if dev_info else 'Audio'}] @ {rate} Hz, {ch} ch")

    blocks: list[np.ndarray] = []

    def _cb(indata, frames, time_info, status):
        mono = indata.mean(axis=1).astype(np.float32) if indata.ndim > 1 and indata.shape[1] > 1 else indata[:, 0].copy()
        blocks.append(mono)

    with sd.InputStream(device=idx, samplerate=rate, channels=ch, dtype="float32", callback=_cb):
        time.sleep(0.5)

    assert len(blocks) > 0, "No audio blocks captured from selected WASAPI device!"
    arr = np.concatenate(blocks)
    peak = float(np.max(np.abs(arr))) if len(arr) > 0 else 0.0
    print(f"WASAPI mic capture OK: {len(blocks)} blocks ({len(arr)} mono samples), peak={peak:.5f}")

    # 2. Live read-only WhatsApp Vision OCR test (only if WhatsApp Desktop is running)
    hwnd = _find_whatsapp_hwnd()
    if hwnd:
        print(f"WhatsApp Desktop HWND found: {hwnd} — running ONE read-only Vision OCR test...")
        res = await _read_whatsapp_window_via_vision()
        print("WhatsApp Vision OCR result:", {
            "status": res.get("status"),
            "active_chat": res.get("active_chat"),
            "messages_count": len(res.get("messages") or []),
            "deadlines_count": len(res.get("deadlines") or []),
            "vision_model": res.get("vision_model"),
            "error": res.get("error"),
        })
    else:
        print("WhatsApp Desktop is not currently running — skipped live Vision OCR check.")

    print("CYCLE 8 LIVE VERIFICATION COMPLETE")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
