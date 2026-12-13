"""Real Windows hardware verification script for Cycle 7."""

from __future__ import annotations

import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import numpy as np
import sounddevice as sd
import uiautomation as auto

from audio.audio_manager import list_input_devices, select_best_input_device
from audio.wake_word import _get_wake_model


def main() -> int:
    # 1. Real sounddevice input check (0.5s capture)
    devices = list_input_devices()
    print(f"Detected {len(devices)} input device entries.")
    idx, name, rate = select_best_input_device()
    print(f"Selected physical input: #{idx} '{name}' @ {rate} Hz")

    frames_received: list[np.ndarray] = []

    def _cb(indata, frames, time_info, status):
        frames_received.append(indata[:, 0].copy())

    with sd.InputStream(device=idx, samplerate=rate, channels=1, dtype="float32", callback=_cb):
        time.sleep(0.5)

    assert len(frames_received) > 0, "Expected audio frames from real microphone!"
    arr = np.concatenate(frames_received)
    peak = float(np.max(np.abs(arr))) if len(arr) > 0 else 0.0
    print(f"Mic stream OK: captured {len(frames_received)} blocks ({len(arr)} samples), peak={peak:.5f}")

    # 2. faster-whisper wake model check
    t0 = time.monotonic()
    model = _get_wake_model()
    dt = time.monotonic() - t0
    assert model is not None
    print(f"faster-whisper wake model loaded cleanly in {dt:.2f}s")

    # 3. UIAutomation COM initializer check
    with auto.UIAutomationInitializerInThread():
        root = auto.GetRootControl()
        assert root is not None
        print(f"UIAutomationInitializerInThread OK: root={root.Name!r}")

    print("ALL CYCLE 7 LIVE HARDWARE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
