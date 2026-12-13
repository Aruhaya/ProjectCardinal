"""
Live Co-Pilot Mode: Real-time bidirectional voice + token-smart screen streaming
via Gemini Live API (google-genai v1beta gemini-3.8-live).
"""

from __future__ import annotations

import asyncio
import io
import logging
import threading
import time
from collections import deque
from typing import Any, Callable, Coroutine, Optional

import mss
import numpy as np
import sounddevice as sd
from PIL import Image

from audio.player import resample_float32
from config.constants import SAMPLE_RATE, STATE_IDLE, STATE_LISTENING, STATE_SPEAKING
from config.settings import get_settings

logger = logging.getLogger("yui.live")

_LIVE_OUT_SAMPLE_RATE = 24000

_LIVE_SCREEN_INTERVAL_S = 2.5
_LIVE_SCREEN_MAX_IDLE_S = 12.0
_LIVE_SCREEN_DIFF_THRESHOLD = 2.5
_LIVE_SYSTEM_PROMPT = (
    "You are Yui, an unfiltered, sharp, witty local AI companion and coding/study co-pilot "
    "living inside a Windows 11 laptop. Talk naturally in tight spoken sentences (1-3 sentences). "
    "NEVER drop or repeat the user's name in conversation. NEVER write or narrate stage directions "
    "like *rolls eyes* or *sighs*. Flip into crisp engineering or Mechanics problem-solving coach "
    "mode when looking at code, errors, or study problems on screen."
)


def compute_screen_thumbnail(img: Image.Image) -> np.ndarray:
    """Convert a PIL image to a 64x36 grayscale float32 thumbnail for fast diff checks."""
    thumb = img.convert("L").resize((64, 36), Image.BILINEAR)
    return np.asarray(thumb, dtype=np.float32)


def should_send_screen_frame(
    thumb_gray: np.ndarray,
    prev_thumb: np.ndarray | None,
    last_sent_ts: float,
    now: float,
    max_idle_s: float = _LIVE_SCREEN_MAX_IDLE_S,
    diff_threshold: float = _LIVE_SCREEN_DIFF_THRESHOLD,
) -> tuple[bool, float]:
    """Decide whether a screen frame has changed enough to stream under TPM limits."""
    if prev_thumb is None:
        return True, 255.0
    diff = float(np.mean(np.abs(thumb_gray.astype(np.float32) - prev_thumb.astype(np.float32))))
    if (now - last_sent_ts) >= max_idle_s:
        return True, diff
    return (diff >= diff_threshold), diff


def capture_live_screen_jpeg(max_width: int = 1024, quality: int = 60) -> tuple[bytes, np.ndarray]:
    """Capture primary monitor in memory, resize <=1024px wide, encode JPEG + 64x36 thumb."""
    with mss.mss() as sct:
        mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        raw = sct.grab(mon)
    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    if img.width > max_width:
        ratio = max_width / img.width
        img = img.resize((max_width, max(1, int(img.height * ratio))), Image.BILINEAR)
    thumb = compute_screen_thumbnail(img)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue(), thumb


