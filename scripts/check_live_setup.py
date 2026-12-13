"""Manual live hardware & asset readiness check for Project Yui.

Usage:
    python -m scripts.check_live_setup
"""

from __future__ import annotations

import os
from pathlib import Path

from rich.console import Console
from rich.table import Table

from config.settings import get_settings

console = Console()


def main() -> None:
    settings = get_settings()
    console.rule("[bold cyan]Project Yui — Live Hardware & Asset Check[/bold cyan]")

    # 1. Audio Devices (sounddevice)
    try:
        import sounddevice as sd
        devices = sd.query_devices()
        table = Table(title="Audio Devices")
        table.add_column("ID", justify="right")
        table.add_column("Name")
        table.add_column("In", justify="right")
        table.add_column("Out", justify="right")
        for idx, dev in enumerate(devices):
            if dev["max_input_channels"] > 0 or dev["max_output_channels"] > 0:
                table.add_row(
                    str(idx),
                    dev["name"],
                    str(dev["max_input_channels"]),
                    str(dev["max_output_channels"]),
                )
        console.print(table)
    except Exception as exc:
        console.print(f"[red]Audio device query failed:[/red] {exc}")

    # 2. Kokoro / Whisper / openWakeWord assets
    console.print("\n[bold]Model Assets:[/bold]")
    kokoro_model = Path(settings.yui_kokoro_model_path)
    kokoro_voices = Path(settings.yui_kokoro_voices_path)
    console.print(f"  Kokoro ONNX : {'[green]OK[/green]' if kokoro_model.exists() else '[red]MISSING[/red]'} ({kokoro_model})")
    console.print(f"  Kokoro Voice: {'[green]OK[/green]' if kokoro_voices.exists() else '[red]MISSING[/red]'} ({kokoro_voices})")
    console.print(f"  Whisper STT : model={settings.yui_stt_model}, device={settings.yui_stt_device}, compute={settings.yui_stt_compute}")

    try:
        import openwakeword
        oww_dir = Path(openwakeword.__file__).parent / "resources" / "models"
        onnx_files = list(oww_dir.glob("*.onnx")) if oww_dir.exists() else []
        console.print(f"  openWakeWord: [green]OK[/green] ({len(onnx_files)} ONNX files in {oww_dir})")
    except Exception as exc:
        console.print(f"  openWakeWord: [red]ERROR[/red] ({exc})")

    # 3. Gemini API Key
    key = (settings.gemini_api_key or "").strip()
    if key and not key.startswith("your-"):
        console.print("\n[bold]Gemini API Key:[/bold] [green]Configured[/green] (non-placeholder)")
    else:
        console.print("\n[bold]Gemini API Key:[/bold] [yellow]Not set / placeholder[/yellow] (running in local-only mode)")

    # 4. Unlocked mss screenshot check
    try:
        import mss
        with mss.mss() as sct:
            raw = sct.grab(sct.monitors[1])
            console.print(f"[bold]Screenshot (mss):[/bold] [green]OK[/green] ({raw.width}x{raw.height})")
    except Exception as exc:
        console.print(f"[bold]Screenshot (mss):[/bold] [yellow]Skipped/Locked[/yellow] ({exc})")


if __name__ == "__main__":
    main()
