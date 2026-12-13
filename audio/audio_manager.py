"""
AudioManager — orchestrates mic input (auto-resampled to 16 kHz), wake-word
detection, STT, Kokoro TTS playback, live RMS levels, and barge-in.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable, Coroutine, Optional

import numpy as np
import sounddevice as sd

from config.settings import get_settings
from config.constants import (
    SAMPLE_RATE,
    CHANNELS,
    STATE_IDLE,
    STATE_LISTENING,
    STATE_THINKING,
    STATE_SPEAKING,
)

from audio.hotkey_listener import HotkeyListener
from audio.wake_word import WakeWordDetector
from audio.stt import VADEndpointer, transcribe
from audio.tts import synthesize, synthesize_clause_sync
from audio.prosody import SmartClauseChunker
from audio.player import AudioPlayer, resample_float32

logger = logging.getLogger("yui.audio")

_PREFS_PATH = Path(__file__).resolve().parent.parent / "data" / "user_prefs.json"
_VIRTUAL_MIC_TOKENS = (
    "stereo mix", "pc speaker", "sound mapper", "primary sound capture",
    "loopback", "what u hear", "virtual", "cable output", "wave out",
)


def _short_hostapi(api_name: str) -> str:
    low = api_name.lower()
    if "wasapi" in low:
        return "WASAPI"
    if "directsound" in low:
        return "DirectSound"
    if "mme" in low:
        return "MME"
    if "wdm-ks" in low:
        return "WDM-KS"
    return api_name or "Audio"


def list_input_devices(deduplicate: bool = True) -> list[dict[str, Any]]:
    """Return physical/usable Windows input devices from sounddevice."""
    devices: list[dict[str, Any]] = []
    try:
        hostapis = sd.query_hostapis()
        for idx, dev in enumerate(sd.query_devices()):
            if int(dev.get("max_input_channels", 0)) <= 0:
                continue
            name = str(dev.get("name", f"Input {idx}"))
            low = name.lower()
            is_virtual = any(tok in low for tok in _VIRTUAL_MIC_TOKENS)
            api_idx = int(dev.get("hostapi", 0))
            api_name = str(hostapis[api_idx].get("name", "")) if api_idx < len(hostapis) else ""
            short_api = _short_hostapi(api_name)
            devices.append({
                "index": idx,
                "name": name,
                "display_name": f"{name} [{short_api}]",
                "channels": int(dev.get("max_input_channels", 1)),
                "default_samplerate": int(dev.get("default_samplerate", SAMPLE_RATE)),
                "hostapi": api_name,
                "short_hostapi": short_api,
                "is_virtual": is_virtual,
            })
    except Exception:
        logger.debug("Failed to enumerate sounddevice inputs", exc_info=True)

    if not deduplicate:
        return devices

    # Deduplicate by (name_prefix, short_hostapi) keeping WASAPI > DirectSound > MME > WDM-KS
    api_priority = {"WASAPI": 4, "DirectSound": 3, "MME": 2, "WDM-KS": 1}
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    for d in devices:
        norm = d["name"].lower()[:24].strip()
        key = (norm, d["short_hostapi"])
        if key not in seen:
            seen[key] = d
    result = list(seen.values())
    result.sort(key=lambda d: (d["is_virtual"], -api_priority.get(d["short_hostapi"], 0), d["index"]))
    return result


def select_best_input_device(preferred_index: int | None = None) -> tuple[int | None, str, int]:
    """Select the best active physical input device, preferring Windows WASAPI."""
    devices = list_input_devices(deduplicate=False)
    if not devices:
        return None, "default", SAMPLE_RATE

    if preferred_index is not None:
        for d in devices:
            if d["index"] == preferred_index:
                return d["index"], d["name"], d["default_samplerate"]

    physical = [d for d in devices if not d["is_virtual"]] or devices

    def _score(d: dict[str, Any]) -> tuple[int, int]:
        api = d["hostapi"].lower()
        api_rank = 4 if "wasapi" in api else (3 if "directsound" in api else (2 if "mme" in api else 1))
        low = d["name"].lower()
        name_rank = 3 if "usb" in low else (2 if "microphone array" in low else (1 if "microphone" in low or "headset" in low else 0))
        return (api_rank, name_rank)

    # Match Windows default input device name against its WASAPI entry first!
    try:
        default_in = sd.default.device[0]
        if isinstance(default_in, int) and default_in >= 0:
            default_dev = next((d for d in devices if d["index"] == default_in), None)
            if default_dev and not default_dev["is_virtual"]:
                prefix = default_dev["name"][:22].lower()
                wasapi_match = next(
                    (
                        d for d in physical
                        if "wasapi" in d["hostapi"].lower() and prefix in d["name"].lower()
                    ),
                    None,
                )
                if wasapi_match:
                    return wasapi_match["index"], wasapi_match["name"], wasapi_match["default_samplerate"]
                return default_dev["index"], default_dev["name"], default_dev["default_samplerate"]
    except Exception:
        pass

    best = max(physical, key=_score)
    return best["index"], best["name"], best["default_samplerate"]


class AudioManager:
    """Central orchestrator for the Yui audio pipeline."""

    def __init__(self) -> None:
        self._settings = get_settings()

        # State
        self._state: str = STATE_IDLE
        self._state_lock = threading.Lock()
        self._utterance_callback: Optional[Callable[[str], Coroutine]] = None
        self._level_callback: Optional[Callable[[float], Coroutine]] = None
        self._state_callback: Optional[Callable[[str], Coroutine]] = None
        self._error_callback: Optional[Callable[[str], Coroutine]] = None

        # Components
        self._player = AudioPlayer()
        self._player.on_level(self._emit_level_sync)
        self._vad = VADEndpointer(silence_threshold_ms=1500)
        self._wake_word = WakeWordDetector(callback=self._on_wake)
        self._hotkey = HotkeyListener(callback=self._on_hotkey_toggle)

        # Mic stream (single-owner arbitration)
        self._stream_lock = threading.Lock()
        self._mic_stream: Optional[sd.InputStream] = None
        self._input_device_index: Optional[int] = None
        self._input_device_name: str = "default"
        self._input_rate: int = SAMPLE_RATE
        self._last_level_ts: float = 0.0
        self._test_samples: Optional[list[np.ndarray]] = None

        # Listening gate: set when user has been activated (wake word / hotkey / UI mic)
        self._listening = threading.Event()
        self._wake_followup_timer: Optional[threading.Timer] = None
        self._manual_nospeech_timer: Optional[threading.Timer] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._producer_task: Optional[asyncio.Task] = None

        self._load_audio_prefs()

    # ── Properties ──────────────────────────────────────

    @property
    def state(self) -> str:
        return self._state

    @property
    def is_listening(self) -> bool:
        return self._listening.is_set()

    def _load_audio_prefs(self) -> None:
        try:
            if _PREFS_PATH.exists():
                data = json.loads(_PREFS_PATH.read_text(encoding="utf-8"))
                if "input_device_index" in data and data["input_device_index"] is not None:
                    self._input_device_index = int(data["input_device_index"])
                if "wake_word_enabled" in data:
                    self._wake_word.set_enabled(bool(data["wake_word_enabled"]))
        except Exception:
            logger.debug("Could not load audio prefs", exc_info=True)

    def _save_audio_prefs(self) -> None:
        try:
            _PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
            data: dict[str, Any] = {}
            if _PREFS_PATH.exists():
                data = json.loads(_PREFS_PATH.read_text(encoding="utf-8"))
            data["input_device_index"] = self._input_device_index
            data["wake_word_enabled"] = self._wake_word.enabled
            _PREFS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception:
            logger.debug("Could not persist audio prefs", exc_info=True)

    @property
    def wake_word_enabled(self) -> bool:
        return self._wake_word.enabled

    @property
    def active_input_device(self) -> dict[str, Any]:
        return {
            "index": self._input_device_index,
            "name": self._input_device_name,
            "samplerate": self._input_rate,
        }

    def set_wake_word_enabled(self, enabled: bool) -> None:
        self._wake_word.set_enabled(enabled)
        self._save_audio_prefs()

    def set_input_device(self, device_index: int | None) -> dict[str, Any]:
        """Switch the active microphone live and persist to data/user_prefs.json."""
        idx, name, rate = select_best_input_device(preferred_index=device_index)
        self._input_device_index = idx
        self._input_device_name = name
        self._input_rate = rate
        self._save_audio_prefs()

        if self._stream_lock.acquire(timeout=0.25):
            try:
                self._close_mic_stream_locked()
                if self._loop is not None:
                    self._open_mic_stream_locked()
            finally:
                self._stream_lock.release()
        return self.active_input_device

    def _open_mic_stream_locked(self) -> None:
        """Open a single sounddevice InputStream (caller must hold _stream_lock)."""
        if self._mic_stream is not None:
            try:
                if self._mic_stream.active:
                    return
                self._mic_stream.close()
            except Exception:
                pass
            self._mic_stream = None

        idx, dev_name, native_rate = select_best_input_device(preferred_index=self._input_device_index)
        devices = list_input_devices(deduplicate=False)
        dev_info = next((d for d in devices if d["index"] == idx), None)
        native_ch = min(2, max(1, int(dev_info.get("channels", 1)))) if dev_info else 1

        # Build fallback candidate list (WASAPI -> DirectSound/MME)
        candidates: list[tuple[int | None, str, int, int]] = [(idx, dev_name, native_rate, native_ch)]
        if dev_name != "default":
            prefix = dev_name[:22].lower()
            for d in devices:
                if d["index"] != idx and prefix in d["name"].lower():
                    candidates.append((d["index"], d["name"], d["default_samplerate"], min(2, max(1, d["channels"]))))

        last_exc: Exception | None = None
        for c_idx, c_name, c_rate, c_ch in candidates:
            for try_ch in (c_ch, 1):
                try:
                    blocksize = max(256, int(c_rate * 0.03))
                    logger.info(
                        "Opening input device #%s '%s' at %d Hz, %d ch (target=%d Hz mono)",
                        c_idx, c_name, c_rate, try_ch, SAMPLE_RATE,
                    )
                    stream = sd.InputStream(
                        device=c_idx,
                        samplerate=c_rate,
                        channels=try_ch,
                        dtype="float32",
                        blocksize=blocksize,
                        callback=self._mic_callback,
                    )
                    stream.start()
                    self._mic_stream = stream
                    self._input_device_index = c_idx
                    self._input_device_name = c_name
                    self._input_rate = c_rate
                    return
                except Exception as exc:
                    last_exc = exc
                    logger.warning("Input stream open failed on #%s (%d ch @ %d Hz): %s", c_idx, try_ch, c_rate, exc)

        logger.exception("Failed to open any input stream starting from #%s (%s)", idx, dev_name)
        self._mic_stream = None
        self._emit_error_sync(f"Mic error ({dev_name}): {last_exc}")
        if last_exc:
            raise last_exc

    def _close_mic_stream_locked(self) -> None:
        """Safely stop & close the single InputStream (caller must hold _stream_lock)."""
        if self._mic_stream is not None:
            try:
                self._mic_stream.stop()
            except Exception:
                pass
            try:
                self._mic_stream.close()
            except Exception:
                pass
            self._mic_stream = None

    # ── Callback registration ───────────────────────────

    def on_utterance(self, callback: Callable[[str], Coroutine]) -> None:
        self._utterance_callback = callback

    def on_audio_level(self, callback: Callable[[float], Coroutine]) -> None:
        self._level_callback = callback

    def on_state_change(self, callback: Callable[[str], Coroutine]) -> None:
        self._state_callback = callback

    def on_error(self, callback: Callable[[str], Coroutine]) -> None:
        self._error_callback = callback

    def _emit_error_sync(self, message: str) -> None:
        if self._error_callback is not None and self._loop is not None and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._error_callback(message), self._loop)

    # ── Lifecycle ───────────────────────────────────────

    @staticmethod
    def _pick_input_device_and_rate() -> tuple[str, int]:
        try:
            dev = sd.query_devices(kind="input")
            name = str(dev.get("name", "default"))
            native = int(dev.get("default_samplerate", SAMPLE_RATE))
            try:
                sd.check_input_settings(samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="float32")
                return name, SAMPLE_RATE
            except Exception:
                return name, native
        except Exception:
            return "default", SAMPLE_RATE

    async def start(self) -> None:
        """Start all audio subsystems."""
        self._loop = asyncio.get_running_loop()

        self._wake_word.start()
        self._hotkey.start()

        with self._stream_lock:
            self._open_mic_stream_locked()

        self._set_state(STATE_IDLE)
        logger.info("AudioManager started")

    async def stop(self) -> None:
        """Shut down all audio subsystems gracefully."""
        self._cancel_wake_followup_timer()
        with self._stream_lock:
            self._close_mic_stream_locked()

        self._hotkey.stop()
        self._wake_word.stop()
        self._player.stop()

        self._set_state(STATE_IDLE)
        logger.info("AudioManager stopped")

    # ── Manual UI Mic Control ───────────────────────────

    def _cancel_manual_nospeech_timer(self) -> None:
        if self._manual_nospeech_timer is not None:
            try:
                self._manual_nospeech_timer.cancel()
            except Exception:
                pass
            self._manual_nospeech_timer = None

    def start_manual_listening(self, timeout_s: float = 6.0) -> None:
        """Pause wake-word listening (<1ms) and activate manual mic capture."""
        self._cancel_wake_followup_timer()
        self._cancel_manual_nospeech_timer()
        self._wake_word.pause()
        if self._player.is_playing:
            self._player.stop()

        if self._stream_lock.acquire(timeout=0.15):
            try:
                self._open_mic_stream_locked()
            except Exception:
                self._wake_word.resume()
                self._set_state(STATE_IDLE)
                return
            finally:
                self._stream_lock.release()
        else:
            logger.warning("Stream lock busy during start_manual_listening; continuing with active stream")

        self._activate_listening()

        def _on_nospeech_timeout() -> None:
            if not self._listening.is_set() or self._vad.has_speech:
                return
            logger.info("Mic timed out after %.1fs with no speech detected", timeout_s)
            self.stop_manual_listening()

        self._manual_nospeech_timer = threading.Timer(timeout_s, _on_nospeech_timeout)
        self._manual_nospeech_timer.daemon = True
        self._manual_nospeech_timer.start()

    def start_followup_listening(self, timeout_s: float = 6.0) -> None:
        """Open mic briefly after a spoken question for conversational follow-up."""
        if not self.wake_word_enabled:
            return
        self.start_manual_listening(timeout_s=timeout_s)

    def stop_manual_listening(self) -> None:
        """Stop manual listening, transcribe buffered speech, and resume wake-word."""
        self._cancel_wake_followup_timer()
        self._cancel_manual_nospeech_timer()
        if not self._listening.is_set():
            self._wake_word.resume()
            self._set_state(STATE_IDLE)
            return
        self._listening.clear()
        self._emit_level_sync(0.0)
        utterance = self._vad.flush()
        if utterance is not None and len(utterance) >= int(SAMPLE_RATE * 0.2):
            self._handle_utterance(utterance)
        else:
            self._wake_word.resume()
            self._set_state(STATE_IDLE)

    async def test_mic(self, seconds: float = 2.0) -> dict[str, Any]:
        """Capture ~2s from the selected mic and report peak amplitude."""
        self._wake_word.pause()
        collected: list[np.ndarray] = []
        self._test_samples = collected
        try:
            if self._stream_lock.acquire(timeout=0.15):
                try:
                    self._open_mic_stream_locked()
                finally:
                    self._stream_lock.release()
            await asyncio.sleep(max(0.3, seconds))
            if not collected:
                return {
                    "ok": False,
                    "peak": 0.0,
                    "device_name": self._input_device_name,
                    "error": "No audio frames received from microphone.",
                }
            arr = np.concatenate(collected)
            peak = float(np.max(np.abs(arr))) if len(arr) > 0 else 0.0
            res: dict[str, Any] = {
                "ok": True,
                "peak": round(peak, 4),
                "device_name": self._input_device_name,
                "device_index": self._input_device_index,
                "samplerate": self._input_rate,
            }
            if peak < 0.002:
                res["warning"] = "Very low mic signal (peak < 0.002) — check mute switch or input gain."
            return res
        except Exception as exc:
            logger.exception("test_mic failed")
            return {
                "ok": False,
                "peak": 0.0,
                "device_name": self._input_device_name,
                "error": str(exc),
            }
        finally:
            self._test_samples = None
            self._wake_word.resume()

    def stop_speaking(self) -> None:
        """Cancel both active TTS playback and any pending producer synthesis task."""
        if self._producer_task and not self._producer_task.done():
            self._producer_task.cancel()
        if self._player.is_playing:
            self._player.stop()

    def pause_for_external_audio(self, timeout_s: float = 0.2) -> None:
        """Cleanly pause wake-word, stop TTS/listening, and release mic stream (<200ms)."""
        self._cancel_wake_followup_timer()
        self._cancel_manual_nospeech_timer()
        self._listening.clear()
        self._wake_word.pause()
        self.stop_speaking()
        self._emit_level_sync(0.0)
        if self._stream_lock.acquire(timeout=timeout_s):
            try:
                self._close_mic_stream_locked()
            finally:
                self._stream_lock.release()
        else:
            logger.warning("Timed out waiting for _stream_lock in pause_for_external_audio")

    def resume_from_external_audio(self) -> None:
        """Re-acquire mic stream for AudioManager and resume WakeWordDetector."""
        if self._loop is not None and self._stream_lock.acquire(timeout=0.25):
            try:
                self._open_mic_stream_locked()
            except Exception:
                logger.warning("Failed to reopen mic stream after external audio", exc_info=True)
            finally:
                self._stream_lock.release()
        self._wake_word.resume()
        self._set_state(STATE_IDLE)

    async def speak_stream(self, clause_queue: asyncio.Queue[Optional[str]]) -> None:
        """Pipelined producer-consumer TTS playback for zero-lag clause streaming."""
        pcm_queue: asyncio.Queue[Optional[bytes]] = asyncio.Queue(maxsize=3)

        async def _producer() -> None:
            try:
                while True:
                    clause = await clause_queue.get()
                    if clause is None:
                        break
                    pcm = await asyncio.to_thread(synthesize_clause_sync, clause)
                    if pcm:
                        await pcm_queue.put(pcm)
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("TTS producer error")
            finally:
                await pcm_queue.put(None)

        async def _pcm_iter():
            while True:
                chunk = await pcm_queue.get()
                if chunk is None:
                    break
                yield chunk

        self._set_state(STATE_SPEAKING)
        self._producer_task = asyncio.create_task(_producer())
        try:
            await self._player.play(_pcm_iter())
        finally:
            if self._producer_task and not self._producer_task.done():
                self._producer_task.cancel()
                try:
                    await self._producer_task
                except asyncio.CancelledError:
                    pass
            self._emit_level_sync(0.0)
            if self._state == STATE_SPEAKING:
                self._set_state(STATE_IDLE)

    async def speak(self, text: str) -> None:
        """Synthesise and play text via pipelined Kokoro TTS (interruptible)."""
        if not text or not text.strip():
            return
        q: asyncio.Queue[Optional[str]] = asyncio.Queue()
        chunker = SmartClauseChunker()
        for clause in chunker.feed(text) + chunker.flush():
            await q.put(clause)
        await q.put(None)
        await self.speak_stream(q)

    # ── State & RMS helpers ─────────────────────────────

    def _set_state(self, new_state: str) -> None:
        with self._state_lock:
            old = self._state
            self._state = new_state
        if old != new_state:
            logger.info("State: %s → %s", old, new_state)
            if new_state == STATE_SPEAKING:
                self._wake_word.pause()
            elif old == STATE_SPEAKING and new_state == STATE_IDLE:
                t = threading.Timer(0.4, self._wake_word.resume)
                t.daemon = True
                t.start()
            if self._state_callback is not None and self._loop is not None and self._loop.is_running():
                asyncio.run_coroutine_threadsafe(self._state_callback(new_state), self._loop)

    def _emit_level_sync(self, level: float) -> None:
        now = time.monotonic()
        if level > 0.0 and (now - self._last_level_ts) < 0.06:
            return  # throttle to ~16 Hz
        self._last_level_ts = now
        if self._level_callback is not None and self._loop is not None and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._level_callback(level), self._loop)

    # ── Mic callback (runs in audio thread) ─────────────

    def _mic_callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        if status:
            logger.warning("Mic status: %s", status)

        if indata.ndim > 1 and indata.shape[1] > 1:
            raw = indata.mean(axis=1).astype(np.float32)
        else:
            raw = indata[:, 0].copy()
        frame = resample_float32(raw, self._input_rate, SAMPLE_RATE)

        if self._test_samples is not None:
            self._test_samples.append(frame)

        # Always feed wake-word detector (no-op when paused)
        self._wake_word.feed(frame)

        # If actively listening, stream RMS + feed VAD/STT pipeline
        if self._listening.is_set():
            rms = float(np.sqrt(np.mean(frame * frame))) if len(frame) > 0 else 0.0
            self._emit_level_sync(min(1.0, rms * 6.0))

            if self._player.is_playing:
                utterance = self._vad.feed(frame)
                if self._vad.has_speech:
                    logger.info("Barge-in detected — stopping TTS")
                    self._player.stop()
                if utterance is not None:
                    self._handle_utterance(utterance)
            else:
                utterance = self._vad.feed(frame)
                if utterance is not None:
                    self._handle_utterance(utterance)

    # ── Wake / Hotkey triggers ──────────────────────────

    def _cancel_wake_followup_timer(self) -> None:
        if self._wake_followup_timer is not None:
            try:
                self._wake_followup_timer.cancel()
            except Exception:
                pass
            self._wake_followup_timer = None

    def _dispatch_text_async(self, text: str) -> None:
        if self._utterance_callback is not None and self._loop is not None:
            asyncio.run_coroutine_threadsafe(
                self._utterance_callback(text), self._loop
            )

    def _on_wake(self, parsed: dict | None = None) -> None:
        parsed = parsed or {}
        command = str(parsed.get("command") or "").strip()
        transcript = str(parsed.get("transcript") or "").strip()

        if command:
            logger.info("Wake command immediate dispatch: %r", command)
            self._wake_word.pause()
            self._set_state(STATE_THINKING)
            self._dispatch_text_async(command)
            self._wake_word.resume()
            return

        logger.info("Wake greeting detected (%r) — listening 4s for follow-up", transcript)
        self._wake_word.pause()
        self._activate_listening()
        self._cancel_wake_followup_timer()

        def _on_followup_timeout() -> None:
            if not self._listening.is_set():
                return
            self._listening.clear()
            self._emit_level_sync(0.0)
            utterance = self._vad.flush()
            if utterance is not None and len(utterance) >= int(SAMPLE_RATE * 0.25):
                self._handle_utterance(utterance)
            elif transcript:
                logger.info("No follow-up speech after 4s; dispatching greeting %r", transcript)
                self._set_state(STATE_THINKING)
                self._dispatch_text_async(transcript)
                self._wake_word.resume()
            else:
                self._wake_word.resume()
                self._set_state(STATE_IDLE)

        self._wake_followup_timer = threading.Timer(4.0, _on_followup_timeout)
        self._wake_followup_timer.daemon = True
        self._wake_followup_timer.start()

    def _on_hotkey_toggle(self) -> None:
        if self._listening.is_set():
            logger.info("Hotkey: deactivating listening")
            self.stop_manual_listening()
        else:
            logger.info("Hotkey: activating listening")
            self.start_manual_listening()

    def _activate_listening(self) -> None:
        self._listening.set()
        self._vad.reset()
        self._set_state(STATE_LISTENING)

    # ── Utterance handling ──────────────────────────────

    def _handle_utterance(self, audio: np.ndarray) -> None:
        self._cancel_wake_followup_timer()
        self._set_state(STATE_THINKING)
        self._listening.clear()
        self._emit_level_sync(0.0)

        threading.Thread(
            target=self._transcribe_and_dispatch,
            args=(audio,),
            daemon=True,
            name="stt-dispatch",
        ).start()

    def _transcribe_and_dispatch(self, audio: np.ndarray) -> None:
        try:
            text = transcribe(audio)
            if not text:
                logger.debug("Empty transcription, returning to idle")
                self._set_state(STATE_IDLE)
                return

            logger.info("Transcribed: %s", text[:100])
            self._dispatch_text_async(text)
        except Exception as exc:
            logger.exception("Transcription / dispatch error")
            self._emit_error_sync(f"Transcription error: {exc}")
            self._set_state(STATE_IDLE)
        finally:
            self._wake_word.resume()