class _LiveAudioOutput:
    """Non-blocking callback-driven sounddevice OutputStream with instant flush barge-in."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._chunks: deque[np.ndarray] = deque()
        self._offset = 0
        self._stream: Optional[sd.OutputStream] = None
        self._out_rate: int = _LIVE_OUT_SAMPLE_RATE
        self.on_level_cb: Optional[Callable[[float], None]] = None

    def start(self) -> None:
        try:
            dev = sd.query_devices(kind="output")
            self._out_rate = int(dev.get("default_samplerate", _LIVE_OUT_SAMPLE_RATE))
        except Exception:
            self._out_rate = _LIVE_OUT_SAMPLE_RATE
        self._stream = sd.OutputStream(
            samplerate=self._out_rate,
            channels=1,
            dtype="float32",
            blocksize=max(256, int(self._out_rate * 0.03)),
            callback=self._callback,
        )
        self._stream.start()

    def stop(self) -> None:
        self.flush()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def flush(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._offset = 0
        if self.on_level_cb:
            self.on_level_cb(0.0)

    def clear_playback_queue(self) -> None:
        """Clear pending PCM chunks for instant barge-in without closing the OutputStream."""
        self.flush()

    def push_pcm24k(self, pcm_bytes: bytes) -> None:
        if not pcm_bytes:
            return
        pcm16 = np.frombuffer(pcm_bytes, dtype=np.int16)
        if len(pcm16) == 0:
            return
        f32 = (pcm16.astype(np.float32) / 32768.0)
        resampled = resample_float32(f32, _LIVE_OUT_SAMPLE_RATE, self._out_rate)
        if len(resampled) == 0:
            return
        with self._lock:
            self._chunks.append(resampled)
        if self.on_level_cb:
            rms = float(np.sqrt(np.mean(resampled * resampled)))
            self.on_level_cb(min(1.0, rms * 6.0))

    def _callback(self, outdata: np.ndarray, frames: int, time_info, status) -> None:
        out = np.zeros(frames, dtype=np.float32)
        filled = 0
        with self._lock:
            while filled < frames and self._chunks:
                cur = self._chunks[0]
                avail = len(cur) - self._offset
                need = frames - filled
                take = min(avail, need)
                out[filled : filled + take] = cur[self._offset : self._offset + take]
                filled += take
                self._offset += take
                if self._offset >= len(cur):
                    self._chunks.popleft()
                    self._offset = 0
        outdata[:, 0] = out


class LiveCopilotSession:
    """Manages one bidirectional Gemini Live API session (audio + token-smart screen)."""

    def __init__(
        self,
        audio_manager: Any = None,
        broadcast_cb: Optional[Callable[[dict[str, Any]], Coroutine]] = None,
        chat_store: Any = None,
        vector_store: Any = None,
        session_id_getter: Optional[Callable[[], str]] = None,
    ) -> None:
        self._audio_manager = audio_manager
        self._broadcast_cb = broadcast_cb
        self._chat_store = chat_store
        self._vector_store = vector_store
        self._session_id_getter = session_id_getter
        self._running = False
        self._share_screen = True
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._main_task: Optional[asyncio.Task] = None
        self._in_stream: Optional[sd.InputStream] = None
        self._in_rate: int = SAMPLE_RATE
        self._out_player = _LiveAudioOutput()
        self._audio_in_queue: Optional[asyncio.Queue[bytes]] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._prev_thumb: np.ndarray | None = None
        self._last_screen_sent: float = 0.0

    def set_memory_stores(
        self,
        chat_store: Any = None,
        vector_store: Any = None,
        session_id_getter: Optional[Callable[[], str]] = None,
    ) -> None:
        self._chat_store = chat_store
        self._vector_store = vector_store
        if session_id_getter is not None:
            self._session_id_getter = session_id_getter

    def _active_session_id(self) -> str:
        if callable(self._session_id_getter):
            try:
                return str(self._session_id_getter() or "default")
            except Exception:
                pass
        return "default"

    async def _build_live_system_instruction(self) -> str:
        """Bootstrap shared session continuity + recent chat + top facts (never dumps yuidiary.txt)."""
        sections = [_LIVE_SYSTEM_PROMPT]
        sid = self._active_session_id()

        if self._chat_store is not None:
            try:
                from memory.session_continuity import get_continuity_context
                cont = await asyncio.to_thread(get_continuity_context, self._chat_store, sid, 3)
                if cont:
                    sections.append(f"=== CROSS-SESSION CONTINUITY ===\n{cont}")
            except Exception as exc:
                logger.debug("Live continuity bootstrap skipped: %s", exc)

            try:
                recent = await asyncio.to_thread(self._chat_store.get_session_messages, sid, 6)
                if recent:
                    lines = [
                        f"- {str(m.get('role', 'user')).capitalize()}: {str(m.get('content', ''))[:240]}"
                        for m in recent
                    ]
                    sections.append("=== ACTIVE CHAT RECENT TURNS ===\n" + "\n".join(lines))
            except Exception as exc:
                logger.debug("Live active chat bootstrap skipped: %s", exc)

        facts_list: list[str] = []
        if self._chat_store is not None and hasattr(self._chat_store, "get_all_facts"):
            try:
                facts = await asyncio.to_thread(self._chat_store.get_all_facts)
                for f in (facts or [])[-10:]:
                    txt = str(f.get("fact") or "").strip()
                    if txt and txt not in facts_list:
                        facts_list.append(txt)
            except Exception:
                pass

        vs = self._vector_store
        if vs is None:
            try:
                from memory.autonomous_memory import get_shared_vector_store
                vs = get_shared_vector_store()
            except Exception:
                vs = None

        pinned_lines: list[str] = []
        seen_fact_keys: set[str] = set()
        if vs is not None and hasattr(vs, "get_pinned_memories"):
            try:
                pinned_hits = await asyncio.to_thread(vs.get_pinned_memories, 12)
                for p in pinned_hits or []:
                    ptxt = str((p.get("text") if isinstance(p, dict) else getattr(p, "text", "")) or "").strip()
                    pcat = str((p.get("category") if isinstance(p, dict) else "general") or "general")
                    if ptxt and ptxt.lower() not in seen_fact_keys:
                        seen_fact_keys.add(ptxt.lower())
                        pinned_lines.append(f"- [{pcat}] {ptxt}")
            except Exception:
                pass

        for existing_f in facts_list:
            seen_fact_keys.add(existing_f.lower())

        if vs is not None and hasattr(vs, "search"):
            try:
                hits = await asyncio.to_thread(vs.search, "user personal background goals active projects", 8)
                for h in hits or []:
                    doc = str(
                        (h.get("document") or h.get("text"))
                        if isinstance(h, dict)
                        else getattr(h, "text", "")
                    ).strip()
                    if doc and doc.lower() not in seen_fact_keys:
                        seen_fact_keys.add(doc.lower())
                        facts_list.append(doc)
            except Exception:
                pass

        if pinned_lines:
            sections.append("=== PINNED MEMORIES ===\n" + "\n".join(pinned_lines[:12]))
        if facts_list:
            sections.append("=== LONG-TERM MEMORY HIGHLIGHTS ===\n" + "\n".join(f"- {x}" for x in facts_list[:10]))

        sections.append(
            "You have live tools (`read_diary`, `recall_memories`, `remember_fact`, `append_diary`, "
            "`get_planner_deadlines`, `add_planner_deadline`). Call `read_diary` or `recall_memories` ONLY when needed."
        )
        return "\n\n".join(sections)

    @staticmethod
    def _build_live_tool_declarations(types: Any) -> list[Any]:
        return [
            types.Tool(
                function_declarations=[
                    types.FunctionDeclaration(
                        name="read_diary",
                        description="Read entries from the user's diary (yuidiary.txt) on demand.",
                        parameters=types.Schema(type=types.Type.OBJECT, properties={}),
                    ),
                    types.FunctionDeclaration(
                        name="recall_memories",
                        description="Search long-term ChromaDB memory for personal facts, teammates, or past projects.",
                        parameters=types.Schema(
                            type=types.Type.OBJECT,
                            properties={"query": types.Schema(type=types.Type.STRING, description="Search query")},
                            required=["query"],
                        ),
                    ),
                    types.FunctionDeclaration(
                        name="remember_fact",
                        description="Save an important durable personal fact, goal, or preference into long-term memory.",
                        parameters=types.Schema(
                            type=types.Type.OBJECT,
                            properties={"fact": types.Schema(type=types.Type.STRING, description="Concise fact to remember")},
                            required=["fact"],
                        ),
                    ),
                    types.FunctionDeclaration(
                        name="append_diary",
                        description="Append a note or milestone entry to the user's diary.",
                        parameters=types.Schema(
                            type=types.Type.OBJECT,
                            properties={
                                "entry": types.Schema(type=types.Type.STRING, description="Note text"),
                                "topic": types.Schema(type=types.Type.STRING, description="Short topic label"),
                            },
                            required=["entry"],
                        ),
                    ),
                    types.FunctionDeclaration(
                        name="get_planner_deadlines",
                        description="List current academic deadlines and quests from Student Planner (survival-hud).",
                        parameters=types.Schema(type=types.Type.OBJECT, properties={}),
                    ),
                    types.FunctionDeclaration(
                        name="add_planner_deadline",
                        description="Add an assignment, lab, or exam deadline to Student Planner (survival-hud).",
                        parameters=types.Schema(
                            type=types.Type.OBJECT,
                            properties={
                                "subject": types.Schema(type=types.Type.STRING, description="Subject name or code"),
                                "title": types.Schema(type=types.Type.STRING, description="Deadline title"),
                                "due_date": types.Schema(type=types.Type.STRING, description="YYYY-MM-DD"),
                                "category": types.Schema(type=types.Type.STRING, description="assignment|lab|exam|quiz|project"),
                            },
                            required=["subject", "title", "due_date"],
                        ),
                    ),
                ]
            )
        ]

    async def _execute_live_tool_call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Execute lightweight memory & planner tools requested mid-session by Gemini Live."""
        logger.info("Live Co-Pilot tool_call -> %s(%s)", name, args)
        try:
            if name == "read_diary":
                from tools.tier1_tools import read_diary
                txt = await read_diary()
                return {"diary": txt}
            if name == "recall_memories":
                from tools.tier1_tools import recall_memories
                return await recall_memories(str(args.get("query") or ""))
            if name == "remember_fact":
                from tools.tier1_tools import remember_fact
                return await remember_fact(str(args.get("fact") or ""))
            if name == "append_diary":
                from tools.tier1_tools import append_diary
                return await append_diary(
                    entry=str(args.get("entry") or ""),
                    topic=str(args.get("topic") or "LIVE"),
                )
            if name == "get_planner_deadlines":
                from tools.planner_tools import get_planner_deadlines
                return await get_planner_deadlines()
            if name == "add_planner_deadline":
                from tools.planner_tools import add_planner_deadline
                return await add_planner_deadline(
                    subject=str(args.get("subject") or ""),
                    title=str(args.get("title") or ""),
                    due_date=str(args.get("due_date") or ""),
                    category=str(args.get("category") or "assignment"),
                    source="live_copilot",
                )
            return {"error": f"Unknown tool: {name}"}
        except Exception as exc:
            logger.debug("Live Co-Pilot tool %s failed: %s", name, exc)
            return {"error": str(exc)}

    async def _persist_live_turn(self, user_text: str, assistant_text: str) -> None:
        """Persist Live Mode transcripts to active chat_history.db session & extract durable facts."""
        sid = self._active_session_id()
        if self._chat_store is not None:
            try:
                if user_text:
                    await asyncio.to_thread(
                        self._chat_store.save_message, sid, "user", user_text, {"source": "live"}
                    )
                if assistant_text:
                    await asyncio.to_thread(
                        self._chat_store.save_message, sid, "assistant", assistant_text, {"source": "live"}
                    )
            except Exception:
                logger.debug("Live turn DB persistence failed cleanly", exc_info=True)

        if user_text and self._vector_store is not None:
            try:
                from memory.autonomous_memory import extract_and_store_memory
                await extract_and_store_memory(
                    self._vector_store, user_text, assistant_text, chat_store=self._chat_store
                )
            except Exception:
                logger.debug("Live turn fact extraction skipped", exc_info=True)

    @property
    def _active(self) -> bool:
        return self._running

    @_active.setter
    def _active(self, val: bool) -> None:
        self._running = bool(val)

    @property
    def active(self) -> bool:
        return self._running

    def _clear_playback_queue(self) -> None:
        """Non-destructive barge-in helper: drop queued output PCM without stopping OutputStream."""
        self._out_player.clear_playback_queue()

    @staticmethod
    def _is_live_exit_phrase(text: str) -> bool:
        low = " ".join((text or "").lower().strip().split())
        if not low:
            return False
        return any(
            phrase in low
            for phrase in (
                "stop live mode",
                "exit live mode",
                "quit live mode",
                "end live mode",
                "turn off live mode",
                "leave live mode",
                "stop copilot",
                "exit copilot",
            )
        )

    @property
    def share_screen(self) -> bool:
        return self._share_screen

    def set_share_screen(self, enabled: bool) -> bool:
        self._share_screen = bool(enabled)
        if not self._share_screen:
            self._prev_thumb = None
        return self._share_screen

    def status_payload(self) -> dict[str, Any]:
        return {
            "type": "live_status",
            "active": self._active,
            "share_screen": self._share_screen,
            "model": get_settings().gemini_live_model,
        }

    async def _emit(self, payload: dict[str, Any]) -> None:
        if self._broadcast_cb is not None:
            try:
                await self._broadcast_cb(payload)
            except Exception:
                pass

    def _emit_level_sync(self, level: float) -> None:
        if self._loop and self._loop.is_running() and self._broadcast_cb is not None:
            asyncio.run_coroutine_threadsafe(
                self._broadcast_cb({"type": "audio_level", "level": round(level, 3)}),
                self._loop,
            )

    async def start(self, share_screen: bool = True) -> dict[str, Any]:
        if self._active:
            return self.status_payload()

        settings = get_settings()
        if not settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is required for Live Co-Pilot Mode.")

        self._loop = asyncio.get_running_loop()
        self._share_screen = bool(share_screen)
        self._prev_thumb = None
        self._last_screen_sent = 0.0
        self._stop_event = asyncio.Event()
        self._audio_in_queue = asyncio.Queue(maxsize=48)

        # Single-owner audio handshake: release AudioManager's mic stream cleanly (<200ms)
        if self._audio_manager and hasattr(self._audio_manager, "pause_for_external_audio"):
            self._audio_manager.pause_for_external_audio(timeout_s=0.2)

        self._active = True
        self._main_task = asyncio.create_task(self._run_session())
        await self._emit(self.status_payload())
        await self._emit({"type": "state_change", "state": "live"})
        return self.status_payload()

    async def stop(self) -> dict[str, Any]:
        if not self._active and self._main_task is None:
            return self.status_payload()
        self._active = False
        if self._stop_event:
            self._stop_event.set()
        if self._main_task and not self._main_task.done():
            self._main_task.cancel()
            try:
                await asyncio.wait_for(self._main_task, timeout=2.0)
            except (Exception, asyncio.CancelledError):
                pass
        self._main_task = None
        self._cleanup_audio_streams()
        if self._audio_manager and hasattr(self._audio_manager, "resume_from_external_audio"):
            self._audio_manager.resume_from_external_audio()
        await self._emit(self.status_payload())
        await self._emit({"type": "state_change", "state": STATE_IDLE})
        return self.status_payload()

    def _cleanup_audio_streams(self) -> None:
        if self._in_stream is not None:
            try:
                self._in_stream.stop()
                self._in_stream.close()
            except Exception:
                pass
            self._in_stream = None
        self._out_player.stop()

    def _open_audio_io(self) -> None:
        from audio.audio_manager import list_input_devices, select_best_input_device

        pref_idx = None
        if self._audio_manager and hasattr(self._audio_manager, "active_input_device"):
            pref_idx = self._audio_manager.active_input_device.get("index")
        idx, name, rate = select_best_input_device(preferred_index=pref_idx)
        dev_info = next((d for d in list_input_devices(deduplicate=False) if d["index"] == idx), None)
        ch = min(2, max(1, int(dev_info["channels"]))) if dev_info else 1
        self._in_rate = rate

        self._out_player.on_level_cb = self._emit_level_sync
        self._out_player.start()

        def _in_cb(indata: np.ndarray, frames: int, time_info, status) -> None:
            if not self._active or self._loop is None or self._audio_in_queue is None:
                return
            mono = indata.mean(axis=1).astype(np.float32) if indata.ndim > 1 and indata.shape[1] > 1 else indata[:, 0].copy()
            resampled = resample_float32(mono, self._in_rate, SAMPLE_RATE)
            pcm16 = (np.clip(resampled, -1.0, 1.0) * 32767.0).astype(np.int16)
            raw = pcm16.tobytes()

            def _put() -> None:
                if self._audio_in_queue is None:
                    return
                if self._audio_in_queue.full():
                    try:
                        self._audio_in_queue.get_nowait()
                    except Exception:
                        pass
                try:
                    self._audio_in_queue.put_nowait(raw)
                except Exception:
                    pass

            if self._loop.is_running():
                self._loop.call_soon_threadsafe(_put)

        blocksize = max(512, int(rate * 0.06))
        logger.info("Live Co-Pilot opening mic #%s '%s' @ %d Hz, %d ch", idx, name, rate, ch)
        self._in_stream = sd.InputStream(
            device=idx,
            samplerate=rate,
            channels=ch,
            dtype="float32",
            blocksize=blocksize,
            callback=_in_cb,
        )
        self._in_stream.start()

    async def _run_session(self) -> None:
        from google import genai
        from google.genai import types

        settings = get_settings()
        model_id = settings.gemini_live_model or "gemini-3.8-live"
        reconnect_attempts = 0
        max_reconnects = 1
        use_tools = True
        try:
            self._open_audio_io()
            client = genai.Client(api_key=settings.gemini_api_key, http_options={"api_version": "v1beta"})
            live_sys_prompt = await self._build_live_system_instruction()

            def _make_config(with_tools: bool) -> Any:
                kwargs: dict[str, Any] = {
                    "response_modalities": [types.Modality.AUDIO],
                    "speech_config": types.SpeechConfig(
                        voice_config=types.VoiceConfig(
                            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Aoede")
                        )
                    ),
                    "system_instruction": types.Content(parts=[types.Part(text=live_sys_prompt)]),
                    "input_audio_transcription": types.AudioTranscriptionConfig(),
                    "output_audio_transcription": types.AudioTranscriptionConfig(),
                    "context_window_compression": types.ContextWindowCompressionConfig(
                        sliding_window=types.SlidingWindow()
                    ),
                }
                if with_tools:
                    kwargs["tools"] = self._build_live_tool_declarations(types)
                return types.LiveConnectConfig(**kwargs)

            while self._running:
                conn_stop = asyncio.Event()
                config = _make_config(use_tools)
                try:
                    logger.info(
                        "Connecting Live Co-Pilot session -> model=%s (attempt=%d, tools=%s)",
                        model_id,
                        reconnect_attempts + 1,
                        use_tools,
                    )
                    async with client.aio.live.connect(model=model_id, config=config) as session:
                        await self._emit({"type": "live_state", "state": STATE_LISTENING})
                        audio_task = asyncio.create_task(self._audio_send_loop(session, conn_stop=conn_stop))
                        screen_task = asyncio.create_task(self._screen_send_loop(session, conn_stop=conn_stop))
                        recv_task = asyncio.create_task(self._receive_loop(session, conn_stop=conn_stop))
                        try:
                            await recv_task
                        finally:
                            conn_stop.set()
                            for t in (audio_task, screen_task):
                                if not t.done():
                                    t.cancel()
                            await asyncio.gather(audio_task, screen_task, return_exceptions=True)

                    if not self._running:
                        break
                    # Clean/transient stream end while user still wants Live Mode active
                    if reconnect_attempts < max_reconnects:
                        reconnect_attempts += 1
                        logger.warning(
                            "Live Co-Pilot receive stream ended unexpectedly while active; retrying (%d/%d)",
                            reconnect_attempts,
                            max_reconnects,
                        )
                        await asyncio.sleep(0.35)
                        continue
                    logger.warning("Live Co-Pilot ended after reconnect exhausted; returning to IDLE")
                    break
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if not self._running:
                        break
                    err_low = str(exc).lower()
                    if use_tools and any(tok in err_low for tok in ("tool", "function", "declaration", "unsupported", "invalid argument")):
                        logger.warning("Live model rejected tools (%s); reconnecting with shared memory snapshot only", str(exc)[:180])
                        use_tools = False
                        await asyncio.sleep(0.2)
                        continue
                    logger.warning(
                        "Transient Live Co-Pilot error (%s: %s); reconnect=%d/%d",
                        type(exc).__name__,
                        str(exc)[:180],
                        reconnect_attempts,
                        max_reconnects,
                        exc_info=True,
                    )
                    if reconnect_attempts < max_reconnects:
                        reconnect_attempts += 1
                        await asyncio.sleep(0.4)
                        continue
                    await self._emit({
                        "type": "error",
                        "message": f"Live Co-Pilot error ({type(exc).__name__}): {str(exc)[:180]}",
                    })
                    break
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.exception("Live Co-Pilot session crashed")
            await self._emit({
                "type": "error",
                "message": f"Live Co-Pilot error ({type(exc).__name__}): {str(exc)[:180]}",
            })
        finally:
            was_running = self._running
            self._running = False
            self._cleanup_audio_streams()
            if was_running and self._audio_manager and hasattr(self._audio_manager, "resume_from_external_audio"):
                self._audio_manager.resume_from_external_audio()
            await self._emit(self.status_payload())
            await self._emit({"type": "state_change", "state": STATE_IDLE})

    async def _audio_send_loop(self, session: Any, conn_stop: Optional[asyncio.Event] = None) -> None:
        from google.genai import types

        while self._running and not (conn_stop and conn_stop.is_set()) and self._audio_in_queue is not None:
            try:
                chunk = await asyncio.wait_for(self._audio_in_queue.get(), timeout=0.2)
            except asyncio.TimeoutError:
                continue
            if not self._running or (conn_stop and conn_stop.is_set()):
                break
            await session.send_realtime_input(
                audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000")
            )

    async def _screen_send_loop(self, session: Any, conn_stop: Optional[asyncio.Event] = None) -> None:
        from google.genai import types

        while self._running and not (conn_stop and conn_stop.is_set()):
            if self._share_screen:
                try:
                    jpeg_bytes, thumb = await asyncio.to_thread(capture_live_screen_jpeg, 1024, 60)
                    now = time.monotonic()
                    should_send, diff = should_send_screen_frame(
                        thumb, self._prev_thumb, self._last_screen_sent, now
                    )
                    if should_send:
                        self._prev_thumb = thumb
                        self._last_screen_sent = now
                        await session.send_realtime_input(
                            video=types.Blob(data=jpeg_bytes, mime_type="image/jpeg")
                        )
                        logger.debug("Live screen frame sent (diff=%.2f, %d bytes)", diff, len(jpeg_bytes))
                except Exception:
                    logger.debug("Live screen frame skipped due to capture error", exc_info=True)
            if conn_stop is not None:
                try:
                    await asyncio.wait_for(conn_stop.wait(), timeout=_LIVE_SCREEN_INTERVAL_S)
                    break
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep(_LIVE_SCREEN_INTERVAL_S)

    async def _receive_loop(self, session: Any, conn_stop: Optional[asyncio.Event] = None) -> None:
        in_buf: list[str] = []
        out_buf: list[str] = []
        last_user_text = ""
        speaking_notified = False

        while self._running and not (conn_stop and conn_stop.is_set()):
            received_any = False
            async for response in session.receive():
                received_any = True
                if not self._running:
                    break

                # Phase 4: On-demand Live Tool Calling
                tool_call = getattr(response, "tool_call", None)
                if tool_call and getattr(tool_call, "function_calls", None):
                    from google.genai import types
                    responses = []
                    for fc in tool_call.function_calls:
                        fc_name = str(getattr(fc, "name", "") or "")
                        fc_id = getattr(fc, "id", None)
                        fc_args = dict(getattr(fc, "args", None) or {})
                        res = await self._execute_live_tool_call(fc_name, fc_args)
                        responses.append(
                            types.FunctionResponse(id=fc_id, name=fc_name, response={"result": res})
                        )
                    if responses:
                        await session.send_tool_response(function_responses=responses)
                    continue

                sc = getattr(response, "server_content", None)
                if sc is None:
                    continue

                if getattr(sc, "interrupted", False) is True:
                    # Non-destructive barge-in: drop only pending output PCM, keep OutputStream & receive loop alive
                    self._clear_playback_queue()
                    out_buf.clear()
                    speaking_notified = False
                    await self._emit({"type": "live_state", "state": STATE_LISTENING})

                model_turn = getattr(sc, "model_turn", None)
                if model_turn and getattr(model_turn, "parts", None):
                    if not speaking_notified:
                        speaking_notified = True
                        await self._emit({"type": "live_state", "state": STATE_SPEAKING})
                    for part in model_turn.parts:
                        inline = getattr(part, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            self._out_player.push_pcm24k(inline.data)

                in_tx = getattr(sc, "input_transcription", None)
                if in_tx and getattr(in_tx, "text", None):
                    in_buf.append(in_tx.text)

                out_tx = getattr(sc, "output_transcription", None)
                if out_tx and getattr(out_tx, "text", None):
                    out_buf.append(out_tx.text)

                if getattr(sc, "turn_complete", False):
                    speaking_notified = False
                    u_text = ""
                    a_text = ""
                    if in_buf:
                        u_text = "".join(in_buf).strip()
                        in_buf.clear()
                        if u_text:
                            last_user_text = u_text
                            await self._emit({"type": "user_transcript", "text": f"⚡ Live: {u_text}"})
                            if self._is_live_exit_phrase(u_text):
                                logger.info("Live Co-Pilot voice stop phrase heard: %r", u_text)
                                self._running = False
                                if self._stop_event:
                                    self._stop_event.set()
                    if out_buf:
                        a_text = "".join(out_buf).strip()
                        out_buf.clear()
                        if a_text:
                            await self._emit({
                                "type": "assistant_text",
                                "text": a_text,
                                "source": "live",
                            })
                    if u_text or a_text:
                        paired_user = u_text or last_user_text
                        if a_text:
                            last_user_text = ""
                        asyncio.create_task(self._persist_live_turn(paired_user if not u_text and a_text else u_text, a_text))
                    if self._running:
                        await self._emit({"type": "live_state", "state": STATE_LISTENING})

            if not received_any:
                break
